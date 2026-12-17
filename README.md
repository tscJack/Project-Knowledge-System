# PKS — Project Knowledge System

面向 AI Coding Agent 的轻量级项目上下文与工程知识连续性框架。帮助开发者把项目背景、工程约束、决策、历史问题与可复用经验组织为可检索、可验证、可持续演进的项目知识，使不同会话、不同 Agent 能恢复正确的工程上下文。

> **状态：** v0.1.0 开发中（按 Batch 逐批实施，当前完成 B00 设计基线修正 + B01 产品仓库骨架）。许可证待定（见 `docs/LICENSE-NOTE.md`）。

## 核心价值

1. 新项目最小初始化后即可开始真实任务（渐进式 Bootstrap B0/B1）；
2. 知识由真实任务逐步建立，不做接入前全量扫描；
3. 每次任务只读取必要的角色视角、工作流和项目知识；
4. BUG / Feature / API Contract / ADR / Integration / Knowledge 单一权威来源；
5. 简体中文规则 + 稳定英文机器标识，适配 DeepSeek / GLM 等中文模型；
6. 项目 PKS 实例独立存放，不污染业务源码仓库。

## 仓库结构

| 目录 | 内容 |
|---|---|
| `core/` | Core 规则唯一源：`agent-system/`（CORE-RULES / CONTEXT-POLICY / LANGUAGE-POLICY / KNOWLEDGE-LIFECYCLE）、`retrieval/`（TASK-ROUTING / RETRIEVAL-POLICY） |
| `adapters/` | Agent 薄入口模板（AGENTS.md / CLAUDE.md），只引用不复制 |
| `roles/` | 三份默认 Role Profile 唯一源（frontend / backend / fullstack） |
| `templates/` | 记录模板（BUG / FEATURE / TASKS / KNOWLEDGE / CANDIDATE / API / ADR / INTEGRATION / HANDOFF）+ `templates/instance/`（空白实例模板） |
| `schemas/` | 9 个机器契约 Schema（bug / feature / tasks / config / bootstrap-state / knowledge / project-profile / role-profile-frontmatter / route-result） |
| `tests/` | 行为验收用例（routing / bug / feature / knowledge）与示例配置 |
| `examples/` | `example-instance/`（B0 完成态干净示例实例）、`demo-project/`（合成演示项目） |
| `scripts/` | 轻量检查器/索引生成器（后续 Batch 交付，见目录内 README） |
| `docs/` | 设计基线说明、许可证待选说明 |
| `MANAGED-FILES.md` | Product Source → Instance Destination 映射与 Managed / User-owned / Generated 边界 |
| `product-manifest.json` | 发行资产完整清单 |

> 本仓库只包含产品发行内容。设计基线、实施报告与验收记录维护在产品仓库之外的 PKS 实施工作区（`design-reference/`、`implementation/`），见 `docs/DESIGN-BASELINE.md`。

## 快速开始（概念流程）

1. 把 `templates/instance/` 复制为目标项目 Workspace 下的 `project-pks/`（独立目录，不是源码仓库内部）；
2. 完成 B0：创建实例 Git 边界，填写 `.pks/config.yaml`（参照 `examples/example-instance/.pks/config.yaml`）；
3. 完成 B1：有限只读检查后生成 `project/PROFILE.yaml`（未知事实标 `unknown`）；
4. 开始第一个真实任务：Agent 按实例入口 → 固定启动集 → `retrieval/TASK-ROUTING.md` 路由执行。

> 当前版本的工具脚本尚未交付（见 `scripts/README.md` 的批次计划）；初始化与任务执行按各功能设计的人工流程操作。

## 设计与验证状态

- 设计基线：`PKS-Product-Design-Package-v0.6`（Batch 00 冻结，静态校验 76/76 Passed），独立于本仓库维护，位置见 `docs/DESIGN-BASELINE.md`；
- 产品实现：按 `IMPLEMENTATION-ROADMAP` 逐 Batch 进行；B02 交付 Config / Profile / Bootstrap B0–B1 流程，B03 路由，B04 知识，B05 BUG，B06 Feature，B07 检查器，B08 跨 Agent / 模型 / 跨项目验证；
- DeepSeek / GLM 实测与跨项目验证尚未执行；不要把静态校验结论当作运行时验证。

## 边界承诺

- 不引入必需数据库、RAG、向量库、知识图谱、MCP 核心依赖、Dashboard、GUI、云服务或强制 CLI；
- 默认 Markdown + YAML + Git + 必要轻量脚本；
- 不向业务源码仓库写入 PKS 管理文件；Workspace Root 薄入口需用户明确同意。

## 贡献

见 `CONTRIBUTING.md`；安全报告见 `.github/SECURITY.md`；许可证决策见 `docs/LICENSE-NOTE.md`。
