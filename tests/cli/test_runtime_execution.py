# -*- coding: utf-8 -*-
"""PKS Runtime 静态工具注册、只读检查与统一执行器回归测试。"""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0, str(PRODUCT_ROOT))
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
import pks  # noqa: E402
import pks_runtime  # noqa: E402


class RuntimeRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-runtime-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "tools").mkdir()
        (self.tmp / "tools" / "routing").mkdir()

    def test_managed_agent_rules_match_instance_templates_and_use_runtime(self):
        managed_pairs = (
            ("core/agent-system/CORE-RULES.md",
             "templates/instance/agent-system/CORE-RULES.md"),
            ("core/retrieval/TASK-ROUTING.md",
             "templates/instance/retrieval/TASK-ROUTING.md"),
        )
        for source_rel, template_rel in managed_pairs:
            source = (PRODUCT_ROOT / source_rel).read_text(encoding="utf-8")
            template = (PRODUCT_ROOT / template_rel).read_text(encoding="utf-8")
            self.assertEqual(source, template, f"{source_rel} differs from {template_rel}")
            self.assertIn("runtime run", source)

        core_rules = (PRODUCT_ROOT / "core/agent-system/CORE-RULES.md").read_text(encoding="utf-8")
        task_routing = (PRODUCT_ROOT / "core/retrieval/TASK-ROUTING.md").read_text(encoding="utf-8")
        self.assertIn("runtime run <Tool ID>", core_rules)
        for tool_id in ("route", "bug", "feature", "knowledge", "check"):
            self.assertIn(f"`{tool_id}`", core_rules)
        self.assertIn("runtime run route", task_routing)
        self.assertIn("runtime run bug", task_routing)
        self.assertIn("runtime bind", core_rules)
        self.assertIn("不得", core_rules)

    def test_retrieval_policy_copies_use_the_registered_knowledge_runtime_entry(self):
        source_rel = "core/retrieval/RETRIEVAL-POLICY.md"
        expected_command = (
            "python pks.py runtime run knowledge search "
            "--instance <Project PKS Instance 路径> "
            "--keyword <关键词1> --keyword <关键词2>"
        )
        source = (PRODUCT_ROOT / source_rel).read_text(encoding="utf-8")
        template = (PRODUCT_ROOT / "templates/instance/retrieval/RETRIEVAL-POLICY.md").read_text(
            encoding="utf-8"
        )
        example = (PRODUCT_ROOT / "examples/example-instance/retrieval/RETRIEVAL-POLICY.md").read_text(
            encoding="utf-8"
        )
        self.assertEqual(source, template)
        self.assertEqual(source, example)
        self.assertIn(expected_command, source)
        self.assertNotIn("scripts/knowledge_check.py", source)
        knowledge_tool = next(
            item for item in pks_runtime.list_tools() if item["tool_id"] == "knowledge"
        )
        self.assertEqual(knowledge_tool["entry_point"], "tools/knowledge/knowledge_check.py")

    def test_runtime_entries_are_covered_by_manifest_runtime_assets(self):
        manifest = json.loads(
            (PRODUCT_ROOT / "product-manifest.json").read_text(encoding="utf-8")
        )
        manifest_runtime = set(manifest.get("runtime_scripts") or [])
        for tool in pks_runtime.TOOL_REGISTRY:
            with self.subTest(tool=tool.tool_id):
                # Runtime 注册表负责允许执行哪些工具；Manifest runtime_scripts
                # 负责发行资产登记。REQUIRED_PRODUCT_FILES 是 init/doctor
                # 的最小前置清单，语义不同，不要求所有工具都列入其中。
                self.assertIn(tool.entry_point, manifest_runtime)
                self.assertTrue((PRODUCT_ROOT / tool.entry_point).is_file())

    def test_managed_core_and_role_rules_match_templates_and_example_instance(self):
        manifest = json.loads(
            (PRODUCT_ROOT / "product-manifest.json").read_text(encoding="utf-8")
        )
        managed_sources = [
            (source, source.removeprefix("core/"))
            for source in manifest.get("core_sources", [])
        ] + [
            (source, source)
            for source in manifest.get("role_profiles", [])
        ]
        self.assertTrue(managed_sources, "Manifest must declare managed core and role sources")
        for source_rel, instance_rel in managed_sources:
            with self.subTest(source=source_rel):
                source = (PRODUCT_ROOT / source_rel).read_bytes()
                template = (
                    PRODUCT_ROOT / "templates" / "instance" / instance_rel
                ).read_bytes()
                example = (
                    PRODUCT_ROOT / "examples" / "example-instance" / instance_rel
                ).read_bytes()
                self.assertEqual(source, template, f"template drift: {source_rel}")
                self.assertEqual(source, example, f"example drift: {source_rel}")

    def test_required_product_files_report_missing_paths(self):
        missing_path = "tools/quality/required-file-fixture.py"
        with mock.patch.object(pks, "REQUIRED_PRODUCT_FILES", [missing_path]):
            self.assertEqual(pks.check_product_files(PRODUCT_ROOT), [missing_path])
        with mock.patch.object(pks, "REQUIRED_PRODUCT_FILES", ["pks.py"]):
            self.assertEqual(pks.check_product_files(PRODUCT_ROOT), [])

    def test_registry_is_static_and_contains_only_approved_tools(self):
        tools = pks_runtime.list_tools()
        ids = [item["tool_id"] for item in tools]
        self.assertEqual(ids, ["route", "bug", "feature", "knowledge", "check"])
        self.assertTrue(all(item["entry_point"].startswith("tools/") for item in tools))
        self.assertNotIn("init", ids)
        self.assertNotIn("delete", ids)
        self.assertNotIn("upgrade", ids)

    def test_product_source_layout_uses_classified_directories(self):
        self.assertFalse((PRODUCT_ROOT / "scripts").exists())
        for path in (
            "pks_core/pks_runtime.py",
            "pks_core/pks_paths.py",
            "tools/bootstrap/b0_install.py",
            "tools/routing/route_task.py",
            "tools/workflows/bug_workflow.py",
            "tools/knowledge/knowledge_check.py",
            "tools/quality/pks_check.py",
            "devtools/eval_routing.py",
        ):
            with self.subTest(path=path):
                self.assertTrue((PRODUCT_ROOT / path).is_file(), path)

    def test_runtime_check_passes_all_real_product_entries(self):
        report = pks_runtime.check_runtime(PRODUCT_ROOT)
        self.assertEqual(report["status"], "passed", report)
        self.assertEqual(report["tool_count"], 5)
        self.assertTrue(all(item["status"] == "passed" for item in report["checks"]))

    def test_runtime_check_blocks_missing_entry(self):
        report = pks_runtime.check_runtime(self.tmp)
        self.assertEqual(report["status"], "blocked")
        self.assertTrue(all(item["status"] == "blocked" for item in report["checks"]))

    def test_empty_registry_is_blocked(self):
        report = pks_runtime.check_runtime(self.tmp, [])
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["checks"][0]["name"], "Tool Registry")

    def test_registry_rejects_non_python_entry(self):
        tool = pks_runtime.RuntimeTool(
            "bad", "非法工具", "不应执行", "tools/quality/command.sh",
            "Product", "unknown", "none", "none",
        )
        report = pks_runtime.check_runtime(self.tmp, [tool])
        self.assertEqual(report["status"], "blocked")
        self.assertIn("只允许 Python", report["checks"][0]["detail"])

    def test_registry_duplicate_ids_are_blocked(self):
        tool = pks_runtime.TOOL_REGISTRY[0]
        report = pks_runtime.check_runtime(self.tmp, [tool, tool])
        self.assertEqual(report["status"], "blocked")
        self.assertIn("重复 Tool ID", report["checks"][0]["detail"])

    def test_registry_path_traversal_is_blocked(self):
        tool = pks_runtime.RuntimeTool(
            "bad", "非法工具", "不应执行", "tools/../outside.py",
            "Product", "unknown", "none", "none",
        )
        report = pks_runtime.check_runtime(self.tmp, [tool])
        self.assertEqual(report["status"], "blocked")
        self.assertIn("路径穿越", report["checks"][0]["detail"])

    def test_registry_rejects_absolute_and_backslash_paths(self):
        for entry in ("/tmp/tool.py", r"tools\\tool.py"):
            tool = pks_runtime.RuntimeTool(
                "bad", "非法工具", "不应执行", entry,
                "Product", "unknown", "none", "none",
            )
            report = pks_runtime.check_runtime(self.tmp, [tool])
            self.assertEqual(report["status"], "blocked", entry)

    def test_runtime_reparse_point_detection(self):
        info = mock.Mock()
        info.st_mode = stat.S_IFDIR
        info.st_file_attributes = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        with mock.patch.object(Path, "lstat", return_value=info):
            self.assertTrue(pks_runtime._is_reparse_point(self.tmp / "tools"))

    def test_runtime_check_fails_closed_when_tools_directory_cannot_be_inspected(self):
        with mock.patch.object(Path, "lstat", side_effect=PermissionError("access denied")):
            report = pks_runtime.check_runtime(self.tmp)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("无法安全检查产品 tools 目录", report["checks"][0]["detail"])

    def test_runtime_check_fails_closed_when_entry_cannot_be_inspected(self):
        original_lstat = Path.lstat

        def deny_entry(path):
            if path.name == "route_task.py":
                raise PermissionError("access denied")
            return original_lstat(path)

        with mock.patch.object(Path, "lstat", new=deny_entry):
            report = pks_runtime.check_runtime(PRODUCT_ROOT)
        self.assertEqual(report["status"], "blocked")
        route_check = next(item for item in report["checks"] if item["name"].startswith("route "))
        self.assertIn("无法安全检查注册脚本", route_check["detail"])

    def test_runtime_check_fails_closed_when_tools_directory_type_cannot_be_checked(self):
        original_is_dir = Path.is_dir

        def deny_tools(path):
            if path.name == "tools" and path.parent == PRODUCT_ROOT:
                raise PermissionError("access denied")
            return original_is_dir(path)

        with mock.patch.object(Path, "is_dir", new=deny_tools):
            report = pks_runtime.check_runtime(PRODUCT_ROOT)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("无法安全验证产品 tools 目录", report["checks"][0]["detail"])

    def test_runtime_check_fails_closed_when_entry_type_cannot_be_checked(self):
        original_is_file = Path.is_file

        def deny_entry(path):
            if path.name == "route_task.py":
                raise PermissionError("access denied")
            return original_is_file(path)

        with mock.patch.object(Path, "is_file", new=deny_entry):
            report = pks_runtime.check_runtime(PRODUCT_ROOT)
        self.assertEqual(report["status"], "blocked")
        route_check = next(item for item in report["checks"] if item["name"].startswith("route "))
        self.assertIn("无法安全验证注册脚本", route_check["detail"])

    def test_runtime_check_blocks_tools_directory_reparse_point(self):
        tools = self.tmp / "tools"
        original_lstat = Path.lstat

        def lstat_with_junction(path):
            if path.resolve() == tools.resolve():
                info = mock.Mock()
                info.st_mode = stat.S_IFDIR
                info.st_file_attributes = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
                return info
            return original_lstat(path)

        with mock.patch.object(Path, "lstat", new=lstat_with_junction):
            report = pks_runtime.check_runtime(self.tmp, [pks_runtime.TOOL_REGISTRY[0]])
        self.assertEqual(report["status"], "blocked")
        self.assertIn("Junction", report["checks"][0]["detail"])

    def test_registry_rejects_script_symlink(self):
        target = self.tmp / "outside.py"
        target.write_text("print('unsafe')\n", encoding="utf-8")
        link = self.tmp / "tools" / "routing" / "route_task.py"
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("当前平台不允许创建符号链接")
        report = pks_runtime.check_runtime(self.tmp, [pks_runtime.TOOL_REGISTRY[0]])
        self.assertEqual(report["status"], "blocked")
        self.assertIn("符号链接", report["checks"][0]["detail"])


class RuntimeExecutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-runtime-run-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "tools").mkdir()
        (self.tmp / "tools" / "routing").mkdir()
        for tool in pks_runtime.TOOL_REGISTRY:
            entry = self.tmp / tool.entry_point
            entry.parent.mkdir(parents=True, exist_ok=True)
            entry.write_text("# test placeholder\\n", encoding="utf-8")

    def test_execution_uses_fixed_entry_parameter_array_and_no_shell(self):
        completed = mock.Mock(returncode=3)
        with mock.patch.object(pks_runtime.subprocess, "run", return_value=completed) as run:
            code = pks_runtime.execute_tool(
                "bug", ["intake", "--instance", "D:/work/project-pks"], self.tmp
            )
        self.assertEqual(code, 3)
        command = run.call_args.args[0]
        self.assertEqual(command[0], sys.executable)
        self.assertEqual(
            Path(command[1]).resolve(),
            (self.tmp / "tools" / "workflows" / "bug_workflow.py").resolve(),
        )
        self.assertEqual(command[2:], ["intake", "--instance", "D:/work/project-pks"])
        self.assertIs(run.call_args.kwargs["shell"], False)
        self.assertEqual(
            Path(run.call_args.kwargs["cwd"]).resolve(), self.tmp.resolve()
        )
        self.assertNotIn("capture_output", run.call_args.kwargs)

    def test_execution_removes_only_cli_separator(self):
        completed = mock.Mock(returncode=0)
        with mock.patch.object(pks_runtime.subprocess, "run", return_value=completed) as run:
            code = pks_runtime.execute_tool("route", ["--", "--request", "hello"], self.tmp)
        self.assertEqual(code, 0)
        self.assertEqual(run.call_args.args[0][2:], ["--request", "hello"])

    def test_json_execution_preserves_exit_code_and_captures_output(self):
        completed = mock.Mock(returncode=4, stdout="blocked\n", stderr="unsafe\n")
        output = io.StringIO()
        with contextlib.redirect_stdout(output), mock.patch.object(
            pks_runtime.subprocess, "run", return_value=completed
        ) as run:
            code = pks_runtime.execute_tool(
                "feature", ["create", "--name", "example"], self.tmp, json_output=True
            )
        payload = json.loads(output.getvalue())
        self.assertEqual(code, 4)
        self.assertEqual(payload["tool_id"], "feature")
        self.assertEqual(payload["status"], "failed")
        self.assertEqual(payload["exit_code"], 4)
        self.assertEqual(payload["stdout"], "blocked\n")
        self.assertEqual(payload["stderr"], "unsafe\n")
        self.assertNotIn("argv", payload)
        self.assertIs(run.call_args.kwargs["shell"], False)
        self.assertTrue(run.call_args.kwargs["capture_output"])

    def test_unknown_tool_never_executes(self):
        with mock.patch.object(pks_runtime.subprocess, "run") as run:
            with self.assertRaises(KeyError):
                pks_runtime.execute_tool("arbitrary", ["anything.py"], self.tmp)
        run.assert_not_called()

    def test_entry_symlink_is_blocked_before_execution(self):
        outside = self.tmp / "outside.py"
        outside.write_text("# outside\n", encoding="utf-8")
        entry = self.tmp / "tools" / "routing" / "route_task.py"
        entry.unlink()
        try:
            entry.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("当前平台不允许创建符号链接")
        with contextlib.redirect_stderr(io.StringIO()), mock.patch.object(
            pks_runtime.subprocess, "run"
        ) as run:
            code = pks_runtime.execute_tool("route", [], self.tmp)
        self.assertEqual(code, pks_runtime.EXIT_BLOCKED)
        run.assert_not_called()

    def test_missing_runtime_entry_reports_recovery_steps_without_execution(self):
        entry = self.tmp / "tools" / "routing" / "route_task.py"
        entry.unlink()
        output = io.StringIO()
        with contextlib.redirect_stderr(output), mock.patch.object(
            pks_runtime.subprocess, "run"
        ) as run:
            code = pks_runtime.execute_tool("route", [], self.tmp)
        self.assertEqual(code, pks_runtime.EXIT_BLOCKED)
        self.assertIn("下一步操作", output.getvalue())
        self.assertIn("python pks.py runtime check", output.getvalue())
        self.assertIn("未执行底层工具", output.getvalue())
        run.assert_not_called()

    def test_startup_os_error_is_reported_as_runtime_error(self):
        with mock.patch.object(
            pks_runtime.subprocess, "run", side_effect=OSError("cannot start")
        ):
            with self.assertRaises(pks_runtime.RuntimeExecutionError) as raised:
                pks_runtime.execute_tool("route", [], self.tmp)
        self.assertIn("下一步操作", str(raised.exception))
        self.assertIn("python pks.py runtime check", str(raised.exception))


class RuntimeBindModuleBoundaryTests(unittest.TestCase):
    def test_command_implementation_is_in_runtime_module(self):
        self.assertTrue(callable(pks_runtime.run_bind_command))
        self.assertTrue({"run_bind_command", "globals"}.issubset(
            set(pks.cmd_runtime_bind.__code__.co_names)
        ))

    def test_entrypoint_delegates_with_live_runtime_context(self):
        args = object()
        with mock.patch.object(pks, "run_bind_command", return_value=37) as run:
            self.assertEqual(pks.cmd_runtime_bind(args), 37)
        run.assert_called_once_with(args, pks.__dict__)

    def test_runtime_context_is_refreshed_for_each_dispatch(self):
        original = pks.validate_against
        sentinel = object()
        context = dict(pks.__dict__)
        context["validate_against"] = sentinel
        try:
            pks_runtime._bind_cli_context(context)
            self.assertIs(pks_runtime.validate_against, sentinel)
        finally:
            pks_runtime._bind_cli_context(pks.__dict__)
        self.assertIs(pks_runtime.validate_against, original)

    def test_incomplete_runtime_context_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "context is incomplete"):
            pks_runtime._bind_cli_context({})

    def test_direct_cli_entrypoint_dispatches_runtime_bind(self):
        with tempfile.TemporaryDirectory(prefix="pks-runtime-bind-entry-") as instance:
            completed = subprocess.run(
                [
                    sys.executable,
                    str(PRODUCT_ROOT / "pks.py"),
                    "runtime",
                    "bind",
                    "--instance",
                    instance,
                ],
                cwd=PRODUCT_ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                timeout=30,
            )
        self.assertEqual(
            completed.returncode,
            pks.EXIT_BLOCKED,
            completed.stdout + completed.stderr,
        )
        self.assertIn("目标不是有效的 Project PKS Instance", completed.stdout)


class RuntimeCliTests(unittest.TestCase):
    def call_cli(self, argv):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = pks.main(argv)
        return code, output.getvalue()

    def test_runtime_knowledge_search_executes_with_repeatable_keywords(self):
        with tempfile.TemporaryDirectory(prefix="pks-runtime-knowledge-") as instance:
            completed = subprocess.run(
                [
                    sys.executable,
                    str(PRODUCT_ROOT / "pks.py"),
                    "runtime",
                    "run",
                    "knowledge",
                    "search",
                    "--instance",
                    instance,
                    "--keyword",
                    "数据库",
                    "--keyword",
                    "MyBatis",
                ],
                cwd=PRODUCT_ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                timeout=30,
            )
        self.assertEqual(completed.returncode, pks.EXIT_OK, completed.stdout + completed.stderr)
        self.assertIn("SEARCH '数据库 | mybatis': 0 hits", completed.stdout)
        self.assertNotIn("Traceback", completed.stderr)

    def test_runtime_list_human_and_json(self):
        code, output = self.call_cli(["runtime", "list"])
        self.assertEqual(code, pks.EXIT_OK)
        self.assertIn("route", output)
        self.assertIn("feature", output)

        code, output = self.call_cli(["runtime", "list", "--json"])
        self.assertEqual(code, pks.EXIT_OK)
        self.assertEqual(
            [item["tool_id"] for item in json.loads(output)["tools"]],
            ["route", "bug", "feature", "knowledge", "check"],
        )

    def test_runtime_check_human_and_json(self):
        code, output = self.call_cli(["runtime", "check"])
        self.assertEqual(code, pks.EXIT_OK, output)
        self.assertIn("passed", output)

        code, output = self.call_cli(["runtime", "check", "--json"])
        self.assertEqual(code, pks.EXIT_OK)
        self.assertEqual(json.loads(output)["status"], "passed")

    def test_runtime_describe_uses_fixed_script_and_help_only(self):
        completed = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="usage: bug_workflow.py create --instance PATH", stderr=""
        )
        with mock.patch.object(pks_runtime.subprocess, "run", return_value=completed) as run:
            report = pks_runtime.describe_tool(PRODUCT_ROOT, "bug", "create")
        command = run.call_args.args[0]
        self.assertEqual(command, [
            sys.executable, str(PRODUCT_ROOT / "tools" / "workflows" / "bug_workflow.py"),
            "create", "--help",
        ])
        self.assertFalse(run.call_args.kwargs["shell"])
        self.assertEqual(run.call_args.kwargs["timeout"], 15)
        self.assertEqual(run.call_args.kwargs["env"]["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertEqual(report["status"], "available")

    def test_runtime_describe_returns_argparse_contract_as_json(self):
        code, output = self.call_cli(["runtime", "describe", "route", "--json"])
        self.assertEqual(code, pks.EXIT_OK, output)
        report = json.loads(output)
        self.assertEqual(report["status"], "available")
        self.assertEqual(report["tool"]["tool_id"], "route")
        contract = report["parameter_contract"]
        self.assertEqual(contract["source"], "argparse --help")
        self.assertTrue(contract["source_of_truth"])
        self.assertIn("--request", contract["help_text"])

    def test_runtime_describe_supports_bug_subcommand_contract(self):
        code, output = self.call_cli(["runtime", "describe", "bug", "create", "--json"])
        self.assertEqual(code, pks.EXIT_OK, output)
        report = json.loads(output)
        self.assertEqual(report["parameter_contract"]["scope"], "subcommand")
        self.assertEqual(report["parameter_contract"]["subcommand"], "create")
        self.assertIn("--instance", report["parameter_contract"]["help_text"])
        self.assertIn("--title", report["parameter_contract"]["help_text"])

    def test_runtime_describe_rejects_subcommand_for_simple_tool(self):
        args = pks.build_parser().parse_args(["runtime", "describe", "route", "create"])
        with self.assertRaises(pks.SystemExitWithCode):
            pks.cmd_runtime_describe(args)

    def test_runtime_run_parser_forwards_bottom_layer_arguments(self):
        args = pks.build_parser().parse_args([
            "runtime", "run", "route", "--instance", "D:/demo/project-pks",
            "--request", "任务描述",
        ])
        self.assertEqual(args.runtime_tool, "route")
        self.assertEqual(
            args.runtime_args,
            ["--instance", "D:/demo/project-pks", "--request", "任务描述"],
        )
        json_args = pks.build_parser().parse_args([
            "runtime", "run", "--json", "route", "--request", "hello"
        ])
        self.assertTrue(json_args.json)
        self.assertEqual(json_args.runtime_tool, "route")
        self.assertEqual(json_args.runtime_args, ["--request", "hello"])

    def test_runtime_and_legacy_workflow_share_executor(self):
        with mock.patch.object(pks, "execute_tool", return_value=3) as execute:
            args = pks.build_parser().parse_args([
                "workflow", "bug", "intake", "--instance", "D:/demo/project-pks"
            ])
            self.assertEqual(pks.cmd_workflow(args), 3)
            self.assertEqual(execute.call_args.args[:3], (
                "bug", ["intake", "--instance", "D:/demo/project-pks"], PRODUCT_ROOT
            ))

            args = pks.build_parser().parse_args([
                "runtime", "run", "bug", "intake", "--instance", "D:/demo/project-pks"
            ])
            self.assertEqual(pks.cmd_runtime_run(args), 3)
            self.assertEqual(execute.call_args.args[:3], (
                "bug", ["intake", "--instance", "D:/demo/project-pks"], PRODUCT_ROOT
            ))

    def test_runtime_and_legacy_cli_execute_real_subprocesses(self):
        def run_cli(*args):
            return subprocess.run(
                [sys.executable, str(PRODUCT_ROOT / "pks.py"), *args],
                cwd=str(PRODUCT_ROOT),
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )

        listed = run_cli("runtime", "list", "--json")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(
            [item["tool_id"] for item in json.loads(listed.stdout)["tools"]],
            ["route", "bug", "feature", "knowledge", "check"],
        )

        checked = run_cli("runtime", "check", "--json")
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        self.assertEqual(json.loads(checked.stdout)["status"], "passed")

        runtime_help = run_cli("runtime", "run", "route", "--help")
        self.assertEqual(runtime_help.returncode, 0, runtime_help.stderr)
        self.assertIn("usage:", runtime_help.stdout.lower())

        legacy_help = run_cli("workflow", "route", "--help")
        self.assertEqual(legacy_help.returncode, 0, legacy_help.stderr)
        self.assertEqual(runtime_help.stdout, legacy_help.stdout)

        wrapped_help = run_cli("runtime", "run", "--json", "route", "--help")
        self.assertEqual(wrapped_help.returncode, 0, wrapped_help.stderr)
        wrapped = json.loads(wrapped_help.stdout)
        self.assertEqual(wrapped["tool_id"], "route")
        self.assertEqual(wrapped["exit_code"], 0)
        self.assertIn("usage:", wrapped["stdout"].lower())
        self.assertNotIn("argv", wrapped)

    def test_runtime_run_json_option_is_not_forwarded(self):
        with mock.patch.object(pks, "execute_tool", return_value=0) as execute:
            args = pks.build_parser().parse_args([
                "runtime", "run", "--json", "route", "--request", "hello"
            ])
            self.assertEqual(pks.cmd_runtime_run(args), 0)
        self.assertTrue(execute.call_args.kwargs["json_output"])
        self.assertEqual(execute.call_args.args[1], ["--request", "hello"])


if __name__ == "__main__":
    unittest.main()
