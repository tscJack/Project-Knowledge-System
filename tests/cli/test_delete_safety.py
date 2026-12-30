# -*- coding: utf-8 -*-
"""PKS deletion safety preflight regression tests."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable


def run(*args, cwd=None):
    return subprocess.run(
        [str(x) for x in args], cwd=cwd, capture_output=True,
        text=True, encoding="utf-8", errors="replace", shell=False,
    )


class DeleteSafetyCLITest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-delete-guard-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.workspace = self.tmp / "workspace"
        self.workspace.mkdir()
        self.instance = self.tmp / "project-pks"
        (self.instance / ".pks").mkdir(parents=True)
        self.repo = self.workspace / "backend"
        (self.repo / "src").mkdir(parents=True)
        (self.repo / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
        self.git("init", "-b", "main")
        self.git("add", "-A")
        self.git("-c", "user.name=pks-test", "-c", "user.email=pks@example.test",
                 "commit", "-m", "fixture")
        import yaml
        config = {
            "schema_version": 1,
            "pks": {"product_version": "0.1.0", "instance_name": "project-pks",
                    "instance_root": "."},
            "workspace": {"root": "../workspace", "agent_entry_mode": "manual"},
            "repositories": {
                "backend": {"path": "backend", "base": "workspace", "kind": "source"}
            },
            "privacy": {"never_store_secrets": True,
                        "never_store_personal_data": True,
                        "inspect_secret_file_contents": False},
        }
        (self.instance / ".pks" / "config.yaml").write_text(
            yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        self.scope = self.repo / "src"

    def git(self, *args):
        result = run("git", "-C", self.repo, *args, cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def check(self, *targets, recursive=False, scope=None, extra=()):
        args = [
            PY, str(PRODUCT_ROOT / "pks.py"), "safety", "delete-check",
            "--instance", str(self.instance),
            "--scope", str(scope or self.scope),
            "--json",
        ]
        for target in targets:
            args += ["--target", str(target)]
        if recursive:
            args.append("--recursive")
        args.extend(extra)
        result = run(*args, cwd=self.tmp)
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            self.fail(f"CLI did not return JSON: {result.stdout}\n{result.stderr}\n{exc}")
        return result, payload

    def test_exact_file_is_approval_required_and_never_deleted(self):
        target = self.scope / "app.py"
        result, payload = self.check(target)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(payload["status"], "approval_required")
        self.assertFalse(payload["deletion_executed"])
        self.assertTrue(target.exists())

    def test_target_outside_task_scope_is_blocked(self):
        target = self.repo / "README.md"
        target.write_text("readme\n", encoding="utf-8")
        result, payload = self.check(target)
        self.assertEqual(result.returncode, 4)
        self.assertEqual(payload["status"], "blocked")
        self.assertIn("任务范围", payload["errors"][0])

    def test_nested_git_repository_cannot_be_used_as_scope(self):
        nested = self.scope / "nested"
        nested.mkdir()
        result = run("git", "-C", nested, "init", "-b", "main")
        self.assertEqual(result.returncode, 0, result.stderr)
        file = nested / "nested.py"
        file.write_text("print('nested')\\n", encoding="utf-8")
        result, payload = self.check(file, scope=nested)
        self.assertEqual(result.returncode, 4)
        self.assertIn("嵌套 Git", payload["errors"][0])

    def test_file_inside_nested_git_repository_is_blocked(self):
        nested = self.scope / "nested"
        nested.mkdir()
        result = run("git", "-C", nested, "init", "-b", "main")
        self.assertEqual(result.returncode, 0, result.stderr)
        file = nested / "nested.py"
        file.write_text("print('nested')\\n", encoding="utf-8")
        result, payload = self.check(file, scope=self.scope)
        self.assertEqual(result.returncode, 4)
        self.assertIn("嵌套 Git", payload["errors"][0])

    def test_target_outside_active_repository_is_blocked(self):
        target = self.tmp / "outside.txt"
        target.write_text("user data", encoding="utf-8")
        result, payload = self.check(target)
        self.assertEqual(result.returncode, 4)
        self.assertEqual(payload["status"], "blocked")

    def test_repository_root_cannot_be_deleted(self):
        result, payload = self.check(self.repo, recursive=True, scope=self.scope)
        self.assertEqual(result.returncode, 4)
        self.assertIn("Repository 根目录", payload["errors"][0])

    def test_filesystem_root_is_blocked(self):
        result, payload = self.check(Path(self.tmp.anchor), recursive=True, scope=self.scope)
        self.assertEqual(result.returncode, 4)
        self.assertIn("磁盘根目录", payload["errors"][0])

    def test_scope_cannot_be_entire_active_repository_root(self):
        result, payload = self.check(self.scope / "app.py", scope=self.repo)
        self.assertEqual(result.returncode, 4)
        self.assertIn("不能等于整个 Source Repository 根目录", payload["errors"][0])

    def test_active_source_repository_root_inside_system_directory_is_blocked(self):
        from unittest import mock
        from pks_delete_guard import inspect_delete_plan
        with mock.patch.dict(os.environ, {"SystemRoot": str(self.repo)}):
            payload = inspect_delete_plan(
                instance_root=self.instance,
                scope_raw=str(self.scope),
                target_raws=[str(self.scope / "app.py")],
                product_root=PRODUCT_ROOT,
                home=self.tmp / "home",
            )
        self.assertEqual(payload["status"], "blocked")
        self.assertIn("Active Source Repository 根目录位于系统保护路径",
                      payload["errors"][0])

    def test_system_root_environment_directory_is_blocked(self):
        from unittest import mock
        from pks_delete_guard import _system_block_reason
        protected = self.tmp / "mock-windows"
        target = protected / "Windows" / "System32"
        target.mkdir(parents=True)
        with mock.patch.dict(os.environ, {"SystemRoot": str(protected)}):
            reason = _system_block_reason(target.resolve(), (self.tmp / "home").resolve())
        self.assertIsNotNone(reason)
        self.assertIn("受保护的操作系统目录", reason)

    def test_ssh_credential_directory_is_blocked(self):
        ssh_dir = self.scope / ".ssh"
        ssh_dir.mkdir()
        (ssh_dir / "id_ed25519").write_text("PRIVATE KEY", encoding="utf-8")
        result, payload = self.check(ssh_dir, recursive=True)
        self.assertEqual(result.returncode, 4)
        self.assertIn("受保护", payload["errors"][0])

    def test_pks_agent_rule_files_are_protected_from_deletion(self):
        protected_paths = (
            self.scope / "agent-system" / "CORE-RULES.md",
            self.scope / "agent-system" / "CORE-RULES.local.md",
            self.scope / "agent-system" / "CONTEXT-POLICY.md",
            self.scope / "agent-system" / "LANGUAGE-POLICY.md",
            self.scope / "agent-system" / "KNOWLEDGE-LIFECYCLE.md",
            self.scope / "retrieval" / "TASK-ROUTING.md",
            self.scope / "retrieval" / "RETRIEVAL-POLICY.md",
        )
        for target in protected_paths:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("PKS rule\n", encoding="utf-8")
            result, payload = self.check(target)
            self.assertEqual(result.returncode, 4, str(target) + "\n" + result.stdout)
            self.assertEqual(payload["status"], "blocked")
            self.assertIn("受保护", payload["errors"][0])

    def test_protected_dotenv_file_is_blocked(self):
        target = self.scope / ".env"
        target.write_text("SECRET=not-read\n", encoding="utf-8")
        result, payload = self.check(target)
        self.assertEqual(result.returncode, 4)
        self.assertIn("受保护", payload["errors"][0])

    def test_special_filesystem_objects_are_blocked(self):
        if os.name == "nt" or not hasattr(os, "mkfifo"):
            self.skipTest("FIFO fixture is not available on this platform")
        target = self.scope / "pipe"
        os.mkfifo(target)
        result, payload = self.check(target)
        self.assertEqual(result.returncode, 4)
        self.assertIn("不是普通文件或目录", payload["errors"][0])
        self.assertTrue(target.exists())

    def test_recursive_directory_with_special_file_is_blocked(self):
        if os.name == "nt" or not hasattr(os, "mkfifo"):
            self.skipTest("FIFO fixture is not available on this platform")
        folder = self.scope / "with-pipe"
        folder.mkdir()
        os.mkfifo(folder / "pipe")
        result, payload = self.check(folder, recursive=True)
        self.assertEqual(result.returncode, 4)
        self.assertIn("非普通文件系统对象", payload["errors"][0])
        self.assertTrue((folder / "pipe").exists())

    def test_recursive_directory_requires_explicit_flag(self):
        folder = self.scope / "generated"
        folder.mkdir()
        (folder / "a.txt").write_text("a", encoding="utf-8")
        result, payload = self.check(folder)
        self.assertEqual(result.returncode, 4)
        self.assertIn("--recursive", payload["errors"][0])

    def test_recursive_directory_reports_inventory(self):
        folder = self.scope / "generated"
        folder.mkdir()
        (folder / "a.txt").write_text("1234", encoding="utf-8")
        (folder / "b.txt").write_text("12", encoding="utf-8")
        result, payload = self.check(folder, recursive=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        item = payload["targets"][0]
        self.assertEqual(item["file_count"], 2)
        self.assertEqual(item["total_bytes"], 6)
        self.assertEqual(item["decision"], "approval_required")
        self.assertTrue(folder.exists())

    def test_recursive_directory_containing_secret_is_blocked(self):
        folder = self.scope / "mixed"
        folder.mkdir()
        (folder / "ordinary.txt").write_text("ok", encoding="utf-8")
        (folder / ".env").write_text("SECRET=not-read\n", encoding="utf-8")
        result, payload = self.check(folder, recursive=True)
        self.assertEqual(result.returncode, 4)
        self.assertIn("受保护", payload["errors"][0])


    def test_uncommitted_file_is_reported_without_reading_contents(self):
        target = self.scope / "private.key"
        target.write_text("PRIVATE KEY MATERIAL MUST NOT BE READ", encoding="utf-8")
        result, payload = self.check(target)
        self.assertEqual(result.returncode, 4)
        self.assertIn("受保护", payload["errors"][0])
        self.assertTrue(target.exists())

    def test_git_uncommitted_changes_are_reported(self):
        target = self.scope / "app.py"
        target.write_text("print('changed')\n", encoding="utf-8")
        result, payload = self.check(target)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        item = payload["targets"][0]
        self.assertGreaterEqual(item["git_change_count"], 1)
        self.assertTrue(target.exists())

    def test_git_metadata_is_protected(self):
        from pks_delete_guard import _scan_directory
        with self.assertRaises(ValueError) as caught:
            _scan_directory(self.repo)
        self.assertIn(".git", str(caught.exception))

    def test_task_scope_cannot_be_protected_git_metadata(self):
        result, payload = self.check(self.scope / "app.py", scope=self.repo / ".git")
        self.assertEqual(result.returncode, 4)
        self.assertIn("任务 scope 包含受保护的关键路径", payload["errors"][0])

    def test_wildcard_target_is_rejected(self):
        result, payload = self.check(str(self.scope / "*.py"))
        self.assertEqual(result.returncode, 4)
        self.assertIn("通配符", payload["errors"][0])

    def test_overlapping_targets_are_rejected(self):
        folder = self.scope / "overlap"
        folder.mkdir()
        child = folder / "child.txt"
        child.write_text("x", encoding="utf-8")
        result, payload = self.check(folder, child, recursive=True)
        self.assertEqual(result.returncode, 4)
        self.assertIn("重叠", payload["errors"][0])

    def test_symlink_escape_is_blocked(self):
        outside = self.tmp / "outside-link-target"
        outside.mkdir()
        link = self.scope / "escape"
        try:
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("当前环境不允许创建目录 Symbolic Link / Junction")
        result, payload = self.check(link, recursive=True)
        self.assertEqual(result.returncode, 4)
        self.assertIn("Symbolic Link / Junction", payload["errors"][0])

    def test_no_delete_confirmation_switch_exists(self):
        result = run(
            PY, str(PRODUCT_ROOT / "pks.py"), "safety", "delete-check",
            "--instance", self.instance, "--scope", self.scope,
            "--target", self.scope / "app.py", "--yes",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unrecognized arguments", result.stderr)

    def test_invalid_scope_is_blocked(self):
        result, payload = self.check(self.scope / "app.py", scope=self.tmp)
        self.assertEqual(result.returncode, 4)
        self.assertIn("active", payload["errors"][0])


if __name__ == "__main__":
    unittest.main()
