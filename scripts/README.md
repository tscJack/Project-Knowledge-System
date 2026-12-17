# scripts/（轻量检查 / 初始化 / ID 辅助脚本）

本目录存放产品附带的轻量 Python 脚本。这些脚本不是强制 CLI 产品（BASELINE §6.3：轻量本地辅助脚本不是用户必须学习的 CLI 产品）；Agent 也可以按各功能设计的人工流程完成相同工作，脚本只是把确定性步骤自动化。

## 已交付（Batch 02）

| 脚本 | 职责 | 对应设计 |
|---|---|---|
| `pks_bootstrap_common.py` | 共用库：Schema 校验、实例根相对路径解析、嵌套检查、overall_status 派生、独占创建、凭据文件识别 | Bootstrap §3/§4 |
| `b0_install.py` | B0 Install/Attach：目标确认、模板安装、独立 Git 边界（需 `--git` 用户同意）、仓库关联、薄入口（需 `--entry`）、幂等/断点恢复 | Bootstrap §5 |
| `b1_profile.py` | B1 最小项目档案：有限只读发现（根目录一层 + 构建文件 allowlist + CI 入口）、生成 `project/PROFILE.yaml`、unknown 保留 | Bootstrap §6 |
| `validate_instance.py` | 校验 config / bootstrap-state / PROFILE 及 overall_status 派生一致性 | Bootstrap §3.3/§4 |
| `next_id.py` | 最小 ID 创建辅助：从 Canonical Path 扫描最大序号 + 独占创建，不建第二份序号库 | BASELINE §6.3 |

## 运行约束

- 只依赖 Python 标准库 + PyYAML + jsonschema；
- B1 绝不读取凭据文件内容（`.env`/`*.pem`/`*.key`/`gradle.properties` 等只记录存在）、不运行构建/测试、不安装依赖、不递归源码树；
- 所有写入采用独占创建，绝不覆盖用户文件；重复执行幂等。

## 后续批次

| 计划能力 | 交付批次 | 说明 |
|---|---|---|
| 路由评测工具（对固定案例批量检查） | B03 | 输入 `tests/routing-cases.yaml` |
| 知识生命周期校验（Candidate 三态、验证证据） | B04 | 独立、可组合的检查器 |
| 记录 Schema 校验、任务依赖/无环检查、状态门禁检查 | B05–B07 | 可在无 CLI 环境调用的检查器 |
| `state/ACTIVE-BUGS.md` / `ACTIVE-FEATURES.md` 索引生成（含处置分区） | B07 | 只重建生成区域，不覆盖用户维护区 |
| 实例内重复 ID 全量检查、Secret/PII 静态检查 | B07 | `Passed` / `Failed` / `Skipped` / `Blocked` 明确区分 |
