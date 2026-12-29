# 贡献规范（CONTRIBUTING）

首次参与 Evertrail（原 PKS）产品开发，请先阅读 [`docs/DEVELOPER-GUIDE-zh-CN.md`](docs/DEVELOPER-GUIDE-zh-CN.md)，了解产品结构、权威文件和验证流程。本文件定义必须遵守的贡献边界。

## 语言要求

1. 面向开发者的文档、Agent 指令、Prompt、工作流和项目知识正文使用**简体中文**；
2. JSON/YAML 键、Schema 属性、状态枚举、Role / Task Type ID、命令、路径和脚本依赖锚点使用**英文**；
3. 不维护相同事实的中英文双份权威文件。

## 设计边界（不得突破）

1. 不新增数据库、RAG、向量库、知识图谱、MCP 核心依赖、Dashboard、GUI、云服务或复杂 CLI；
2. 不为每个角色复制一套 Core，不为每种语言/框架生成角色组合模板；
3. 不擅自增加状态、Task Type、角色、知识域或 ID 前缀；
4. 不把 Agent 推断写成已验证事实；不把 `Skipped` / `Blocked` 记为 `Passed`；
5. 不在仓库中提交真实密钥、个人敏感信息、未脱敏生产数据或本机绝对路径；
6. 需要偏离既有设计时，先提交偏差请求（Deviation Request）并获批准，不得先改代码再解释。

## 变更流程

1. **改前检查：** 确认要改的文件是否为唯一权威入口（避免制造第二份 Schema / 模板 / 规则）；
2. **同步映射：** 修改 `core/`、`roles/`、`templates/instance/` 中受管内容时，必须保持三者同步（校验脚本检查 hash 一致），并同步 `MANAGED-FILES.md`；
3. **同步 Manifest：** 新增/删除任何发行资产时同步 `product-manifest.json`；
4. **静态校验：** 涉及 Schema / 模板 / 示例的变更必须通过仓库校验脚本（PyYAML 解析 + JSON Schema 2020-12）；
5. **设计追溯：** 行为级变更需在对应功能设计或设计基线中留有依据；实现与设计不一致时在 PR 中说明并链接偏差请求；
6. **提交：** 一个 PR 聚焦一个主题；PR 描述使用 `.github/PULL_REQUEST_TEMPLATE.md` 自查清单。

## 行为验收

涉及工作流行为的变更（路由、BUG、Feature、知识生命周期）必须附带对应 `tests/` 用例的执行结果；无真实执行证据不得声明通过。
