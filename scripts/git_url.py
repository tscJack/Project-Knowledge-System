# -*- coding: utf-8 -*-
"""Git Clone URL 解析、语法校验与脱敏（B09 增量修正：多格式兼容性增强）。

职责边界（三层验证机制的第一层 + 第二层辅助）：
- 第一层（本模块，纯语法、无网络）：识别 http / https / ssh:// URI / SSH SCP 四类形式，
  支持内网 IP、内网 DNS 域名、自定义端口、多级 Group/Subgroup、反向代理子路径、
  合法 URL 编码路径、SSH config Host Alias、IPv6 标准形式；`.git` 后缀可选。
  不对用户输入做不必要的大小写转换或路径重写。
- 第二层辅助：对 `git ls-remote` 的失败输出做错误分类（DNS / 连接拒绝 / 超时 /
  认证失败 / TLS 证书 / SSH 主机密钥 / 仓库不存在），供编排层输出准确中文原因，
  不把"URL 格式无效"与网络 / 认证 / 仓库问题混为一谈。
- 凭据安全：拒绝把 Token / 密码嵌入 URL（http/https userinfo 一律拒绝）；
  redact_git_url() 供日志脱敏；不保存凭据。

真实可达性、权限与仓库存在性由编排层用 `git ls-remote --heads` 验证
（空仓库 rc=0 且无输出，属合法情况，单独识别）。

只依赖 Python 标准库；本模块不执行任何网络访问、不调用外部进程。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import parse_qsl, urlsplit, urlunsplit

# ---------------------------------------------------------------- 常量

# SCP 形式：[user@]host:path；与标准 URL 不同，不能用 URL Parser 解析。
# host 不允许 [ ] : / \（IPv6 必须使用 ssh:// 标准形式）；user 允许传输用户名。
SCP_RE = re.compile(r"^(?:([A-Za-z0-9._~-]+)@)?([A-Za-z0-9._~-]+):(.+)$")
# scheme:// 前缀（http:// https:// ssh:// git:// file:// ...）
SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
# URL 查询参数中疑似凭据的键名（防御性拒绝）
CRED_QUERY_KEY_RE = re.compile(
    r"^(token|access[_-]?token|api[_-]?key|apikey|secret|password|passwd|"
    r"private[_-]?token|pat|auth|credential[s]?|key|session|sid|sig|sign)$", re.I)

# ---------------------------------------------------------------- 错误分类（第二层辅助）

# 按顺序匹配 git stderr（小写化后）；先具体后一般，首个命中生效。
GIT_ERROR_PATTERNS: list[tuple[str, list[str]]] = [
    ("dns_failure", [
        r"could not resolve host", r"name or service not known",
        r"temporary failure in name resolution", r"no address associated with hostname",
    ]),
    ("timeout", [
        r"connection timed out", r"operation timed out", r"timed out",
    ]),
    ("connection_refused", [
        r"connection refused",
    ]),
    ("tls_error", [
        r"ssl certificate problem", r"certificate verify failed",
        r"certificate has expired", r"certificate is not yet valid",
        r"self.signed certificate", r"unable to get local issuer certificate",
    ]),
    ("auth_failure", [
        r"authentication failed", r"access denied", r"permission denied",
        r"unauthorized", r"http basic", r"terminal prompts disabled",
        r"401", r"403 forbidden",
    ]),
    ("ssh_host_key", [
        r"host key verification failed", r"no matching host key",
        r"remote host identification has changed",
    ]),
    ("ssh_connect", [
        r"kex_exchange_identification", r"connection closed by",
        r"connection reset by peer", r"broken pipe",
    ]),
    ("repo_not_found", [
        r"repository not found", r"could not be found",
        r"does not appear to be a git repository", r"404",
    ]),
]

ERROR_ZH: dict[str, str] = {
    "dns_failure": "DNS 解析失败：无法解析主机名（检查内网 DNS / VPN / 代理设置）",
    "timeout": "连接超时：远端长时间无响应（检查网络可达性、防火墙或代理）",
    "connection_refused": "连接被拒绝：目标端口未开放或服务未监听（检查地址与端口）",
    "tls_error": "TLS 证书校验失败：自签名 / 企业 CA 未加入系统信任"
                 "（请导入企业 CA 证书；不要全局关闭 sslVerify）",
    "auth_failure": "认证失败：凭据无效或权限不足"
                    "（检查 Git Credential Manager / SSH Key / Token 权限）",
    "ssh_host_key": "SSH 主机密钥校验失败：首次连接请先在终端手动执行一次 git fetch "
                    "并确认 known_hosts",
    "ssh_connect": "SSH 连接中断：远端关闭了连接（检查 SSH 服务、端口与网络）",
    "repo_not_found": "仓库不存在或无访问权限：确认仓库路径、可见性与账号权限"
                      "（部分 Git 服务对无权限仓库同样返回不存在）",
    "unknown_access_failure": "Git 访问失败（原因未分类；详见下方脱敏输出）",
}


def classify_git_failure(stderr: str, rc: int) -> tuple[str, str]:
    """对 git ls-remote / clone 的失败输出做错误分类。

    返回 (错误码, 中文说明)。错误码 ∈ dns_failure / timeout / connection_refused /
    tls_error / auth_failure / ssh_host_key / ssh_connect / repo_not_found /
    unknown_access_failure。空仓库不经过本函数（rc=0 且无输出，由编排层识别）。
    """
    text = (stderr or "").lower()
    for code, patterns in GIT_ERROR_PATTERNS:
        for pat in patterns:
            if re.search(pat, text):
                return code, ERROR_ZH[code]
    return "unknown_access_failure", ERROR_ZH["unknown_access_failure"]


# ---------------------------------------------------------------- 数据结构

@dataclass
class GitUrl:
    """解析后的 Git Clone URL 结构。raw 保留用户原始输入（仅去首尾空白）。"""
    kind: str                 # http / https / ssh_uri / scp
    raw: str                  # 原始输入（未做大小写转换 / 路径重写）
    host: str
    path: str
    user: Optional[str] = None
    port: Optional[int] = None
    warnings: list = field(default_factory=list)

    @property
    def insecure_http(self) -> bool:
        return self.kind == "http"

    def sanitized(self) -> str:
        return redact_git_url(self.raw)


# ---------------------------------------------------------------- 解析

def _split_scheme_url(url: str) -> tuple[Optional[GitUrl], str]:
    """解析 scheme:// 形式（http / https / ssh / 其他协议）。"""
    sp = urlsplit(url)
    scheme = sp.scheme.lower()

    if scheme == "git":
        return None, ("不接受 git:// 明文协议：该协议未加密且无认证机制，"
                      "默认不支持（如确需使用请自行配置本地传输，例如 git daemon）")
    if scheme == "file":
        return None, ("不接受 file:// 本地地址：初始化面向远程 Git 仓库；"
                      "本地已有仓库请直接使用底层脚本 b0_install.py --repo id=本地路径")
    if scheme in ("ftp", "ftps", "rsync"):
        return None, f"不支持 {scheme}:// 协议；支持 http / https / ssh 形式的 Git URL"
    if scheme not in ("http", "https", "ssh"):
        return None, (f"不支持 {scheme}:// 协议；"
                      "支持 http / https / ssh:// 及 SSH SCP（user@host:path）形式")

    # 端口合法性（urlsplit.port 对非法/越界端口抛 ValueError）
    try:
        port = sp.port
    except ValueError:
        return None, "端口非法（须为 0-65535 的数字）"

    # userinfo：http/https 一律拒绝（凭据不进 URL）；ssh 仅允许无密码的传输用户名
    userinfo = None
    if "@" in sp.netloc:
        raw_userinfo = sp.netloc.rsplit("@", 1)[0]
        if ":" in raw_userinfo:
            return None, ("URL 中嵌入密码 / Token 是不允许的（userinfo 含冒号）；"
                          "请使用系统 Git Credential Manager 或 SSH Key 认证")
        if scheme in ("http", "https"):
            return None, ("HTTP/HTTPS URL 不允许携带 userinfo（会被当作凭据来源）；"
                          "请使用系统 Git Credential Manager 认证")
        userinfo = raw_userinfo

    if not sp.hostname:
        return None, "URL 缺少主机名（Host）"
    if not sp.path or sp.path == "/":
        return None, "URL 缺少仓库路径"

    kind = {"http": "http", "https": "https", "ssh": "ssh_uri"}[scheme]
    warnings: list[str] = []
    if scheme == "http":
        warnings.append("HTTP 传输未加密：内网 Git 服务可用，建议优先使用 SSH 或 HTTPS")
    return GitUrl(kind=kind, raw=url, host=sp.hostname, path=sp.path,
                  user=userinfo, port=port, warnings=warnings), ""


def _split_scp_url(url: str) -> tuple[Optional[GitUrl], str]:
    """解析 SSH SCP 形式：[user@]host:path。不能用标准 URL Parser。"""
    m = SCP_RE.match(url)
    if not m:
        return None, ""
    user, host, path = m.group(1), m.group(2), m.group(3)

    # Windows 盘符路径形态：单字母主机 + 以斜杠开头的路径（C:/... 与 C:\...）
    if len(host) == 1 and path.startswith(("/", "\\")):
        return None, ("疑似 Windows 盘符路径而非 Git URL"
                      "（盘符 + 冒号 + 斜杠路径）；请提供远程仓库地址")
    if "\\" in path:
        return None, "SSH 仓库路径不能包含反斜杠（疑似本地路径）"
    if path.startswith("-"):
        return None, "SSH 仓库路径不能以 - 开头"
    if "[" in host or "[" in path:
        return None, ("IPv6 地址在 SCP 形式下有歧义；"
                      "请使用标准形式：ssh://git@[IPv6地址]:端口/路径")
    if not path:
        return None, "缺少仓库路径"
    return GitUrl(kind="scp", raw=url, host=host, path=path, user=user), ""


def parse_git_url(raw: str) -> tuple[Optional[GitUrl], str]:
    """解析 Git Clone URL；返回 (GitUrl|None, 中文错误说明)。

    识别顺序：scheme:// 形式优先；否则尝试 SSH SCP 形式（含 Host Alias，
    可不带 user@）；两者都不匹配时给出明确原因。
    """
    url = (raw or "").strip()
    if not url:
        return None, "Git URL 不能为空"
    if "\x00" in url:
        return None, "Git URL 含非法控制字符"
    if any(c.isspace() for c in url):
        return None, "Git URL 不能包含空白字符"

    if SCHEME_RE.match(url):
        return _split_scheme_url(url)

    if url.startswith("["):
        return None, ("IPv6 地址请使用标准 URL 形式："
                      "ssh://git@[IPv6地址]:端口/路径 或 http(s)://[IPv6地址]/路径")

    # SCP 形式（无 scheme）；user 可省略（SSH config Host Alias）
    got, err = _split_scp_url(url)
    if got is not None:
        return got, ""
    if err:
        return None, err
    return None, ("不是有效的 Git URL：缺少协议前缀或不符合 SSH 形式；"
                  "远程仓库请使用 http(s)://host[:port]/路径、ssh://... 或 "
                  "user@host:path（Host Alias 亦可）")


# ---------------------------------------------------------------- 语法校验 / 规范化 / 脱敏

def validate_git_url_syntax(raw: str) -> tuple[bool, str, dict]:
    """第一层：纯语法校验（无网络）。返回 (ok, 中文错误, info)。

    info = {"clone_url": 校验通过的原始 URL（仅去首尾空白，不做改写）,
            "kind": http/https/ssh_uri/scp, "host": ..., "warnings": [...]}
    """
    got, err = parse_git_url(raw)
    if got is None:
        return False, err, {}

    # 凭据防御：URL 查询参数不得携带疑似凭据键
    sp = urlsplit(got.raw)
    if sp.query:
        for key, _ in parse_qsl(sp.query, keep_blank_values=True):
            if CRED_QUERY_KEY_RE.match(key):
                return False, f"URL 查询参数疑似携带凭据（{key}=），已拒绝", {}

    info = {"clone_url": got.raw, "kind": got.kind, "host": got.host,
            "warnings": list(got.warnings)}
    return True, "", info


def normalize_git_url(raw: str) -> str:
    """最小规范化：去首尾空白。不做大小写转换、不改写路径（保留原样交给 git）。"""
    return (raw or "").strip()


def redact_git_url(raw: str) -> str:
    """日志脱敏：去除 userinfo、丢弃疑似凭据查询参数与 fragment；SCP 形式原样返回。"""
    url = normalize_git_url(raw)
    if "://" not in url:
        return url
    sp = urlsplit(url)
    netloc = sp.netloc
    if "@" in netloc:
        netloc = netloc.rsplit("@", 1)[1]
    query = sp.query
    if query:
        keys = [k for k, _ in parse_qsl(query, keep_blank_values=True)]
        if any(CRED_QUERY_KEY_RE.match(k) for k in keys):
            query = ""
    return urlunsplit((sp.scheme, netloc, sp.path, query, ""))
