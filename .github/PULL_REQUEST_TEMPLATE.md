# Pull Request 说明（模板）

## 变更类型

- [ ] 产品资产（core / adapters / roles / templates / schemas / scripts / tests）
- [ ] 设计基线（design/）
- [ ] 文档（README / docs / examples）
- [ ] 示例（examples/）
- [ ] 其他

## 自查清单

- [ ] 未引入数据库 / RAG / 向量库 / MCP 核心依赖 / Dashboard / GUI / 强制 CLI
- [ ] 未增加新的状态枚举、Task Type、角色、知识域或 ID 前缀（若增加，已提交偏差请求并获批准）
- [ ] 未包含任何业务数据、真实密钥、个人敏感信息或本机绝对路径
- [ ] 简体中文正文；机器字段 / 枚举 / 路径保持英文
- [ ] 涉及 Managed 文件时已同步 `MANAGED-FILES.md` 映射
- [ ] 涉及 Schema / 模板时已通过静态校验（yaml 解析 + JSON Schema）
- [ ] Manifest（`package-manifest.json`）已同步更新，无漏列
