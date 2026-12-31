# -*- coding: utf-8 -*-
"""Initialization command module boundary and CLI lifecycle regression tests."""
from __future__ import annotations

import argparse
import inspect
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))

import pks  # noqa: E402
import pks_init_command  # noqa: E402
from pks_paths import PRODUCT_RUNTIME_REQUIRED_FILES  # noqa: E402


class InitializationCommandModuleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pks-init-command-")
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name)

    def test_compatibility_wrappers_preserve_original_signatures(self):
        expected = {
            "install_deps_and_relaunch": ["args", "plan", "entry", "entry_status"],
            "stdin_is_tty": [],
            "print_noninteractive_mode_notice": ["auto_detected"],
            "print_noninteractive_command_examples": [],
            "load_pointer": ["workspace"],
            "already_initialized_report": ["workspace", "pointer"],
            "cmd_init": ["args"],
        }
        dispatches = {
            "install_deps_and_relaunch": "run_install_deps_and_relaunch",
            "stdin_is_tty": "run_stdin_is_tty",
            "print_noninteractive_mode_notice": "run_print_noninteractive_mode_notice",
            "print_noninteractive_command_examples": "run_print_noninteractive_command_examples",
            "load_pointer": "run_load_pointer",
            "already_initialized_report": "run_already_initialized_report",
            "cmd_init": "run_cmd_init",
        }
        for name, parameters in expected.items():
            with self.subTest(function=name):
                self.assertTrue(callable(getattr(pks_init_command, name)))
                self.assertEqual(
                    list(inspect.signature(getattr(pks, name)).parameters),
                    parameters,
                )
                self.assertIn(
                    dispatches[name], getattr(pks, name).__code__.co_names
                )
        for name in (
            "install_deps_and_relaunch", "stdin_is_tty",
            "print_noninteractive_mode_notice", "print_noninteractive_command_examples",
            "load_pointer", "already_initialized_report",
        ):
            self.assertTrue(
                getattr(getattr(pks, name), "__pks_init_command_compat__", False)
            )

    def test_compatibility_wrappers_forward_arguments_and_live_context(self):
        args = argparse.Namespace(non_interactive=True)
        plan, pointer = object(), {"project_id": "demo"}
        cases = (
            ("run_install_deps_and_relaunch",
             (args, plan, "AGENTS.md", "will_create", pks.__dict__),
             lambda: pks.install_deps_and_relaunch(args, plan, "AGENTS.md", "will_create")),
            ("run_stdin_is_tty", (pks.__dict__,), lambda: pks.stdin_is_tty()),
            ("run_print_noninteractive_mode_notice",
             (True, pks.__dict__),
             lambda: pks.print_noninteractive_mode_notice(auto_detected=True)),
            ("run_print_noninteractive_command_examples",
             (pks.__dict__,), lambda: pks.print_noninteractive_command_examples()),
            ("run_load_pointer", (self.workspace, pks.__dict__),
             lambda: pks.load_pointer(self.workspace)),
            ("run_already_initialized_report",
             (self.workspace, pointer, pks.__dict__),
             lambda: pks.already_initialized_report(self.workspace, pointer)),
            ("run_cmd_init", (args, pks.__dict__), lambda: pks.cmd_init(args)),
        )
        for name, expected, invoke in cases:
            with self.subTest(dispatch=name), mock.patch.object(
                pks_init_command, name, return_value="delegated"
            ) as dispatch:
                self.assertEqual(invoke(), "delegated")
                dispatch.assert_called_once_with(*expected)

    def test_context_binding_refreshes_hooks_and_fails_closed(self):
        context = dict(pks.__dict__)
        sentinel = object()
        context["_status"] = sentinel
        pks_init_command._bind_context(context)
        self.assertIs(pks_init_command._status, sentinel)
        self.assertTrue(all(hook is None for hook in pks_init_command._HOOKS.values()))
        pks_init_command._bind_context(pks.__dict__)
        with self.assertRaisesRegex(RuntimeError, "context is incomplete"):
            pks_init_command._bind_context({})

    def test_external_mock_for_a_moved_helper_remains_an_active_hook(self):
        with mock.patch.object(pks, "stdin_is_tty", return_value=False) as hook:
            pks_init_command._bind_context(pks.__dict__)
            self.assertIs(pks_init_command._HOOKS["stdin_is_tty"], hook)
            self.assertFalse(
                pks_init_command._call_helper(
                    "stdin_is_tty", pks_init_command.stdin_is_tty
                )
            )
            hook.assert_called_once_with()

    def test_cmd_init_writes_original_cwd_back_to_cli_context(self):
        original = pks._INIT_CWD
        try:
            args = argparse.Namespace(non_interactive=False, verbose=False)
            with mock.patch.object(Path, "cwd", return_value=self.workspace), \
                 mock.patch.object(pks, "_banner"), \
                 mock.patch.object(pks, "stdin_is_tty", return_value=False), \
                 mock.patch.object(pks, "check_product_files", return_value=["missing"]), \
                 mock.patch.object(pks, "_status"):
                result = pks.cmd_init(args)
            self.assertEqual(result, pks.EXIT_BLOCKED)
            self.assertEqual(pks._INIT_CWD, self.workspace)
        finally:
            pks._INIT_CWD = original

    def test_dependency_relaunch_uses_product_root_pks_entrypoint(self):
        args = argparse.Namespace(
            non_interactive=True,
            workspace=str(self.workspace / "workspace"),
            instance_path=str(self.workspace / "instance"),
            app="https://example.test/acme/app.git",
            app_branch="develop",
            backend="https://example.test/acme/backend.git",
            backend_branch="main",
            frontend="https://example.test/acme/frontend.git",
            frontend_branch="release",
            project_name="Demo",
            project_id="demo",
            repo=["extra=https://example.test/acme/extra.git"],
            local_repo=["local=" + str(self.workspace / "local")],
            repo_branch=["extra=feature/test"],
            dry_run=True,
            resume=True,
            reconfigure=True,
            verbose=True,
        )
        vpy = self.workspace / ".venv" / "Scripts" / "python.exe"
        completed = SimpleNamespace(returncode=0)
        with mock.patch.object(pks, "venv_python", return_value=vpy), \
             mock.patch.object(pks.subprocess, "run", side_effect=[completed, completed, completed]) as run, \
             mock.patch.object(pks, "_status"), \
             mock.patch.object(pks, "out"):
            result = pks.install_deps_and_relaunch(args, object(), "AGENTS.md", "will_create")

        self.assertEqual(result, 0)
        self.assertEqual(run.call_count, 3)
        relaunch_argv = run.call_args_list[2].args[0]
        self.assertEqual(relaunch_argv[0], str(vpy))
        self.assertEqual(
            relaunch_argv[1], str((PRODUCT_ROOT / "pks.py").resolve())
        )
        self.assertNotIn("pks_init_command.py", relaunch_argv[1])
        for flag in (
            "--workspace", "--instance-path", "--app", "--backend",
            "--frontend", "--project-name", "--project-id", "--repo",
            "--local-repo", "--repo-branch", "--non-interactive", "--yes",
            "--dry-run", "--resume", "--reconfigure", "--verbose",
        ):
            self.assertIn(flag, relaunch_argv)
        self.assertEqual(run.call_args_list[2].kwargs["shell"], False)
        self.assertEqual(run.call_args_list[2].kwargs["env"][pks.VENV_RELAUNCH_MARK], "1")

    def test_load_pointer_handles_missing_valid_and_invalid_files(self):
        self.assertIsNone(pks.load_pointer(self.workspace))
        pointer = self.workspace / ".pks-workspace.yaml"
        pointer.write_text("schema_version: 1\nproject_id: demo\n", encoding="utf-8")
        self.assertEqual(pks.load_pointer(self.workspace), {
            "schema_version": 1, "project_id": "demo"
        })
        pointer.write_text(":", encoding="utf-8")
        self.assertIsNone(pks.load_pointer(self.workspace))

    def test_already_initialized_report_blocks_missing_instance_without_mutation(self):
        missing = self.workspace / "missing-instance"
        with mock.patch.object(pks, "_status"), mock.patch.object(pks, "out"):
            result = pks.already_initialized_report(
                self.workspace,
                {"pks_instance_path": str(missing), "project_id": "demo"},
            )
        self.assertEqual(result, pks.EXIT_BLOCKED)
        self.assertFalse(missing.exists())

    def test_module_is_registered_in_product_runtime_and_test_manifest(self):
        self.assertIn("pks_core/pks_init_command.py", pks.REQUIRED_PRODUCT_FILES)
        self.assertIn("pks_core/pks_init_command.py", PRODUCT_RUNTIME_REQUIRED_FILES)
        manifest = json.loads(
            (PRODUCT_ROOT / "product-manifest.json").read_text(encoding="utf-8")
        )
        self.assertIn("pks_core/pks_init_command.py", manifest["runtime_scripts"])
        self.assertIn("tests/cli/test_init_command_module.py", manifest["tests"])


if __name__ == "__main__":
    unittest.main()
