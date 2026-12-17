# RETRIEVAL-POLICY（检索次序与停止规则）

> 本文件定义任务上下文的检索次序、精确定位要求和停止条件。正文简体中文；机器标识保持英文。路由入口见 `retrieval/TASK-ROUTING.md`；启动集见 `agent-system/CONTEXT-POLICY.md`。

## 1. 检索次序

1. **当前请求：** 请求中已给出的精确 ID、路径、错误文本、方法/类、端点、表名——直接使用，不重复检索。
2. **工作记录：** 按精确 ID 查 `work/`（BUG、Feature、API Contract、ADR、Integration）；先查 Canonical Owner，不查副本。
3. **知识索引：** `knowledge/INDEX.md` 按 domain / keywords 定位；只读命中的 Canonical 文件相关章节。
4. **项目档案：** `project/PROFILE.yaml` 中与任务相关的仓库、组件、Capability、命令条目。
5. **源码与配置：** 按 Profile 声明的仓库路径做精确文件/符号定位；引用给出 `repository_id + 相对路径 + 符号/行`。

## 2. 精确定位要求

1. 优先 ID / 路径 / 符号 / 唯一错误字符串；禁止默认全量读取目录或批量加载所有记录。
2. 大文件只读相关章节；一次检索读取的文件数量与任务规模成比例。
3. `knowledge/candidates/` 只在明确 Candidate ID、续接关联记录或审查 Candidate 时读取。
4. `state/ACTIVE-*.md` 只作为入口投影；确认状态必须回读权威记录。

## 3. 停止规则

满足以下任一条件即停止检索，不再扩展：

1. 必要证据齐备：能回答“改动什么文件、依据什么约束、如何验证结果”。
2. 复用明确：既有 BUG / Feature / Canonical Knowledge 已覆盖当前问题的根因与处理方式。
3. 边界确认：已确认该范围内不存在相关记录（对应目录为空或 ID 无命中），并记录“已查无”。
4. 达到任务声明的检索范围上限（Route Result `stop_when` 条件成立）。

停止后进入执行；执行中新证据触发 `TASK-ROUTING.md` §6 的动态重路由，才允许扩大范围。

## 4. 冲突与缺失处理

1. 同一事实出现两个权威来源时，报告冲突并暂停写入，不静默选择一边。
2. 检索无结果时区分“确无”与“未查”：只有按本文件次序查过对应 Canonical Path 才能说“确无”。
3. Profile 未声明且源码未确认的事实一律标记 `unknown`，不写入记录正文当作事实。
