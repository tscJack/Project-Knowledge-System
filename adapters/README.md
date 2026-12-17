# Adapters（Agent 薄入口）

本目录存放面向不同 Agent Harness 的薄入口模板。**入口只做发现和引用，不复制任何 Core 规则正文。**

## 原则

1. 薄入口是可选的；只有用户明确同意后才在 Workspace Root 或实例根创建/修改。
2. 入口只包含：PKS 实例位置、启动集文件指针、本 Agent 的最小注意事项。
3. 不在入口中复制 CORE-RULES / TASK-ROUTING / CONTEXT-POLICY 的任何规则正文。
4. 不为每个模型维护一套重复规则；模型差异通过实测验证，必要时才增加薄适配说明。

## 文件

| 文件 | 用途 | 安装位置（需用户同意） |
|---|---|---|
| `AGENTS.md` | 通用 Agent 入口模板 | Workspace Root 或 Project PKS Instance 根 |
| `CLAUDE.md` | Claude Code 入口模板 | 同上；内容引用 AGENTS.md，避免双份维护 |

实例内的标准入口（`AGENTS.md` / `CLAUDE.md`）随 `templates/instance/` 一起复制。
