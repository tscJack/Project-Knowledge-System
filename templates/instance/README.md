# Project PKS Instance（空白实例模板）

> 复制本目录到目标 Workspace（推荐目录名 `project-pks/`）即可获得一个空白 Project PKS Instance。随后按以下顺序初始化。

## 本模板包含的内容

| 路径 | 性质 | 说明 |
|---|---|---|
| `AGENTS.md` | Managed（薄入口） | 通用 Agent 入口；只引用 Core，不复制正文 |
| `CLAUDE.md` | Managed（薄入口） | Claude Code 入口；引用 `AGENTS.md` |
| `agent-system/CORE-RULES.md` | Managed | 执行边界与单一事实规则 |
| `agent-system/CONTEXT-POLICY.md` | Managed | 按需上下文加载与异常降级规则（不是默认启动文件） |
| `agent-system/LANGUAGE-POLICY.md` | Managed | 语言规则（简体中文 + 英文机器标识） |
| `agent-system/KNOWLEDGE-LIFECYCLE.md` | Managed | 知识生命周期入口与核心门禁 |
| `retrieval/TASK-ROUTING.md` | Managed | 唯一任务与角色路由入口 |
| `retrieval/RETRIEVAL-POLICY.md` | Managed | 检索次序与停止规则 |
| `roles/frontend.md` `roles/backend.md` `roles/fullstack.md` | Managed | 默认角色定义；按需加载，不含项目事实 |

## 模板不包含的内容（按需创建）

以下内容不在模板中预创建，由初始化或真实任务按需生成（渐进初始化，不预建空目录）：

- `.pks/config.yaml`、`.pks/bootstrap-state.yaml`、`.pks/local-paths.yaml` — 由 B0（Install / Attach）创建；其中 local-paths 保存本机 Workspace 与共享 Product Runtime 的绝对路径，并由实例 `.gitignore` 排除，不提交到 Instance Git；
- `.pks/managed-files.lock.yaml` — B0 自动生成并纳入 Instance Git，记录受管文件安装基线，不包含本机绝对路径；
- `project/PROFILE.yaml` — 由 B1（Minimal Project Profile）创建；
- `knowledge/`、`work/`、`state/`、`memory/`、`scripts/` — 有真实内容时创建。

## 初始化顺序

1. **B0（Install / Attach）：** 创建独立 Git 仓库边界；参照 `examples/example-instance/.pks/config.yaml` 填写本实例的 `.pks/config.yaml`（仓库路径相对本实例根目录）；创建 `.pks/bootstrap-state.yaml`。
2. **B1（Minimal Project Profile）：** 有限只读检查后生成 `project/PROFILE.yaml`；未知事实标 `unknown` / `pending`；完成后 `overall_status: ready_for_first_task`。
3. **Workspace Root 薄入口（可选）：** 参照产品仓库 `adapters/`；只有用户明确同意后才创建。

## 删除操作安全

Agent 删除文件前必须先执行产品 CLI 的 `safety delete-check`，并按实例 `agent-system/CORE-RULES.md` 的授权和保护规则执行。该检查只读，不会替 Agent 删除文件。

## 共享 Product Runtime

每个开发环境可以维护一份 PKS Product Repository，供多个 Project PKS Instance 共用。新实例在 B0 阶段自动记录当前产品目录；旧实例可从产品仓库运行 python pks.py runtime bind --instance <Instance Path> --dry-run 预览，再加 --yes 完成绑定。Instance 不复制产品脚本。

## Instance Upgrade（受控升级）

从当前 PKS 产品源码库执行以下命令。默认只读预检，展示兼容性、受管文件差异和本地修改状态：

```powershell
python pks.py instance upgrade --instance <Instance Path>
```

检查预览后，明确授权才执行：

```powershell
python pks.py instance upgrade --instance <Instance Path> --yes
```

缺少安装基线或被人工修改的受管文件默认保留；仅在确认差异后，才对指定相对路径重复使用 `--accept-managed`。升级前自动备份，失败回滚；不会删除旧受管文件，也不会覆盖 PROFILE、Repository、BUG、Feature、Task、Knowledge、Skill 等项目自有数据。详见产品仓库 `MANAGED-FILES.md`。

