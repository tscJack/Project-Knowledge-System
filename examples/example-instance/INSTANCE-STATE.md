# example-instance（干净示例实例）

> 这是按 `templates/instance/` 复制生成的**干净示例实例**，演示 B0（Install / Attach）完成、B1 待执行的状态。不含任何业务知识、BUG / Feature 记录或真实凭据。

## 当前状态（`.pks/bootstrap-state.yaml`）

| 阶段 | 状态 | 说明 |
|---|---|---|
| B0 Install / Attach | `completed` | 已创建 `.pks/config.yaml` 与本状态文件 |
| B1 Minimal Project Profile | `not_started` | 待执行：有限只读检查后生成 `project/PROFILE.yaml` |

## 演示要点

1. `config.yaml` 的 `repositories.demo.path: "../demo-project"` 演示 Source Repository 的 sibling 相对路径写法（相对本实例根解析）。
2. `agent-system/`、`retrieval/`、`roles/` 是产品仓库受管文件副本（见产品仓库 `MANAGED-FILES.md`）；升级时按映射处理。
3. `knowledge/`、`work/`、`state/`、`project/` 均未预创建——按需创建是渐进初始化的一部分。
4. 初始化顺序见本实例 `README.md`；本示例不得当作产品规范。
