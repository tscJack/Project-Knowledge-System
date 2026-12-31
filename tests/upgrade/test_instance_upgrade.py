# -*- coding: utf-8 -*-
"""Instance Upgrade 回归测试：兼容性、基线保护、备份、回滚与用户数据边界。"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
from pks_instance_upgrade import (  # noqa: E402
    EXIT_BLOCKED,
    EXIT_OK,
    initialize_managed_lock,
    run_instance_upgrade,
)

PY = sys.executable
FILES = {
    "agent-system/CORE-RULES.md": "旧版核心规则\n",
    "README.md": "旧版实例说明\n",
}


def git(path: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(path), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        shell=False, check=False,
    )


class InstanceUpgradeTest(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="pks-upgrade-test-"))
        self.addCleanup(shutil.rmtree, self.temp, ignore_errors=True)
        self.product = self.temp / "product"
        self.instance = self.temp / "workspace" / "project-pks"
        self._make_product()
        self._make_instance()
        self.assertTrue(initialize_managed_lock(self.instance, self.product, "0.1.0"))

    def _make_product(self):
        (self.product / "templates" / "instance" / "agent-system").mkdir(parents=True)
        (self.product / "templates" / "instance" / "README.md").parent.mkdir(parents=True, exist_ok=True)
        (self.product / "pks_core").mkdir()
        (self.product / "tools" / "quality").mkdir(parents=True)
        (self.product / "schemas").mkdir()
        (self.product / "pks.py").write_text("# product cli\n", encoding="utf-8")
        (self.product / "tools" / "quality" / "pks_check.py").write_text("# checker\n", encoding="utf-8")
        (self.product / "pks_core" / "pks_instance_upgrade.py").write_text("# upgrade\n", encoding="utf-8")
        shutil.copyfile(PRODUCT_ROOT / "schemas" / "config.schema.json",
                        self.product / "schemas" / "config.schema.json")
        for rel, body in FILES.items():
            source = self.product / "templates" / "instance" / rel
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text(body, encoding="utf-8")
        manifest = {
            "product_name": "PKS Test",
            "product_version": "0.1.0",
            "instance_upgrade": {
                "protocol_version": 1,
                "minimum_instance_version": "0.1.0-0",
                "maximum_instance_version_exclusive": None,
                "minimum_protocol_version": 1,
            },
            "instance_template": [
                "templates/instance/agent-system/CORE-RULES.md",
                "templates/instance/README.md",
            ],
        }
        (self.product / "product-manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def _manifest(self) -> dict:
        path = self.product / "product-manifest.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def _write_manifest(self, value: dict):
        (self.product / "product-manifest.json").write_text(
            json.dumps(value, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def _make_instance(self, *, with_files=True):
        (self.instance / ".pks").mkdir(parents=True, exist_ok=True)
        (self.instance / "agent-system").mkdir(parents=True, exist_ok=True)
        (self.instance / ".gitignore").write_text(
            ".pks/local-paths.yaml\n", encoding="utf-8"
        )
        config = {
            "schema_version": 1,
            "pks": {
                "product_version": "0.1.0",
                "instance_name": "project-pks",
                "instance_root": ".",
            },
            "workspace": {"root": "..", "agent_entry_mode": "manual"},
            "repositories": {},
            "privacy": {
                "never_store_secrets": True,
                "never_store_personal_data": True,
                "inspect_secret_file_contents": False,
            },
        }
        (self.instance / ".pks" / "config.yaml").write_text(
            yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        if with_files:
            for rel in FILES:
                target = self.instance / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(FILES[rel], encoding="utf-8")
        init = git(self.instance, "init", "-b", "main")
        self.assertEqual(init.returncode, 0, init.stderr)
        self.assertEqual(git(self.instance, "add", "-A").returncode, 0)
        commit = git(self.instance, "-c", "user.name=pks-test",
                     "-c", "user.email=pks-test@example.com",
                     "commit", "-m", "fixture")
        self.assertEqual(commit.returncode, 0, commit.stderr)

    def _capture(self, *, apply=False, accept=None, show_diff=False,
                 diff_file=None, details=False):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            result = run_instance_upgrade(
                self.instance, self.product, apply=apply,
                accept_managed=list(accept or []), show_diff=show_diff,
                diff_file=diff_file, details=details,
            )
        return result, output.getvalue()

    def test_managed_update_detects_same_product_version_revision_and_backs_up(self):
        source = self.product / "templates" / "instance" / "agent-system" / "CORE-RULES.md"
        source.write_text("新版核心规则\n", encoding="utf-8")
        result, output = self._capture()
        self.assertEqual(result, EXIT_OK, output)
        self.assertNotIn("受管文件差异预览", output)
        self.assertNotIn("新版核心规则", output)
        self.assertIn("文件处理摘要", output)
        self.assertIn("需要关注", output)

        result, output = self._capture(show_diff=True)
        self.assertEqual(result, EXIT_OK, output)
        self.assertIn("受管文件差异预览", output)
        self.assertIn("新版核心规则", output)

        result, output = self._capture(diff_file="agent-system/CORE-RULES.md")
        self.assertEqual(result, EXIT_OK, output)
        self.assertIn("新版核心规则", output)
        self.assertNotIn("README.md", output)

        result, output = self._capture(details=True)
        self.assertEqual(result, EXIT_OK, output)
        self.assertIn("完整文件清单", output)
        self.assertEqual((self.instance / "agent-system" / "CORE-RULES.md").read_text(
            encoding="utf-8"), FILES["agent-system/CORE-RULES.md"])

        result, output = self._capture(apply=True)
        self.assertEqual(result, EXIT_OK, output)
        self.assertEqual((self.instance / "agent-system" / "CORE-RULES.md").read_text(
            encoding="utf-8"), "新版核心规则\n")
        config = yaml.safe_load((self.instance / ".pks" / "config.yaml").read_text(
            encoding="utf-8"))
        self.assertEqual(config["pks"]["product_version"], "0.1.0")
        self.assertIn("[备份]", output)
        lock = yaml.safe_load((self.instance / ".pks" / "managed-files.lock.yaml").read_text(
            encoding="utf-8"))
        self.assertEqual(lock["product_version"], "0.1.0")
        self.assertEqual(lock["managed_files"]["agent-system/CORE-RULES.md"]["state"], "managed")

    def test_optional_local_core_rules_are_loaded_without_lowering_product_priority(self):
        template_root = PRODUCT_ROOT / "templates" / "instance"
        example_root = PRODUCT_ROOT / "examples" / "example-instance"
        entry = (template_root / "AGENTS.md").read_text(encoding="utf-8")
        example_entry = (example_root / "AGENTS.md").read_text(encoding="utf-8")
        product_rules = (PRODUCT_ROOT / "core" / "agent-system" / "CORE-RULES.md").read_text(
            encoding="utf-8"
        )
        instance_rules = (
            template_root / "agent-system" / "CORE-RULES.md"
        ).read_text(encoding="utf-8")
        example_rules = (
            example_root / "agent-system" / "CORE-RULES.md"
        ).read_text(encoding="utf-8")
        context = (
            template_root / "agent-system" / "CONTEXT-POLICY.md"
        ).read_text(encoding="utf-8")
        example_context = (
            example_root / "agent-system" / "CONTEXT-POLICY.md"
        ).read_text(encoding="utf-8")

        self.assertEqual(entry, example_entry)
        self.assertEqual(product_rules, instance_rules)
        self.assertEqual(product_rules, example_rules)
        self.assertEqual(context, example_context)
        self.assertIn("agent-system/CORE-RULES.local.md", entry)
        self.assertIn("仅当文件存在时读取", entry)
        self.assertIn("产品规则优先级高于所有 Instance 本地补充规则", entry)
        self.assertIn("可选本地扩展仅在存在时额外加载", context)
        startup = context.split("## 1. 默认启动集", 1)[1].split("## 2. 按需加载", 1)[0]
        startup_items = [
            line.strip() for line in startup.splitlines()
            if line.strip().startswith(("1.", "2.", "3."))
        ]
        self.assertIn("1. 实例根 `AGENTS.md`；", startup_items)
        self.assertIn("2. `agent-system/CORE-RULES.md`；", startup_items)
        self.assertIn(
            "3. `agent-system/CORE-RULES.local.md`（可选，仅在存在时读取）。",
            startup_items,
        )
        self.assertFalse(any("TASK-ROUTING.md" in line for line in startup_items))
        self.assertFalse(any("RETRIEVAL-POLICY.md" in line for line in startup_items))

    def test_cli_exposes_on_demand_upgrade_detail_options(self):
        result = subprocess.run(
            [PY, str(PRODUCT_ROOT / "pks.py"), "instance", "upgrade", "--help"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            shell=False, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for option in ("--details", "--show-diff", "--diff-file"):
            self.assertIn(option, result.stdout)

    def test_diff_file_rejects_unknown_or_unsafe_path(self):
        for path in ("missing.md", "../outside.md", ".pks/config.yaml"):
            result, output = self._capture(diff_file=path)
            self.assertEqual(result, EXIT_BLOCKED, path + "\n" + output)
            self.assertIn("--diff-file", output)

    def test_legacy_instance_without_baseline_reports_upgrade_even_when_files_match(self):
        lock_path = self.instance / ".pks" / "managed-files.lock.yaml"
        lock_path.unlink()
        result, output = self._capture()
        self.assertEqual(result, EXIT_OK, output)
        self.assertIn("[只读预检] 检测到 Instance 需要同步", output)
        self.assertNotIn("已与当前 Product Runtime 一致", output)
        self.assertTrue(lock_path.is_file() is False)

    def test_upgrade_preserves_existing_managed_file_permissions(self):
        if os.name == "nt":
            self.skipTest("Windows ACL/mode semantics are not equivalent to POSIX mode bits")
        target = self.instance / "agent-system" / "CORE-RULES.md"
        target.chmod(0o640)
        source = self.product / "templates" / "instance" / "agent-system" / "CORE-RULES.md"
        source.write_text("permission-preserving new rules\n", encoding="utf-8")
        result, output = self._capture(apply=True)
        self.assertEqual(result, EXIT_OK, output)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)

    def test_local_modification_is_preserved_then_can_be_explicitly_accepted(self):
        target = self.instance / "agent-system" / "CORE-RULES.md"
        target.write_text("项目人工补充规则\n", encoding="utf-8")
        source = self.product / "templates" / "instance" / "agent-system" / "CORE-RULES.md"
        source.write_text("产品第二版规则\n", encoding="utf-8")

        result, output = self._capture(apply=True)
        self.assertEqual(result, EXIT_OK, output)
        self.assertEqual(target.read_text(encoding="utf-8"), "项目人工补充规则\n")
        lock = yaml.safe_load((self.instance / ".pks" / "managed-files.lock.yaml").read_text(
            encoding="utf-8"))
        self.assertEqual(lock["managed_files"]["agent-system/CORE-RULES.md"]["state"],
                         "preserved_local")

        source.write_text("产品第三版规则\n", encoding="utf-8")
        result, output = self._capture(
            apply=True, accept=["agent-system/CORE-RULES.md"]
        )
        self.assertEqual(result, EXIT_OK, output)
        self.assertEqual(target.read_text(encoding="utf-8"), "产品第三版规则\n")
        lock = yaml.safe_load((self.instance / ".pks" / "managed-files.lock.yaml").read_text(
            encoding="utf-8"))
        self.assertEqual(lock["managed_files"]["agent-system/CORE-RULES.md"]["state"], "managed")

    def test_preserved_local_identity_survives_matching_template_and_future_template_change(self):
        target = self.instance / "agent-system" / "CORE-RULES.md"
        source = self.product / "templates" / "instance" / "agent-system" / "CORE-RULES.md"
        lock_path = self.instance / ".pks" / "managed-files.lock.yaml"
        lock = yaml.safe_load(lock_path.read_text(encoding="utf-8"))
        lock["managed_files"]["agent-system/CORE-RULES.md"]["state"] = "preserved_local"
        lock["managed_files"]["agent-system/CORE-RULES.md"]["sha256"] = hashlib.sha256(
            target.read_bytes()
        ).hexdigest()
        lock_path.write_text(yaml.safe_dump(lock, allow_unicode=True, sort_keys=False),
                             encoding="utf-8")

        # 其他模板变化导致 Product Revision 变化，但本文件内容与模板相同。
        other = self.product / "templates" / "instance" / "README.md"
        other.write_text(other.read_text(encoding="utf-8") + "\nrevision change\n",
                         encoding="utf-8")
        result, output = self._capture(apply=True)
        self.assertEqual(result, EXIT_OK, output)
        self.assertEqual(target.read_bytes(), source.read_bytes())
        lock = yaml.safe_load(lock_path.read_text(encoding="utf-8"))
        self.assertEqual(lock["managed_files"]["agent-system/CORE-RULES.md"]["state"],
                         "preserved_local")

        # 后续本文件模板变化时，仍不得自动覆盖。
        source.write_text("未来产品规则\n", encoding="utf-8")
        result, output = self._capture(apply=True)
        self.assertEqual(result, EXIT_OK, output)
        self.assertEqual(target.read_text(encoding="utf-8"), FILES["agent-system/CORE-RULES.md"])
        lock = yaml.safe_load(lock_path.read_text(encoding="utf-8"))
        self.assertEqual(lock["managed_files"]["agent-system/CORE-RULES.md"]["state"],
                         "preserved_local")

        # 只有用户明确接受才解除保护。
        result, output = self._capture(apply=True, accept=["agent-system/CORE-RULES.md"])
        self.assertEqual(result, EXIT_OK, output)
        self.assertEqual(target.read_text(encoding="utf-8"), "未来产品规则\n")
        lock = yaml.safe_load(lock_path.read_text(encoding="utf-8"))
        self.assertEqual(lock["managed_files"]["agent-system/CORE-RULES.md"]["state"], "managed")

    def test_upgrade_writes_backup_integrity_manifest_and_execution_report(self):
        source = self.product / "templates" / "instance" / "agent-system" / "CORE-RULES.md"
        source.write_text("升级后的规则\n", encoding="utf-8")
        result, output = self._capture(apply=True)
        self.assertEqual(result, EXIT_OK, output)
        self.assertIn("[报告]", output)
        backup_line = next(line for line in output.splitlines() if "[备份]" in line)
        backup_root = Path(backup_line.split("：", 1)[1])
        manifest = json.loads((backup_root / "BACKUP-MANIFEST.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["backup_integrity"], "passed")
        for entry in manifest["files"]:
            backup_file = backup_root / entry["backup_path"]
            self.assertEqual(hashlib.sha256(backup_file.read_bytes()).hexdigest(), entry["sha256"])
        report = (backup_root / "UPGRADE-REPORT.md").read_text(encoding="utf-8")
        self.assertIn("升级后完整性", report)
        self.assertIn("agent-system/CORE-RULES.md", report)

    def test_legacy_instance_without_baseline_is_not_silently_overwritten(self):
        self.assertTrue((self.instance / ".pks" / "managed-files.lock.yaml").exists())
        (self.instance / ".pks" / "managed-files.lock.yaml").unlink()
        source = self.product / "templates" / "instance" / "agent-system" / "CORE-RULES.md"
        source.write_text("当前产品规则\n", encoding="utf-8")

        result, output = self._capture(apply=True)
        self.assertEqual(result, EXIT_OK, output)
        self.assertEqual((self.instance / "agent-system" / "CORE-RULES.md").read_text(
            encoding="utf-8"), FILES["agent-system/CORE-RULES.md"])
        self.assertIn("缺少基线", output)
        lock = yaml.safe_load((self.instance / ".pks" / "managed-files.lock.yaml").read_text(
            encoding="utf-8"))
        self.assertEqual(lock["managed_files"]["agent-system/CORE-RULES.md"]["state"],
                         "preserved_local")

    def test_missing_managed_file_is_added_without_touching_user_data(self):
        target = self.instance / "README.md"
        target.unlink()
        profile = self.instance / "project" / "PROFILE.yaml"
        profile.parent.mkdir(parents=True)
        profile.write_text("user-owned-profile: keep\n", encoding="utf-8")
        knowledge = self.instance / "knowledge" / "notes.md"
        knowledge.parent.mkdir(parents=True)
        knowledge.write_text("user-owned-knowledge: keep\n", encoding="utf-8")

        result, output = self._capture(apply=True)
        self.assertEqual(result, EXIT_OK, output)
        self.assertEqual(target.read_text(encoding="utf-8"), FILES["README.md"])
        self.assertEqual(profile.read_text(encoding="utf-8"), "user-owned-profile: keep\n")
        self.assertEqual(knowledge.read_text(encoding="utf-8"), "user-owned-knowledge: keep\n")

    def test_removed_managed_source_is_reported_but_never_deleted(self):
        retired_file = self.instance / "README.md"
        manifest = self._manifest()
        manifest["instance_template"].remove("templates/instance/README.md")
        self._write_manifest(manifest)
        source_deleted = self.product / "templates" / "instance" / "README.md"
        source_deleted.unlink()

        result, output = self._capture(apply=True)
        self.assertEqual(result, EXIT_OK, output)
        self.assertTrue(retired_file.exists())
        self.assertIn("旧版遗留文件（仅保留，不自动删除）", output)
        self.assertIn("[保留] README.md", output)

    def test_incompatible_instance_version_is_blocked_without_writes(self):
        cfg_path = self.instance / ".pks" / "config.yaml"
        config = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        config["pks"]["product_version"] = "0.0.9"
        cfg_path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
        source = self.product / "templates" / "instance" / "README.md"
        source.write_text("must not apply\n", encoding="utf-8")

        result, output = self._capture(apply=True)
        self.assertEqual(result, EXIT_BLOCKED, output)
        self.assertEqual((self.instance / "README.md").read_text(encoding="utf-8"),
                         FILES["README.md"])
        self.assertIn("低于当前产品支持的最低版本", output)

    def test_invalid_instance_config_is_blocked(self):
        cfg_path = self.instance / ".pks" / "config.yaml"
        cfg_path.write_text("schema_version: 1\npks: invalid\n", encoding="utf-8")
        result, output = self._capture(apply=True)
        self.assertEqual(result, EXIT_BLOCKED, output)
        self.assertIn("Schema 校验失败", output)

    def test_write_failure_rolls_back_every_changed_file(self):
        source = self.product / "templates" / "instance" / "agent-system" / "CORE-RULES.md"
        source.write_text("transactional new rules\n", encoding="utf-8")
        import pks_instance_upgrade as upgrade
        original_atomic_write = upgrade._atomic_write
        calls = {"count": 0}

        def fail_second_write(path, data, mode=None):
            calls["count"] += 1
            if calls["count"] == 2:
                raise OSError("injected write failure")
            return original_atomic_write(path, data, mode)

        with mock.patch.object(upgrade, "_atomic_write", side_effect=fail_second_write):
            result, output = self._capture(apply=True)
        self.assertNotEqual(result, EXIT_OK)
        self.assertEqual((self.instance / "agent-system" / "CORE-RULES.md").read_text(
            encoding="utf-8"), FILES["agent-system/CORE-RULES.md"])
        config = yaml.safe_load((self.instance / ".pks" / "config.yaml").read_text(
            encoding="utf-8"))
        self.assertEqual(config["pks"]["product_version"], "0.1.0")
        self.assertIn("已尝试回滚", output)

    def test_up_to_date_instance_is_a_noop_without_new_backup(self):
        result, output = self._capture(apply=True)
        self.assertEqual(result, EXIT_OK, output)
        self.assertIn("无需写入或创建备份", output)
        self.assertNotIn("[备份]", output)

    def test_minimum_upgrade_protocol_blocks_old_lock(self):
        manifest = self._manifest()
        manifest["instance_upgrade"]["protocol_version"] = 2
        manifest["instance_upgrade"]["minimum_protocol_version"] = 2
        self._write_manifest(manifest)
        result, output = self._capture(apply=True)
        self.assertEqual(result, EXIT_BLOCKED, output)
        self.assertIn("低于当前产品支持的最低协议", output)

    def test_semver_prerelease_is_older_than_its_release(self):
        manifest = self._manifest()
        manifest["product_version"] = "0.1.0-rc.1"
        self._write_manifest(manifest)
        result, output = self._capture(apply=True)
        self.assertEqual(result, EXIT_BLOCKED, output)
        self.assertIn("拒绝降级", output)

    def test_semver_build_metadata_does_not_change_precedence(self):
        manifest = self._manifest()
        manifest["product_version"] = "0.1.0+build.2"
        self._write_manifest(manifest)
        result, output = self._capture(apply=True)
        self.assertEqual(result, EXIT_OK, output)
        self.assertNotIn("拒绝降级", output)

    def test_legacy_dev_version_is_compatible_with_release(self):
        cfg_path = self.instance / ".pks" / "config.yaml"
        config = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        config["pks"]["product_version"] = "0.1.0-dev"
        cfg_path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
        result, output = self._capture()
        self.assertEqual(result, EXIT_OK, output)
        self.assertNotIn("低于当前产品支持的最低版本", output)
        self.assertNotIn("拒绝降级", output)

    def test_product_downgrade_is_blocked(self):
        cfg_path = self.instance / ".pks" / "config.yaml"
        config = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        config["pks"]["product_version"] = "0.2.0"
        cfg_path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
        result, output = self._capture(apply=True)
        self.assertEqual(result, EXIT_BLOCKED, output)
        self.assertIn("拒绝降级", output)

    def test_b0_creates_managed_file_baseline_for_new_instance(self):
        workspace = self.temp / "b0-workspace"
        backend = workspace / "backend"
        backend.mkdir(parents=True)
        (backend / "README.md").write_text("# backend\\n", encoding="utf-8")
        git_init = git(backend, "init", "-b", "main")
        self.assertEqual(git_init.returncode, 0, git_init.stderr)
        self.assertEqual(git(backend, "add", "-A").returncode, 0)
        git_commit = git(
            backend, "-c", "user.name=pks-test", "-c",
            "user.email=pks-test@example.com", "commit", "-m", "fixture"
        )
        self.assertEqual(git_commit.returncode, 0, git_commit.stderr)
        result = subprocess.run(
            [PY, str(PRODUCT_ROOT / "tools" / "bootstrap" / "b0_install.py"),
             "--workspace", str(workspace), "--repo", f"backend={backend}",
             "--git", "--entry", "none"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            shell=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        instance = workspace / "project-pks"
        lock_path = instance / ".pks" / "managed-files.lock.yaml"
        self.assertTrue(lock_path.is_file(), result.stdout + result.stderr)
        lock = yaml.safe_load(lock_path.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(lock["managed_files"]), 10)
        self.assertEqual(lock["managed_files"]["agent-system/CORE-RULES.md"]["state"],
                         "managed")
        self.assertNotIn(str(workspace), lock_path.read_text(encoding="utf-8"))

    def test_cli_exposes_instance_upgrade_subcommand(self):
        result = subprocess.run(
            [PY, str(PRODUCT_ROOT / "pks.py"), "instance", "upgrade", "--help"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            shell=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("--accept-managed", result.stdout)
        self.assertIn("--instance", result.stdout)

    def test_managed_target_symlink_is_blocked(self):
        target = self.instance / "agent-system" / "CORE-RULES.md"
        outside = self.temp / "outside.md"
        outside.write_text("outside data\\n", encoding="utf-8")
        target.unlink()
        try:
            target.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("当前运行环境不支持创建 Symbolic Link")
        result, output = self._capture(apply=True)
        self.assertEqual(result, EXIT_BLOCKED, output)
        self.assertEqual(outside.read_text(encoding="utf-8"), "outside data\\n")

    def test_initializer_is_idempotent_and_never_replaces_existing_lock(self):
        lock_path = self.instance / ".pks" / "managed-files.lock.yaml"
        original = lock_path.read_bytes()
        self.assertFalse(initialize_managed_lock(self.instance, self.product, "0.1.0"))
        self.assertEqual(lock_path.read_bytes(), original)

    def test_instance_must_be_an_independent_git_root(self):
        nested = self.temp / "workspace"
        nested.mkdir(exist_ok=True)
        (self.instance / ".git").rename(self.instance / ".git.saved")
        result, output = self._capture()
        self.assertEqual(result, EXIT_BLOCKED, output)
        self.assertIn("独立 Git Root", output)


if __name__ == "__main__":
    unittest.main()
