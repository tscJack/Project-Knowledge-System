# CONTEXT-POLICY（按需上下文加载）

> 本文件不是默认启动文件。默认启动只读取实例入口 `AGENTS.md` 与产品规则 `agent-system/CORE-RULES.md`；本文件仅在需要判断上下文加载、入口异常或资产缺失时读取。

## 1. 默认启动集

每次进入 Project PKS Instance 后，只需读取：

1. 实例根 `AGENTS.md`；
2. `agent-system/CORE-RULES.md`；
3. `agent-system/CORE-RULES.local.md`（可选，仅在存在时读取）。

`CLAUDE.md` 只通过 `@AGENTS.md` 引用同一入口，不重复加载规则正文。默认不自动加载本文件、`retrieval/TASK-ROUTING.md`、`retrieval/RETRIEVAL-POLICY.md`、`LANGUAGE-POLICY.md`、Role Profile、`PROFILE.yaml`、工作记录或知识库。

## 2. 按需加载

- **简单、明确、局部、低风险任务：** 直接依据用户请求定位必要文件，修改并运行贴近变更的验证；不需要先执行 Router，也不需要广泛读取项目档案、历史记录或知识库。
- **任务复杂、边界不清或需要正式追踪：** 按需读取 `retrieval/TASK-ROUTING.md`。只有机器路由结果确实有帮助时才调用 `runtime run route`；不把命令调用当作任务前置门槛。
- **需要复用历史结论或知识：** 按需读取 `retrieval/RETRIEVAL-POLICY.md`，按当前任务线索定向检索；无明确线索时不做全库扫描。
- **需要某个工程视角：** 只读取本次任务相关的一个 Role Profile；只有实际跨边界协作时才增加第二视角。
- **修改正式工作记录或产品文档：** 按需读取 `LANGUAGE-POLICY.md`、相应模板和 Schema。
- **初始化、入口故障、工作流资产缺失：** 需要时读取本文件对应章节；升级、删除、Repository 生命周期等特殊操作遵守 CORE-RULES 的安全边界并查阅对应 CLI 说明。

## 3. 加载失败与降级

1. 实例入口或 `CORE-RULES.md` 缺失时，先报告缺失项；在安全规则无法确认时，不执行删除、覆盖、升级、生产操作等高风险写入。
2. `.pks/config.yaml` 缺失或仓库路径不可解析时，不猜测路径；向用户确认后继续。
3. `PROFILE.yaml` 尚未建立时允许开展范围明确的任务，但涉及项目结构、命令、Capability 等事实必须先核实，不得猜测。
4. 仓库生命周期以 `.pks/config.yaml` 为操作依据；`Retired` 仓库只用于历史追溯，`Pending Revalidation` 仓库不得用于正常代码修改、构建和部署。
5. 工作流规范、模板或工具缺失时，不自造平行状态机或记录规范；使用现有可验证资产完成必要工作，无法安全完成时明确报告阻塞原因。
6. 只有确实需要调用 PKS 自动化工具时，才从 `.pks/local-paths.yaml` 读取 `product_root`。缺失或无效时询问用户如何绑定，不扫描磁盘、不猜测安装位置。
