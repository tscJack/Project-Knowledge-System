# -*- coding: utf-8 -*-
"""Initialization plan module boundary and resume-safety regression tests."""
from __future__ import annotations

import argparse
import inspect
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))

import pks  # noqa: E402
import pks_init_plan  # noqa: E402
from pks_paths import PRODUCT_RUNTIME_REQUIRED_FILES  # noqa: E402


class InitializationPlanModuleTests(unittest.TestCase):
    def test_compatibility_wrappers_preserve_original_signatures(self):
        expected = {
            "prepare_resume_plan": ["args", "interactive"],
            "build_init_plan": ["args", "interactive"],
        }
        dispatches = {
            "prepare_resume_plan": "run_prepare_resume_plan",
            "build_init_plan": "run_build_init_plan",
        }
        for name, parameters in expected.items():
            with self.subTest(function=name):
                self.assertTrue(callable(getattr(pks_init_plan, name)))
                self.assertEqual(
                    list(inspect.signature(getattr(pks, name)).parameters),
                    parameters,
                )
                self.assertIn(
                    dispatches[name], getattr(pks, name).__code__.co_names
                )

    def test_wrappers_forward_original_arguments_and_live_context(self):
        args = argparse.Namespace(workspace="workspace", repo=[])
        cases = (
            ("run_prepare_resume_plan", (args, True, pks.__dict__),
             lambda: pks.prepare_resume_plan(args, True)),
            ("run_build_init_plan", (args, False, pks.__dict__),
             lambda: pks.build_init_plan(args, False)),
        )
        for name, expected, invoke in cases:
            with self.subTest(dispatch=name), mock.patch.object(
                pks_init_plan, name, return_value="delegated"
            ) as dispatch:
                self.assertEqual(invoke(), "delegated")
                dispatch.assert_called_once_with(*expected)

    def test_context_binding_refreshes_cli_hooks_and_fails_closed(self):
        context = dict(pks.__dict__)
        sentinel = object()
        context["make_project_id"] = sentinel
        pks_init_plan._bind_context(context)
        self.assertIs(pks_init_plan.make_project_id, sentinel)
        pks_init_plan._bind_context(pks.__dict__)
        self.assertIs(pks_init_plan.make_project_id, pks.make_project_id)
        with self.assertRaisesRegex(RuntimeError, "context is incomplete"):
            pks_init_plan._bind_context({})

    def test_build_init_plan_keeps_project_identity_paths_and_repository_order(self):
        with tempfile.TemporaryDirectory(prefix="pks-init-plan-") as temp:
            workspace = Path(temp)
            first = pks.RepositorySpec(
                id="backend", clone_url="https://example.com/acme/backend.git",
                target_name="backend", branch="release",
            )
            second = pks.RepositorySpec(
                id="frontend", clone_url="https://example.com/acme/frontend.git",
                target_name="frontend",
            )
            args = argparse.Namespace(
                workspace=str(workspace),
                _workspace_was_default=False,
                project_id=None,
                project_name="Demo Project",
                instance_path=str(workspace / "separate-instance"),
            )
            with mock.patch.object(
                pks, "collect_repos_from_args", return_value=[first, second]
            ), mock.patch.object(
                pks, "decide_agent_entry", return_value=("AGENTS.md", "will_create")
            ):
                plan, entry = pks.build_init_plan(args, interactive=False)

            self.assertEqual(entry, "AGENTS.md")
            self.assertEqual(plan.project_name, "Demo Project")
            self.assertEqual(plan.project_id, "demo-project")
            self.assertEqual(plan.repositories, [first, second])
            self.assertEqual(plan.instance_dir(), workspace / "separate-instance")
            self.assertEqual(plan.repositories[0].branch, "release")

    def test_prepare_resume_plan_rebuilds_the_exact_original_plan(self):
        with tempfile.TemporaryDirectory(prefix="pks-init-plan-resume-") as temp:
            workspace = Path(temp).resolve()
            remote = "https://example.com/acme/backend.git"
            original = pks.InitPlan(
                project_name="Demo Project",
                project_id="demo-project",
                workspace=str(workspace),
                instance_name=pks.INSTANCE_NAME,
                repositories=[
                    pks.RepositorySpec(
                        id="backend", clone_url=remote, target_name="backend",
                        branch="release",
                    )
                ],
                instance_path=str(workspace / "separate-instance"),
            )
            state = pks.new_state(original, "will_create")
            pks.save_state(workspace, state)
            args = argparse.Namespace(
                workspace=str(workspace),
                repo=[f"backend={remote}"],
            )
            with mock.patch.object(
                pks, "decide_agent_entry", return_value=("AGENTS.md", "will_create")
            ):
                rebuilt, loaded_state, entry = pks.prepare_resume_plan(
                    args, interactive=False
                )

            self.assertEqual(entry, "AGENTS.md")
            self.assertEqual(rebuilt.canonical(), original.canonical())
            self.assertEqual(rebuilt.plan_hash(), state["plan_hash"])
            self.assertEqual(loaded_state["run_id"], state["run_id"])

    def test_prepare_resume_plan_allows_branch_correction_before_clone(self):
        with tempfile.TemporaryDirectory(prefix="pks-init-plan-branch-") as temp:
            workspace = Path(temp).resolve()
            remote = "https://example.com/acme/backend.git"
            original = pks.InitPlan(
                project_name="Demo",
                project_id="demo",
                workspace=str(workspace),
                instance_name=pks.INSTANCE_NAME,
                repositories=[
                    pks.RepositorySpec(
                        id="backend", clone_url=remote,
                        target_name="backend", branch="missing-branch",
                    )
                ],
            )
            state = pks.new_state(original, "will_create")
            repository = pks.repo_state(state, "backend")
            repository.update(
                status="clone_failed",
                last_error_kind="branch_not_found",
                last_error_code="branch_not_found",
            )
            state["phase"] = "paused"
            pks.save_state(workspace, state)

            args = argparse.Namespace(
                workspace=str(workspace),
                repo=[f"backend={remote}"],
                repo_branch=["backend=release"],
            )
            with mock.patch.object(
                pks, "decide_agent_entry", return_value=("AGENTS.md", "will_create")
            ):
                rebuilt, loaded_state, entry = pks.prepare_resume_plan(
                    args, interactive=False
                )

            self.assertEqual(entry, "AGENTS.md")
            self.assertEqual(rebuilt.repositories[0].branch, "release")
            self.assertEqual(rebuilt.plan_hash(), loaded_state["plan_hash"])
            self.assertEqual(loaded_state["plan_snapshot"], rebuilt.canonical())
            self.assertEqual(loaded_state["phase"], "planned")
            self.assertEqual(
                pks.repo_state(loaded_state, "backend")["status"], "planned"
            )
            self.assertIsNone(
                pks.repo_state(loaded_state, "backend")["last_error_kind"]
            )
            self.assertEqual(loaded_state["run_id"], state["run_id"])
            self.assertIn(
                "用户显式修正仓库分支：backend",
                loaded_state["transitions"][-1]["note"],
            )
            # 计划确认前只修改内存状态；用户取消时磁盘上的原计划保持不变。
            persisted = pks.load_state(workspace)
            self.assertEqual(persisted["plan_hash"], original.plan_hash())
            self.assertEqual(
                pks.repo_state(persisted, "backend")["branch"], "missing-branch"
            )

    def test_prepare_resume_plan_blocks_branch_change_after_staging_exists(self):
        with tempfile.TemporaryDirectory(prefix="pks-init-plan-branch-") as temp:
            workspace = Path(temp).resolve()
            remote = "https://example.com/acme/backend.git"
            original = pks.InitPlan(
                project_name="Demo",
                project_id="demo",
                workspace=str(workspace),
                instance_name=pks.INSTANCE_NAME,
                repositories=[
                    pks.RepositorySpec(
                        id="backend", clone_url=remote,
                        target_name="backend", branch="missing-branch",
                    )
                ],
            )
            state = pks.new_state(original, "will_create")
            pks.repo_state(state, "backend").update(
                status="clone_failed",
                staging_path=str(workspace / ".pks-init" / "staging" / "backend"),
            )
            pks.save_state(workspace, state)
            args = argparse.Namespace(
                workspace=str(workspace),
                repo=[f"backend={remote}"],
                repo_branch=["backend=release"],
            )

            with self.assertRaises(pks.SystemExitWithCode) as raised:
                pks.prepare_resume_plan(args, interactive=False)

            self.assertEqual(raised.exception.code, pks.EXIT_BLOCKED)
            unchanged = pks.load_state(workspace)
            self.assertEqual(unchanged["plan_hash"], state["plan_hash"])
            self.assertEqual(
                pks.repo_state(unchanged, "backend")["staging_path"],
                state["repositories"][0]["staging_path"],
            )

    def test_prepare_resume_plan_blocks_changed_repository_url(self):
        with tempfile.TemporaryDirectory(prefix="pks-init-plan-resume-") as temp:
            workspace = Path(temp).resolve()
            original = pks.InitPlan(
                project_name="Demo",
                project_id="demo",
                workspace=str(workspace),
                instance_name=pks.INSTANCE_NAME,
                repositories=[
                    pks.RepositorySpec(
                        id="backend", clone_url="https://example.com/acme/backend.git",
                        target_name="backend",
                    )
                ],
            )
            state = pks.new_state(original, "will_create")
            pks.save_state(workspace, state)
            args = argparse.Namespace(
                workspace=str(workspace),
                repo=["backend=https://example.com/other/backend.git"],
            )

            with self.assertRaises(pks.SystemExitWithCode) as raised:
                pks.prepare_resume_plan(args, interactive=False)

            self.assertEqual(raised.exception.code, pks.EXIT_BLOCKED)

    def test_module_is_registered_as_a_required_runtime_asset(self):
        self.assertIn("pks_core/pks_init_plan.py", pks.REQUIRED_PRODUCT_FILES)
        self.assertIn("pks_core/pks_init_plan.py", PRODUCT_RUNTIME_REQUIRED_FILES)
        manifest = json.loads(
            (PRODUCT_ROOT / "product-manifest.json").read_text(encoding="utf-8")
        )
        self.assertIn("pks_core/pks_init_plan.py", manifest["runtime_scripts"])
        self.assertIn("tests/cli/test_init_plan_module.py", manifest["tests"])


if __name__ == "__main__":
    unittest.main()
