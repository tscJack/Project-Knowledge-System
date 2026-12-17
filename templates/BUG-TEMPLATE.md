---
schema_version: 1
id: BUG-MYAPP-001
title: "缺陷现象标题，不写未证实根因"
type: bug
status: reported
severity: P2
verification: pending
change_class: L1
risk_overlay: N/A
change_class_reason: "既有已确认行为未按预期工作，属于局部缺陷修复"
feature_id: N/A
api_ids: []
owner: "待分配"
next_action: "补充最小复现条件并确认影响范围"
reporter: "开发者反馈"
created_at: "2026-12-16"
updated_at: "2026-12-16"
related: []
---

# BUG-MYAPP-001：缺陷现象标题

> 正文使用简体中文。以下英文章节标题是稳定机器锚点，禁止翻译。未确认内容写“待确认”，不得猜测。

## Symptom

- 期望行为：
- 实际行为：
- 首次观察时间：

## Impact

- 影响用户/角色：
- 影响范围：
- 业务后果：
- 发生频率：
- 绕行方案：

## Environment

- 仓库 / 分支 / commit：
- 运行环境与版本：
- 页面 / 路由 / API / 组件：
- 相关数据前提：
- 依赖服务状态：

## Reproduction

1. 前置条件：
2. 操作步骤：
3. 实际结果：
4. 期望结果：

最小复现输入（脱敏）：

## Root cause

### RC-01：根因标题

- 分类：
- 状态：`confirmed` / `inferred` / `pending`
- 触发条件：
- 具体机制：
- 代码 / 数据锚点：
- 证据：
- 已排除假设：

> 有多个根因时复制 `RC-xx` 小节；不能把多个猜测合并成一个已确认根因。

## Fix

- 修复方案：
- 改动文件：
- 是否改变外部契约：
- 数据 / 配置 / 迁移影响：
- 兼容性影响：
- 回滚方式：

## Regression evidence

| Scenario | Command / Operation | Environment / Commit | Expected | Actual | Result | Evidence | Executed At / By |
|---|---|---|---|---|---|---|---|
| 原始复现步骤回归 | 未执行 | — | 缺陷不再发生 | 未执行 | Not Run | — | — |

## Affected contracts/knowledge

| 类型 | ID / 路径 | 是否需要更新 | 状态 / 说明 |
|---|---|---|---|
| API Contract | — | 否 | — |
| Feature | — | 否 | — |
| Canonical Knowledge | — | 待判断 | — |

## Rollback

- 回滚触发条件：
- 回滚操作：
- 数据恢复 / 备份：
- 回滚验证：

## Knowledge update

- canonical updated：路径和修改点 / 不适用及原因
- candidate proposed：KC ID / 不适用及原因
- no new reusable knowledge：理由
- 新增待核实项：

## Change log

| 日期 | 状态变更 | 说明 | 操作人 |
|---|---|---|---|
| 2026-12-16 | -> reported | 创建缺陷记录 | 待填写 |

## Breakpoint（仅跨会话中断时保留）

- **正在做：**
- **下一步：**
- **未决问题：**
- **已知坑：**
