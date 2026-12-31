# PKS 开发辅助工具

本目录仅存放产品维护和回归评测辅助工具，不属于用户日常操作入口，也不由 PKS Runtime 暴露。

当前工具：

- `eval_routing.py`：对 `tests/routing-cases.yaml` 执行固定路由金标准评测。

运行：

```bash
python devtools/eval_routing.py
```

开发维护说明见 [产品开发者指南](../docs/DEVELOPER-GUIDE-zh-CN.md)。
