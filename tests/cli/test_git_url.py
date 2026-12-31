# -*- coding: utf-8 -*-
"""B09 增量修正测试：Git URL 多格式兼容性增强（git_url.py + 向导 HTTP 确认）。

覆盖任务矩阵（1-28）中的语法层 / 分类层 / 脱敏 / 空仓库 / HTTP 确认 / 向导顺序项；
Clone 目标已存在、中断恢复、多仓库单仓库失败（25/26/27）由
tests/cli/test_b09_cli.py 的既有用例覆盖（引用关系见各用例 docstring）。

URL 格式单元测试不依赖任何真实 GitLab / 公网服务；
Git 访问层用本地临时 bare 仓库与 mock 子进程验证。
运行方式：python -m unittest discover -s tests/cli -v
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

PRODUCT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT_ROOT / "pks_core"))
sys.path.insert(0, str(PRODUCT_ROOT))
import git_url  # noqa: E402
import pks  # noqa: E402


def validate(raw: str):
    ok, msg, info = git_url.validate_git_url_syntax(raw)
    return ok, msg, info


class TestSyntaxHTTP(unittest.TestCase):
    """矩阵 1-3 / 7：HTTP 内网 IPv4、自定义端口、内网域名、反向代理子路径。"""

    def test_http_intranet_ipv4(self):
        ok, msg, info = validate("http://192.168.1.100/group/repo.git")
        self.assertTrue(ok, msg)
        self.assertEqual(info["kind"], "http")
        self.assertEqual(info["host"], "192.168.1.100")

    def test_http_custom_port(self):
        ok, msg, info = validate("http://10.10.10.20:8080/group/repo.git")
        self.assertTrue(ok, msg)
        got, _ = git_url.parse_git_url("http://10.10.10.20:8080/group/repo.git")
        self.assertEqual(got.port, 8080)

    def test_http_intranet_domain(self):
        ok, msg, info = validate("http://gitlab.intranet/group/repo.git")
        self.assertTrue(ok, msg)
        self.assertEqual(info["host"], "gitlab.intranet")

    def test_http_reverse_proxy_subpath_multilevel(self):
        ok, msg, info = validate("http://192.168.1.100/gitlab/group/subgroup/repo.git")
        self.assertTrue(ok, msg)
        # 不改写路径：原样保留多级子路径
        got, _ = git_url.parse_git_url("http://192.168.1.100/gitlab/group/subgroup/repo.git")
        self.assertEqual(got.path, "/gitlab/group/subgroup/repo.git")

    def test_http_suffix_optional(self):
        ok, msg, _ = validate("http://host/group/repo")
        self.assertTrue(ok, msg)

    def test_http_any_git_service(self):
        # 不限制 GitLab / GitHub：任意主机路径深度均可解析
        ok, msg, _ = validate("http://gitea.local:3000/a/b/c/d/repo")
        self.assertTrue(ok, msg)


class TestSyntaxHTTPS(unittest.TestCase):
    """矩阵 4-6：HTTPS 公网域名、自定义端口、多级 Group。"""

    def test_https_public_domain(self):
        ok, msg, info = validate("https://gitlab.company.com/group/repo.git")
        self.assertTrue(ok, msg)
        self.assertEqual(info["kind"], "https")

    def test_https_custom_port(self):
        ok, msg, _ = validate("https://gitlab.company.com:8443/group/repo.git")
        self.assertTrue(ok, msg)
        got, _ = git_url.parse_git_url("https://gitlab.company.com:8443/group/repo.git")
        self.assertEqual(got.port, 8443)

    def test_https_multilevel_group(self):
        ok, msg, _ = validate("https://gitlab.company.com/group/subgroup/team/repo.git")
        self.assertTrue(ok, msg)


class TestSyntaxSSH(unittest.TestCase):
    """矩阵 8-11：SSH URI 默认/自定义端口、SCP 格式、Host Alias。"""

    def test_ssh_uri_default_port(self):
        ok, msg, info = validate("ssh://git@gitlab.company.com/group/repo.git")
        self.assertTrue(ok, msg)
        self.assertEqual(info["kind"], "ssh_uri")

    def test_ssh_uri_custom_port(self):
        got, err = git_url.parse_git_url("ssh://git@gitlab.company.com:2222/group/repo.git")
        self.assertIsNotNone(got, err)
        self.assertEqual(got.port, 2222)

    def test_ssh_uri_intranet_ip_custom_port(self):
        ok, msg, _ = validate("ssh://git@192.168.1.100:2222/group/repo.git")
        self.assertTrue(ok, msg)

    def test_scp_format(self):
        for url in ("git@gitlab.company.com:group/repo.git",
                    "git@gitlab.company.com:group/subgroup/repo.git",
                    "git@192.168.1.100:group/repo.git"):
            ok, msg, info = validate(url)
            self.assertTrue(ok, url)
            self.assertEqual(info["kind"], "scp")

    def test_scp_host_alias_without_user(self):
        # SSH config Host Alias（无 user@）合法
        ok, msg, info = validate("gitlab-company:group/repo.git")
        self.assertTrue(ok, msg)
        self.assertEqual(info["kind"], "scp")
        self.assertEqual(info["host"], "gitlab-company")

    def test_ssh_uri_alias_without_user(self):
        ok, msg, _ = validate("ssh://gitlab-company/group/repo.git")
        self.assertTrue(ok, msg)

    def test_scp_user_is_not_password(self):
        ok, msg, _ = validate("git@git.example.com:team/app.git")
        self.assertTrue(ok, msg)


class TestSyntaxCompat(unittest.TestCase):
    """矩阵 12-13：.git 后缀可选、IPv6 标准形式、URL 编码路径。"""

    def test_git_suffix_optional_everywhere(self):
        for url in ("git@host:group/repo", "https://host/g/r",
                    "ssh://git@host:22/g/r", "http://host/g/r"):
            ok, msg, _ = validate(url)
            self.assertTrue(ok, url)

    def test_ipv6_standard_forms(self):
        for url in ("ssh://git@[2001:db8::1]:2222/group/repo.git",
                    "http://[::1]:8080/group/repo.git",
                    "https://[2001:db8::1]/group/repo.git"):
            ok, msg, info = validate(url)
            self.assertTrue(ok, url)
            got, _ = git_url.parse_git_url(url)
            self.assertIn(":", got.host)  # 括号已被解析去除

    def test_ipv6_in_scp_form_rejected_with_reason(self):
        ok, msg, _ = validate("git@[2001:db8::1]:group/repo.git")
        self.assertFalse(ok)
        self.assertIn("ssh://", msg)

    def test_url_encoded_path_preserved(self):
        ok, msg, _ = validate("https://host/group/my%20repo.git")
        self.assertTrue(ok, msg)
        got, _ = git_url.parse_git_url("https://host/group/my%20repo.git")
        self.assertEqual(got.path, "/group/my%20repo.git")  # 不解码、不重写

    def test_no_case_rewrite(self):
        raw = "HTTPS://Host.COM/Group/Repo.GIT"
        ok, msg, info = validate(raw)
        self.assertTrue(ok, msg)
        self.assertEqual(info["clone_url"], raw)  # 原样保留


class TestSyntaxRejection(unittest.TestCase):
    """矩阵 14-17：非法协议（明确原因）、缺少 Host、非法端口、嵌入凭据。"""

    def test_git_protocol_explicit_reason(self):
        ok, msg, _ = validate("git://host/repo.git")
        self.assertFalse(ok)
        self.assertIn("git://", msg)
        self.assertIn("不支持", msg)

    def test_file_protocol_explicit_reason(self):
        ok, msg, _ = validate("file:///tmp/repo.git")
        self.assertFalse(ok)
        self.assertIn("file://", msg)

    def test_other_schemes_rejected(self):
        for url in ("ftp://host/repo.git", "rsync://host/repo.git", "xyz://host/repo"):
            ok, msg, _ = validate(url)
            self.assertFalse(ok, url)

    def test_missing_host_rejected(self):
        for url in ("https:///repo.git", "http://", "ssh:///group/repo.git"):
            ok, msg, _ = validate(url)
            self.assertFalse(ok, url)
            self.assertTrue(("主机名" in msg) or ("Host" in msg) or ("仓库路径" in msg), msg)

    def test_illegal_port_rejected(self):
        for url in ("https://host:abc/repo.git", "https://host:99999/repo.git",
                    "http://host:0x1f/repo.git"):
            ok, msg, _ = validate(url)
            self.assertFalse(ok, url)
            self.assertIn("端口", msg)

    def test_missing_path_rejected(self):
        for url in ("https://host", "http://host:8080", "ssh://git@host"):
            ok, msg, _ = validate(url)
            self.assertFalse(ok, url)

    def test_credentials_in_url_rejected(self):
        cases = [
            "https://user:pass@host/repo.git",
            "https://token@host/repo.git",
            "http://user:pass@host/repo.git",
            "http://token@host/repo.git",
            "ssh://user:secret@host/repo.git",
            "https://host/repo.git?token=abc123",
            "http://host/repo.git?access_token=x",
        ]
        for url in cases:
            ok, msg, _ = validate(url)
            self.assertFalse(ok, url)
            self.assertTrue(("凭据" in msg) or ("密码" in msg) or ("userinfo" in msg), msg)

    def test_local_paths_rejected_as_not_git_url(self):
        for url in ("C:\\Users\\me\\repo", "D:\\repo", "./repo", "/tmp/repo.git"):
            ok, msg, _ = validate(url)
            self.assertFalse(ok, url)

    def test_whitespace_rejected(self):
        ok, msg, _ = validate("git@host:or g/repo.git")
        self.assertFalse(ok)


class TestRedact(unittest.TestCase):
    """矩阵 28：URL 脱敏——日志不泄露凭据。"""

    def test_userinfo_removed(self):
        out = git_url.redact_git_url("https://user:secretpw@host/org/repo.git")
        self.assertNotIn("secretpw", out)
        self.assertNotIn("user@", out)
        self.assertIn("host/org/repo.git", out)

    def test_credential_query_dropped(self):
        out = git_url.redact_git_url("http://host/org/repo.git?token=abc&x=1")
        self.assertNotIn("abc", out)
        self.assertNotIn("token", out)
        self.assertIn("http://host/org/repo.git", out)

    def test_non_credential_query_kept(self):
        out = git_url.redact_git_url("https://host/org/repo.git?x=1")
        self.assertIn("x=1", out)

    def test_scp_unchanged(self):
        self.assertEqual(git_url.redact_git_url("git@host:org/repo.git"),
                         "git@host:org/repo.git")

    def test_ssh_uri_password_removed(self):
        out = git_url.redact_git_url("ssh://git:secret@host:2222/org/repo.git")
        self.assertNotIn("secret", out)
        self.assertIn("host:2222/org/repo.git", out)

    def test_pks_sanitize_delegates(self):
        self.assertEqual(pks.sanitize_url("https://u:p@host/org/repo.git?token=x#frag"),
                         "https://host/org/repo.git")


class TestNormalize(unittest.TestCase):
    def test_normalize_trims_only(self):
        self.assertEqual(git_url.normalize_git_url("  https://Host.COM/Repo.GIT  "),
                         "https://Host.COM/Repo.GIT")
        self.assertEqual(git_url.normalize_git_url("git@host:org/repo.git"),
                         "git@host:org/repo.git")


class TestClassify(unittest.TestCase):
    """矩阵 18-21/23：DNS / 连接拒绝 / 认证 / 仓库不存在 / TLS——基于真实 git 报错样本。"""

    def test_dns_failure(self):
        code, zh = git_url.classify_git_failure(
            "fatal: unable to access 'http://gitlab.invalid/company/repo.git/': "
            "Could not resolve host: gitlab.invalid", 128)
        self.assertEqual(code, "dns_failure")
        self.assertIn("DNS", zh)

    def test_connection_refused(self):
        code, zh = git_url.classify_git_failure(
            "ssh: connect to host 10.0.0.9 port 22: Connection refused\r\n"
            "fatal: Could not read from remote repository.", 128)
        self.assertEqual(code, "connection_refused")

    def test_auth_failure_http_basic(self):
        code, zh = git_url.classify_git_failure(
            "remote: HTTP Basic: Access denied. The provided password or token "
            "is incorrect.", 128)
        self.assertEqual(code, "auth_failure")

    def test_auth_failure_git(self):
        code, zh = git_url.classify_git_failure(
            "fatal: Authentication failed for 'https://gitlab.example.com/x.git'", 128)
        self.assertEqual(code, "auth_failure")

    def test_auth_failure_publickey(self):
        code, zh = git_url.classify_git_failure(
            "git@host: Permission denied (publickey).\r\n"
            "fatal: Could not read from remote repository.", 128)
        self.assertEqual(code, "auth_failure")

    def test_repo_not_found(self):
        for sample in ("remote: Repository not found.",
                       "The project you were looking for could not be found.",
                       "fatal: 'origin' does not appear to be a git repository"):
            code, zh = git_url.classify_git_failure(sample, 128)
            self.assertEqual(code, "repo_not_found", sample)

    def test_tls_error(self):
        code, zh = git_url.classify_git_failure(
            "fatal: unable to access 'https://host/x.git/': "
            "SSL certificate problem: self signed certificate", 128)
        self.assertEqual(code, "tls_error")
        self.assertIn("sslVerify", zh)  # 引导用户导入 CA，而非关闭校验

    def test_ssh_host_key(self):
        code, zh = git_url.classify_git_failure(
            "Host key verification failed.\r\nfatal: Could not read from remote "
            "repository.", 128)
        self.assertEqual(code, "ssh_host_key")

    def test_unknown_keeps_redacted_hint(self):
        code, zh = git_url.classify_git_failure("fatal: something else happened", 1)
        self.assertEqual(code, "unknown_access_failure")
        self.assertNotIn("URL 无效", zh)  # 不得与格式错误混为一谈

    def test_timeout_via_mock(self):
        """矩阵 18/19 补充：git 进程超时 → timeout 分类（mock subprocess）。"""
        with mock.patch.object(subprocess, "run",
                               side_effect=subprocess.TimeoutExpired(cmd="git", timeout=180)):
            rc, so, se, to = pks.git_ls_remote("http://192.168.1.100/x.git")
        self.assertTrue(to)
        self.assertEqual(rc, 124)


class TestGitAccessLocal(unittest.TestCase):
    """矩阵 22：空仓库识别——本地 bare 仓库，无公网。"""

    def setUp(self):
        import shutil
        import tempfile
        self.tmp = Path(tempfile.mkdtemp(prefix="pks-url-"))
        self.addCleanup(__import__("shutil").rmtree, self.tmp, ignore_errors=True)

    def _bare(self, name: str, with_commit: bool) -> Path:
        path = self.tmp / name
        subprocess.run(["git", "init", "--bare", "-b", "main", str(path)],
                       capture_output=True, shell=False, check=True)
        if with_commit:
            seed = self.tmp / (name + "-seed")
            seed.mkdir()
            (seed / "README.md").write_text("seed\n", encoding="utf-8")
            for args in (
                ["git", "-C", str(seed), "init", "-b", "main"],
                ["git", "-C", str(seed), "config", "user.name", "PKS Tests"],
                ["git", "-C", str(seed), "config", "user.email", "pks-tests@example.invalid"],
                ["git", "-C", str(seed), "add", "-A"],
                ["git", "-C", str(seed), "commit", "-m", "s"],
            ):
                subprocess.run(args, capture_output=True, shell=False, check=True)
            subprocess.run(["git", "-C", str(seed), "push", str(path), "main"],
                           capture_output=True, shell=False, check=True)
        return path

    def test_empty_repo_recognized_not_invalid(self):
        empty = self._bare("empty-origin.git", with_commit=False)
        rc, so, se, to = pks.git_ls_remote(str(empty))
        self.assertEqual(rc, 0, se)
        self.assertEqual(so.strip(), "")      # 无分支输出 → 空仓库
        self.assertFalse(to)

    def test_nonempty_repo_has_refs(self):
        full = self._bare("full-origin.git", with_commit=True)
        rc, so, se, to = pks.git_ls_remote(str(full))
        self.assertEqual(rc, 0, se)
        self.assertIn("refs/heads/main", so)

    def test_empty_repo_e2e_ready(self):
        """空仓库完整接入：Clone → B0 → B1 → ready_for_first_task。"""
        import shutil
        import tempfile
        tmp = Path(tempfile.mkdtemp(prefix="pks-url-e2e-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        empty = self._bare("empty-origin.git", with_commit=False)
        plan = pks.InitPlan(project_name="ws-empty", project_id="ws-empty",
                            workspace=str(tmp / "ws-empty"),
                            instance_name=pks.INSTANCE_NAME,
                            repositories=[pks.RepositorySpec(
                                id="backend", clone_url=str(empty),
                                target_name="backend")])
        entry, status = pks.decide_agent_entry(Path(plan.workspace))
        state = pks.new_state(plan, status)
        rc = pks.execute_plan(plan, entry, state, plan.project_name)
        self.assertEqual(rc, pks.EXIT_OK)
        boot = (tmp / "ws-empty" / pks.INSTANCE_NAME / ".pks" /
                "bootstrap-state.yaml").read_text(encoding="utf-8")
        self.assertIn("overall_status: ready_for_first_task", boot)
        self.assertFalse((tmp / "ws-empty" / pks.STATE_DIRNAME).exists())


class TestWizardHTTPAndName(unittest.TestCase):
    """矩阵 24 + 向导顺序修正：HTTP 警告确认；先问名称再问 Workspace。"""

    def _args(self):
        return argparse.Namespace(workspace=None, backend=None, frontend=None,
                                  app=None, repo=[], project_name=None,
                                  project_id=None)

    def test_http_prompt_then_accept(self):
        inputs = iter([
            "",                                        # 项目名称
            "",                                        # Workspace（默认）
            "",                                        # PKS 实例目录（默认）
            "http://192.168.1.100/group/repo.git",     # 后端（HTTP）
            "",                                        # 后端代码分支（默认）
            "",                                        # 前端
            "",                                        # 附加仓库结束
            "",                                        # Project ID
        ])
        with mock.patch.object(pks, "ask_input",
                               side_effect=lambda *a, **k: next(inputs)), \
             mock.patch.object(pks, "ask_confirm", side_effect=[True]), \
             mock.patch.object(pks, "workspace_quick_check", return_value=[]), \
             mock.patch.object(pks, "instance_quick_check", return_value=[]):
            plan, entry = pks.build_init_plan(self._args(), interactive=True)
        self.assertEqual(plan.repositories[0].clone_url,
                         "http://192.168.1.100/group/repo.git")
        self.assertTrue(plan.repositories[0].insecure_http)

    def test_http_declined_re_asks(self):
        inputs = iter([
            "",                                        # 项目名称
            "",                                        # Workspace
            "",                                        # PKS 实例目录（默认）
            "http://192.168.1.100/group/repo.git",     # 后端（HTTP，拒绝）
            "https://github.com/company/api.git",      # 重问后改用 HTTPS
            "",                                        # 后端代码分支（默认）
            "", "", "",
        ])
        with mock.patch.object(pks, "ask_input",
                               side_effect=lambda *a, **k: next(inputs)), \
             mock.patch.object(pks, "ask_confirm", side_effect=[False]), \
             mock.patch.object(pks, "workspace_quick_check", return_value=[]), \
             mock.patch.object(pks, "instance_quick_check", return_value=[]):
            plan, _ = pks.build_init_plan(self._args(), interactive=True)
        self.assertEqual(plan.repositories[0].clone_url,
                         "https://github.com/company/api.git")
        self.assertFalse(plan.repositories[0].insecure_http)

    def test_name_first_workspace_default_from_name(self):
        """先问项目名称；中文名称不被误当作路径；Workspace 默认按项目名推导。"""
        inputs = iter([
            "智慧业务系统",                             # 项目名称（第一步）
            "",                                        # Workspace（回车接受默认）
            "",                                        # PKS 实例目录（默认）
            "git@github.com:company/api.git",          # 后端
            "",                                        # 后端代码分支（默认）
            "", "", "",
        ])
        with mock.patch.object(pks, "ask_input",
                               side_effect=lambda *a, **k: next(inputs)), \
                mock.patch.object(pks, "workspace_quick_check", return_value=[]), \
                mock.patch.object(pks, "instance_quick_check", return_value=[]):
            plan, _ = pks.build_init_plan(self._args(), interactive=True)
        self.assertEqual(plan.project_name, "智慧业务系统")
        # 中文名称 → 稳定哈希 ID；Workspace 是自动路径，而非把中文名称当作路径
        self.assertRegex(plan.project_id, r"^project-[0-9a-f]{8}$")
        # 第四轮新规则：默认 Workspace = 当前终端目录；中文名称不作为路径
        self.assertEqual(Path(plan.workspace).resolve(), Path.cwd().resolve())
        self.assertNotIn("智慧业务系统", plan.workspace)

    def test_name_with_custom_workspace_path(self):
        import shutil
        import tempfile

        temp_root = Path(tempfile.mkdtemp(prefix="pks-custom-workspace-"))
        self.addCleanup(shutil.rmtree, temp_root, ignore_errors=True)
        custom_workspace = temp_root / "biz-app"
        custom_workspace.mkdir()

        inputs = iter([
            "My Biz App",                              # 项目名称
            str(custom_workspace),                     # 当前平台有效的自定义绝对路径
            "",                                        # PKS 实例目录（默认）
            "git@github.com:company/api.git",          # 后端
            "",                                        # 后端代码分支（默认）
            "", "", "",
        ])
        with mock.patch.object(pks, "ask_input",
                               side_effect=lambda *a, **k: next(inputs)):
            plan, _ = pks.build_init_plan(self._args(), interactive=True)
        self.assertEqual(plan.project_name, "My Biz App")
        self.assertEqual(Path(plan.workspace).name, "biz-app")
        self.assertTrue(Path(plan.workspace).samefile(custom_workspace))
        self.assertEqual(plan.project_id, "my-biz-app")          # ID 优先来自项目名

    def test_plan_renders_http_warning(self):
        plan = pks.InitPlan(project_name="x", project_id="x",
                            workspace="C:/temp/x" if __import__("os").name == "nt"
                            else "/tmp/x",
                            instance_name=pks.INSTANCE_NAME,
                            repositories=[pks.RepositorySpec(
                                id="backend", clone_url="http://192.168.1.100/g/r.git",
                                target_name="backend", insecure_http=True)])
        text = pks.render_plan(plan, "AGENTS.md", "will_create", [], resume=False)
        self.assertIn("HTTP 警告", text)
        self.assertIn("传输未加密", text)


if __name__ == "__main__":
    unittest.main()
