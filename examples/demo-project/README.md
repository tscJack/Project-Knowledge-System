# demo-project（合成演示项目）

> 这是一个**合成的最小演示项目**，仅用于演示 PKS 接入、B0/B1 初始化和一个最小工作流。不包含任何真实业务数据、公司内部系统内容或真实凭据。

## 项目形态

- 单仓库 Python 命令行小工具（todo 列表）；
- 构建入口：`python -m pytest`（测试）；
- 无数据库、无网络服务、无真实凭据。

## 文件

| 文件 | 说明 |
|---|---|
| `app.py` | Todo 列表的最小实现（add / complete / summary） |
| `test_app.py` | 对应单元测试 |

## 用途

1. `examples/example-instance/` 的 `.pks/config.yaml` 以本目录为 Source Repository，演示 sibling 仓库相对路径写法。
2. 供新用户演练：把 `templates/instance/` 复制为 `project-pks/`，完成 B0/B1，然后跑一个 quick-change 或 BUG 任务。
3. 不得把本目录内容当作产品规范的一部分；它是示例数据。
