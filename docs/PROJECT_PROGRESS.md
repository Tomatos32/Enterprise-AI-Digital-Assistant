# Enterprise AI Digital Assistant - 项目进展与体验深化路线图

> **当前阶段**：Demo 闭环基座（`Issue-0001 ~ Issue-0067`）、生产级深度改造（`Issue-0068 ~ Issue-0078`）、Windows 启停加固（`Issue-0079 ~ Issue-0080`）及对话自然化/工单动效深化（`Sprint U-01 ~ U-02` / `Issue-0081 ~ Issue-0085`）已全部闭环归档；正在推进 **工单去噪、WebGL 登录注册、转单流转与 TTFT/`ThoughtLine` 重构阶段（`Sprint U-03` / `Issue-0086 ~ Issue-0090`）**，`Issue-0086`（`100/100 APPROVED`）、`Issue-0087`（`95/100 APPROVED`）、`Issue-0088`（`100/100 APPROVED`）与 `Issue-0089`（`100/100 APPROVED`）已闭环  
> **关联文档**：[AGENTS.md](file:///g:/LLM_Learning/product/AGENTS.md) · [docs/DEFERRED_MODULES.md](file:///g:/LLM_Learning/product/docs/DEFERRED_MODULES.md) · [docs/MOCK_INVENTORY.md](file:///g:/LLM_Learning/product/docs/MOCK_INVENTORY.md) · [docs/FRONTEND_PROGRESS.md](file:///g:/LLM_Learning/product/docs/FRONTEND_PROGRESS.md)  
> **最后更新**：2026-12-15

---

## 1. 已闭环历史里程碑浓缩归档 (`Issue-0001 ~ Issue-0080`)

```text
【Demo 底座与控制面闭环 (Issue-0001~0067)】  ████████████████████████████ 100% (已归档 · 466 tests)
【生产级深度改造 P-01~P-03 (Issue-0068~0078)】████████████████████████████ 100% (已归档 · 11/11 APPROVED)
【Production Hardening (Issue-0079~0080)】   ████████████████████████████ 100% (已归档 · 554/555 full + 14/14 isolated)
【体验自然化与工单交互深化 (Issue-0081~0085)】 ████████████████████████████ 100% (Sprint U-01~U-02 全部闭环 · Issue-0081~0084 100/100, Issue-0085 95/100)
【工单去噪/WebGL登录/转单与TTFT (Issue-0086~0090)】██████████████████████░░░░░░  80% (Sprint U-03 进行中 · Issue-0086~0089 4/5 闭环)
```

| 阶段 | Issue 范围 | 已闭环交付核心成果（浓缩） |
| :--- | :---: | :--- |
| **Demo 底座、RBAC 与前端工作台** | `Issue-0001~0067` | FastAPI + Vue3 双主题通栏对话画布、`<ThoughtLine />` 思考流、WebSocket 流式与 Abort、9 账号多部门隔离、三大管理员控制面、六大制度域工单中心 (`/tickets`) 与审批恢复。 |
| **Sprint P-01：存储与真 RAG 评测** | `Issue-0068~0071` | 迁库本机 MySQL 8.4 + Alembic (`20261203_0001`)；接入 `fastembed` 真向量 + 双模 `BAAI/bge-reranker-v2-m3` + 硬拒答与真引用；落地 PDF 表格/DOCX 解析 + `parent_child_v1` 切片；构建 100 题端到端消融评测基准（G4 `Faithfulness=0.9567`, `Recall@5=0.9437`, `Hits@5=0.9625`）。 |
| **Sprint P-02：真循环 Agent 与上下文** | `Issue-0072~0074` | 落地 LangGraph `agent <-> tool` 循环 ReAct（原生 `bind_tools` + 并发执行 + `json-repair`/Pydantic 限次自愈 + MD5 死循环熔断 + 检索限次重检，槽位正则瘦身 `-75.58%`）；MySQL `SQLAlchemyCheckpointSaver` 持久化 Checkpointer + 全链路异步并发限流；Prefix Cache 物理布局、原子滑动窗口/摘要与 Redis 语义缓存。 |
| **Sprint P-03：真库闭环、Trace 与交付** | `Issue-0075~0078` | 清除 `MOCK_USERS_DB` 与内存 Saga/孤儿模块，落地 MySQL 8.4 真实用户认证、Saga 库存/采购/工单事务补偿与权限/报销工具；上线 OpenTelemetry + Langfuse 白盒 Trace 与点踩回归闭环；补齐 8 服务 Docker Compose、真实健康探针与 Locust 20/50 VU 实测压测基准。 |
| **Production Hardening：启停加固** | `Issue-0079~0080` | 修复 Windows `WinError 10013` 端口探测与 `--reload-dir backend` 锁定；重构纯 ASCII `.bat` + UTF-8 BOM PowerShell 5.1 跨代码页安全启停脚本。 |

---

## 2. 本轮实测暴露的核心问题诊断 (`Thinking process.txt` 复盘)

完成 `Issue-0068 ~ Issue-0080` 后通过真实多轮对话实测（`入职 UI 工程师配什么设备 → 刚好显示器坏了 → 想借用一台并申请修复工位网络`），定位到 4 类直接影响产品体验与真实落地感的问题：

1. **回复措辞高度机械化**：`context_window.py` 与 `generate_node.py` 强制注入 `[RAG Answer]:`、`[Tool Answer]:`、`根据……`、`【依据制度】`、`执行结果汇报`、`系统操作记录` 等公文/调试模板（流式或带编号时还会裸露标签），且重复复述前端气泡下方已展示的来源引用与内部系统字段。
2. **多轮意图偏移混淆与事实幻觉**：用户从“假设入职 UI 工程师”偏移到“今天显示器坏了”时，系统既复读了上一轮整段入职标配制度，又并行拼接了库存查询结果，还将当前登录人（`林小晴 / HR`）误当成 UI 工程师并混用标配机型与在库设备（`Dell UltraSharp 28 台`）。
3. **工单直写无确认、摘要截断失真且气泡堆砌内部字段**：未给用户弹窗/卡片确认修改即直接写库；`slot_extractor.py` 按逗号截断导致标题仅剩 `"借用一台"`、描述照搬原话，且把“借显示器”与“修工位网络”两个独立诉求硬塞进一单；回复中倾倒了用户无需在对话里看到的 `Ticket ID`、`Asset Ticket ID`、`P3`、`SLA < 4 小时 / < 24 小时` 等明细。
4. **工单 SLA 时效与通知流转缺少可视化动效承接**：SLA 倒计时应移入工单中心可视化呈现；Sidebar 缺少勿扰/公开通知切换与新工单动效提醒；工单中心缺少完整生命周期步进指示器。

---

## 3. 下一阶段开发计划 (`Sprint U-01 ~ U-03` / `Issue-0081 ~ Issue-0090`)

> `Sprint U-01 ~ U-02`（`Issue-0081 ~ Issue-0085`）已 100% 闭环；**`Sprint U-03`（`Issue-0086 ~ Issue-0090`）** 已完成 `Issue-0086`（工单中心去黑话与信息降噪）、`Issue-0087`（WebGL 流体登录/注册一体化页面与 RBAC 安全注册闭环）、`Issue-0088`（工单跨类型/跨部门转移流转闭环）与 `Issue-0089`（全链路 TTFT 降耗与零卡顿流畅流式输出重构），后续推进 **`ThoughtLine` 组件纯 JS/Tailwind v3 动效与主题重构 (`Issue-0090`)**。所有新增/重构组件严格适配暖白/曜黑双主题与零系统 Emoji 规范。

```text
Sprint U-01 (对话自然化、多轮抗偏移与工单 HITL 后端协议 · P0)
  Issue-0081 [DONE · 对话回复去机械化：移除 [RAG/Tool Answer] 正文标签与公文套话]
      └──► Issue-0082 [DONE · 多轮意图偏移防混淆、禁止无关并行拼接与角色/库存反幻觉]
               └──► Issue-0083 [DONE · 多轮工单草稿智能提炼、复合诉求拆单与 HITL 暂停确认协议]

Sprint U-02 (生成式 UI 确认卡片与工单中心 SLA/通知动效 · P1 · 100% CLOSED)
      ├──► Issue-0084 [DONE · 对话内 HITL 工单确认卡片：@vue-bits/Stepper + SpotlightCard]
      └──► Issue-0085 [DONE · 工单中心 SLA 倒计时(Counter/CometDial)、流转 Stepper 与 Sidebar BellToggle/SwipeToast]

Sprint U-03 (工单去噪、WebGL 登录注册、转单流转与 TTFT/ThoughtLine 重构 · P0/P1 · IN PROGRESS 4/5 DONE)
      ├──► Issue-0086 [DONE · 工单中心去黑话/信息降噪与撤回主体纠偏 (APPROVED 100/100)]
      ├──► Issue-0087 [DONE · WebGL 流体登录/注册一体化页面复现与 RBAC 安全注册闭环 (APPROVED 95/100)]
      ├──► Issue-0088 [DONE · 工单转移流转闭环：支持跨类型(如借用转报修)/跨部门转派与时限重算 (APPROVED 100/100)]
      ├──► Issue-0089 [DONE · 全链路 TTFT 降耗(Redis 快速失败熔断/握手提前/非思考强制)与零卡顿流式输出重构 (APPROVED 100/100)]
      └──► Issue-0090 [TODO · ThoughtLine 思考流组件重构：纯 JS 规范化、Tailwind v3 动效修复、双主题适配与极简文案]
```

### 3.1 Sprint U-01：对话体验自然化、多轮纠偏与工单 HITL 协议（P0）

| Issue | 优先级 | 核心目标 | 具体改动位置 | 具体改动趋势与验收口径 | 状态 |
| :--- | :---: | :--- | :--- | :--- | :---: |
| **Issue-0081** | `P0` | **回复去机械化与自然对话体表达重构** | `backend/core/context_window.py`, `backend/graph/nodes/generate_node.py`, `backend/core/llm.py`, `backend/api/v1/chat_ws.py`, `backend/tests/unit/{test_rag_pipeline_and_streaming,test_hard_refusal_and_citations,test_context_window,test_graph_topology,test_tools,test_cognitive_router,test_parent_child_retrieval,test_admin_config_rbac,test_hyde_and_policy_coverage,test_websocket,test_graph}.py` | ① 重写 `STATIC_GENERATE_*_SYSTEM_PROMPT` 与兜底合成模板：彻底去除首行 `[RAG Answer]:`/`[Tool Answer]:`、末尾 `【依据制度】` 以及“根据…… / 执行结果汇报 / 系统操作记录”等机械套话，改为自然简洁的同事口吻直接作答（制度来源继续由结构化 `sources` 下发前端渲染）；② `generate_node.py` 将回答类型迁入 `metadata["answer_kind"]`，停止向正文强拼协议前缀，`chat_ws.py` 新增 `StreamingAnswerTagFilter` 串联于 `StreamingSanitizer(window_size=32)` 前兼容清理偶发模型自发前缀；③ 工具/工单落库后的文字回执精简为 1~2 句人话结论并引导前往工单中心，不再在气泡倾倒内部编号、优先级与 SLA 明细（全仓 `560 passed, 0 failed`，`APPROVED 100/100`）。 | `[DONE]` |
| **Issue-0082** | `P0` | **多轮意图偏移防混淆与角色/库存反幻觉加固** | `backend/graph/nodes/{router_node,retrieve_node,agent_node,generate_node}.py`, `backend/rag/query_rewriter.py`, `backend/core/context_window.py`, `backend/tests/unit/{test_topic_drift_regression,test_cognitive_router,test_contextual_query_rewriter,test_intent_routing_matrix}.py` | ① `router_node.py` 新增症状型硬件故障识别（纯报障不调检索/库存直接 `chat`）、修复/省略借用路由至 `create_ticket`、同域/跨场景偏移标记 (`topic_drift_detected`/`drift_reason`)、每轮重置 `context=[]` 与陈旧元数据及 checkpointer 完成态防污染（保留 `override_intent="generate"`）；② `query_rewriter.py` 与 `retrieve_node.py` 增加同域子场景漂移与假设 framing 隔离、`RewrittenQuery.topic_drift_detected`、`arewrite(..., topic_drift=...)` 历史剪枝与锚点防污染，同时保留合法椭圆追问；③ `context_window.py`、`generate_node.py` 与 `agent_node.py` 落地 `format_requester_profile_section()` 与 `filter_history_for_turn()`，严守登录态身份不可变、禁止单意图工具/Agent 拼接无关制度 `context`，未调 `query_inventory` 时注入 `[实时库存状态]` 禁幻觉守卫；④ 新增 `test_topic_drift_regression.py` 并扩充 3 个路由/改写单测（定向 `96 passed, 0 failed`，全仓 `574 passed, 0 failed`，`APPROVED 100/100`）。 | `[DONE]` |
| **Issue-0083** | `P0` | **多轮工单草稿智能提炼、复合拆单与 HITL 确认协议** | `backend/tools/slot_extractor.py`, `backend/tools/impl/ticket_tools.py`, `backend/graph/{state,workflow}.py`, `backend/graph/nodes/{tool_node,approval_node,agent_node}.py`, `backend/api/v1/{tickets,chat_ws}.py`, `backend/tests/unit/{test_slot_extractor,test_ticket_closed_loop,test_approval_flow,test_ticket_draft_confirm}.py` | ① 新增非思考 LLM **多轮工单草稿提炼器**（`adistill_ticket_drafts` / `local_fallback` 结合过滤后近轮上下文生成语义完整标题、结构化描述、目标部门、类型与优先级，杜绝“借用一台”式截断与照搬 query，并支持“借显示器 + 修工位网络”复合拆单，`slot_extractor.py` 维持 `530 <= 550` 行）；② 独立 `ticket_confirm_node` 接入 LangGraph `interrupt()` HITL 暂停机制，经 WebSocket 下发 `ticket_draft_confirm` 结构化事件（含 `drafts[]`、`editable_fields`、`sla_metadata` 及部门/类型/优先级选项），确认前 0 写入 MySQL；③ 新增 `POST /api/v1/tickets/confirm`（支持 `confirm`/`edit`/`cancel`、`400`/`401`/`403`/`404` 校验与 `Command(resume=...)`）及 WS `ticket_created` 实时通知事件（定向 `136 passed`，全仓 `581 passed, 0 failed`，`APPROVED 100/100`）。 | `[DONE]` |

### 3.2 Sprint U-02：对话内确认卡片与工单中心 SLA / 通知动效升级（P1）

| Issue | 优先级 | 核心目标 | 具体改动位置 | 具体改动趋势与验收口径 | 状态 |
| :--- | :---: | :--- | :--- | :--- | :---: |
| **Issue-0084** | `P1` | **对话内工单 HITL 确认卡片 (`Stepper` + `SpotlightCard`)** | `frontend/src/components/ui/{SpotlightCard,Stepper}.vue`（`@vue-bits` MCP 引入）, `frontend/src/api/tickets.js`, `frontend/src/components/chat/TicketDraftCard.vue`(新增), `frontend/src/components/chat/{MessageItem,ChatContainer}.vue`, `frontend/src/composables/useChatStream.js`, `frontend/src/stores/chatStore.js` | ① 引入 `@vue-bits/SpotlightCard` 与 `@vue-bits/Stepper` 并规范化为纯 JS Vue 3.4（`ref(null)` 替代 `useTemplateRef`，保留 `export const Step` 与动态步数夹紧），适配暖白/曜黑双主题语义令牌并新建 `confirmTicketDrafts` REST 客户端；② 升级 `useChatStream.js` 与 `chatStore.js` 打通 `ticket_draft_confirm` 流锁释放、`ticket_created` 跨会话隔离与按 `ticket_id` 幂等合并及 `sessionTicketDrafts` 切会话恢复；③ 落地 `TicketDraftCard.vue`（单单行内/弹窗编辑 + 多单 `Stepper` 逐张核对/移除/批量提交 + 提交后收敛只读回执隐藏内部标识与 `/tickets` 直达按钮），实测 `vite build` `7,931 modules` (`0` errors, `7.74s`)、`verify_frontend_dejargon.py` (`56` files, `0` violations, `0` emojis)、定向 `7 passed` / 全仓 `581 passed, 0 failed`，`APPROVED 100/100`。 | `[DONE]` |
| **Issue-0085** | `P1` | **工单中心 SLA 倒计时、流转 `Stepper` 与侧栏 `BellToggle` 通知动效** | `backend/core/departments.py`, `backend/api/v1/tickets.py`, `backend/adapters/mock_impl.py`, `backend/tests/unit/test_ticket_closed_loop.py`, `frontend/src/components/ui/{Counter,CometDial,BellToggle,SwipeToast,SwipeRow}.vue`, `frontend/src/stores/{preferencesStore,ticketStore}.js`, `frontend/src/composables/useChatStream.js`, `frontend/src/components/layout/{Sidebar,MobileDrawer}.vue`, `frontend/src/views/TicketCenterView.vue`, `frontend/src/App.vue` | ① 后端新增 `TICKET_SLA_DURATIONS` 与 `compute_ticket_sla_fields()`，在 `_serialize_ticket` 与 `MockOAAdapter.create_ticket` 统一返回 UTC `Z` `sla_response_deadline` / `sla_resolve_deadline` / `sla_server_now` 与 `sla_total_seconds` / `sla_stage` / `sla_is_overdue`（零 ORM 变更、无 8h 时区偏移）；② 引入 5 个 `@vue-bits` 纯 JS Vue 3.4 组件适配双主题与无障碍，在 `TicketCenterView.vue` 落地共享 1s 定时器对齐的 `<Counter>` 倒计时、只读 `<CometDial :readonly="true">` SLA 进度环、终态收起及 `@vue-bits/Stepper`（`indicator`）全流转与免审批视图，支持 `?ticket_id=` 跳转定位核销；③ 打通 `preferencesStore.ticketNotifyPublic` 持久化、`Sidebar`/`MobileDrawer` 防冒泡 `<BellToggle>` 与未读角标、`ticketStore` 静默基线增量比对与 `App.vue` 公开态 `SwipeToast` + `SwipeRow` 左滑已读动效（定向 `45 passed`、全仓 `601 passed, 0 failed`、`ruff` 0 errors、`mypy` 修改文件 0 errors、`vite build` `7,937` modules / `0` errors / `8.38s`、`verify_frontend_dejargon.py` `61` files `0` violations / `0` emojis、`APPROVED 95/100`，Sprint U-02 100% 闭环）。 | `[DONE]` |

### 3.3 Sprint U-03：工单去噪与转单流转、全链路 TTFT/流式提速与思考流重构（P0 / P1）

> **实测根因定位（2026-12-14）**：① 工单中心卡片仍残留 `SLA`、`归口`、`全链路审计时间线`、`发送 P1 紧急邮件通报运维经理`、英文角色名（`employee`/`manager`/`admin`）及冗余的 `审核意见 · 张伟` / `处理结果 · 周明辉` / `待部门审核 -> 已审核通过` / `SLA 计时已收起` 重复块，且主管撤回时错误硬编码为“已由申请人撤回”；② 工单状态机缺少 `transfer` 转移能力，员工申请“先借用再报修”遇到二次更换无库存时被迫撤回取消、无法无缝转故障报修；③ 首步意图识别弹出前耗时近 10s 的主因是 `backend/core/redis.py` 连接池无 `socket_connect_timeout` / 无熔断且默认 `localhost`（Windows IPv6/IPv4 双重退避），叠加 `chat_ws.py` 握手前重复 `_get_graph_state()` 与 `router_node.py` 跳过高置信 0ms 短路；40–60 字区间卡顿后一次性吐出剩余文本的主因是 `StreamingSanitizer(window_size=32)` 无条件常驻扣留尾部 32 字（叠加行首前瞻达 40–50 字），且 `ResilientChatModel._astream` 的 `cache.aset()` 与 LangGraph `checkpointer.aput()` 阻塞在 `sanitizer.flush()` 之前；④ `ThoughtLine.vue` 沿用 Tailwind v4 语法（`starting:*`、尾置 `!`、`opacity-55`）在项目 `tailwindcss@^3.4.1` 下不生效且缺失 `--tl-done`/`--tl-timer` 定义，叠加未适配双主题语义令牌与 `chat_ws.py` 冗长技术步骤文案，导致“毫无动效、文字繁杂、复用不整洁”。

| Issue | 优先级 | 核心目标 | 具体改动位置 | 具体改动趋势与验收口径 | 状态 |
| :--- | :---: | :--- | :--- | :--- | :---: |
| **Issue-0086** | `P0` | **工单中心全面去黑话、信息降噪与撤回主体纠偏** | `frontend/src/views/TicketCenterView.vue`, `frontend/src/stores/ticketStore.js`, `frontend/src/components/chat/TicketDraftCard.vue`, `backend/core/departments.py`, `backend/api/v1/tickets.py`, `backend/tools/impl/ticket_tools.py`, `scripts/verify_frontend_dejargon.py`, `backend/tests/unit/test_ticket_closed_loop.py` | ① 全面清除用户可见黑话：将所有 `SLA` / `SLA 计时已终止` / `SLA 计时已收起` / `SLA：< 15 分钟 / < 2 小时` 改写为自然时限表达（`响应倒计时` / `处理倒计时` / `预计响应 ... · 处理时限 ...` / `已按时完成`），移除 `归口`（`build_initial_workflow_logs()`、`403` 越权提示、`_TICKET_CLARIFICATION_QUESTION` 及 `formatLogComment()` 历史兼容）、`全链路审计时间线`（改称 `流转记录`）、`ticket.action_taken`、裸露英文角色名（映射 `员工`/`主管`/`管理员`/`系统`）与 `ticketStore.js` `售后SLA处置`；② 精简卡片结构：撤除重复 `审核意见`/`处理结果` 双栏、`SLA 计时已收起` 横幅与 `from_status -> to_status` 箭头，保留进行中 `<Counter>`+`<CometDial>`、`<Stepper>`、元数据行与按需展开极简流转记录；③ 修复撤回/驳回主体归属：后端 `_resolve_action_default_comment()` 与前端 `getLatestWorkflowLog()` / `resolveLogActorLabel()` 动态呈现实际操作人（`已由{actor}取消` / `已由{actor}驳回` 及无操作人兜底）；④ 扩展 `verify_frontend_dejargon.py` 并通过全量验证（定向 `98 passed`、全仓 `605 passed, 0 failed`、`ruff` 0 errors、`mypy` 修改 5 文件 0 errors、`vite build` `7,937 modules` / `0 errors` / `9.02s`、`verify_frontend_dejargon.py` `61 files` / `0 violations` / `0 emojis`、`@vue/compiler-sfc` OK、`TestClient /api/v1/health` `[200, 200, 200]`、`APPROVED 100/100`）。 | `[DONE]` |
| **Issue-0087** | `P1` | **WebGL 流体登录/注册一体化页面复现与 RBAC 安全注册闭环** | `backend/api/v1/auth.py`, `backend/core/rbac.py`, `backend/tests/unit/test_auth_role_isolation.py`, `frontend/package.json`, `frontend/package-lock.json`, `frontend/index.html`, `frontend/src/components/ui/{DarkVeil,DecryptedText}.vue`, `frontend/src/stores/authStore.js`, `frontend/src/views/LoginView.vue` | ① 前端安装 `ogl@^1.0.11` 并引入 `Poppins` 字体，新建纯 JS Vue 3.4 组件 `DarkVeil.vue`（4 层 CPPN 神经网络 WebGL 着色器、uniform 监听、`prefers-reduced-motion` 单帧静态渲染与 `WEBGL_lose_context` 销毁释放）与 `DecryptedText.vue`（`ref(null)` 替代 `useTemplateRef`、`IntersectionObserver`、三方向顺序揭晓、`sr-only` 无障碍层与定时器清理）；② 重构 `LoginView.vue` 为 `#06060f` 流体底色 + 径向边缘羽化玻璃拟态双栏卡片（左栏企业 AI 矢量 Logo 与三语错峰 `<DecryptedText>` 标语；右栏胶囊表单、`<transition name="fade-slide">` 确认密码、`Loader2` 提交态、内联提示条替代 `ElMessage`、底部可折叠 9 账号无密码快捷体验弹窗与右上角主题切换），并在 `authStore.js` 新增 `register()`（严守注册不写 `token`/不改登录态）；③ 后端在 `auth.py` 新增 `POST /api/v1/auth/register`（校验用户名 `3..64` 位 `[A-Za-z0-9_.-]+` 与密码 `6..128` 位且 `<= 72` UTF-8 字节、`seed_demo_users` 占位保护、`IntegrityError` 409 拦截、bcrypt 加密入库 MySQL `users` 表并服务端锁定 `role="employee"` 且不回传 JWT/密码），同步收紧 `rbac.py` `_query_demo_identities()` 与 `switch_demo_role()` 仅限 `DEMO_ACCOUNT_ORDER` 9 演示账号；④ 通过全量门禁（定向 `11 passed`、全仓 `608 passed, 0 failed`、`ruff` 0 errors、`mypy` 修改 3 文件 0 errors、`vite build` `8,005 modules` / `0 errors` / `10.17s`、`verify_frontend_dejargon.py` `63 files` / `0 violations` / `0 emojis`、`@vue/compiler-sfc` 3 SFCs OK、`3x /api/v1/health` `[200, 200, 200]`、OpenAPI `45 paths` `IN_SYNC=True`、`APPROVED 95/100`）。 | `[DONE]` |
| **Issue-0088** | `P1` | **工单转移流转闭环（跨类型/跨部门无缝转单，如借用转报修）** | `backend/api/v1/tickets.py`, `backend/core/departments.py`, `frontend/src/api/tickets.js`, `frontend/src/stores/ticketStore.js`, `frontend/src/views/TicketCenterView.vue`, `backend/tests/unit/test_ticket_closed_loop.py` | ① `departments.py` 新增严格校验 `validate_department_code`/`validate_ticket_type_code`/`validate_priority_code`、`extract_latest_transfer_at()`、`resolve_ticket_transfer_fields()`，并扩展 `compute_ticket_sla_fields(..., sla_anchor_at=None)` 零 ORM 迁移重置转单倒计时基准同时完整保留原 `created_at` 与 8 键 UTC `Z` 契约；② `tickets.py` 在 `VALID_TICKET_ACTIONS` 与 `TRANSITION_TABLE` 5 个非终态新增 `transfer` 并拦截 4 终态（`400`），扩展 `TicketActionPayload` 支持 `target_ticket_type`/`target_department`/`target_priority`，新增 `_is_assignee_for_ticket` 放行当前处理人/当前主管/管理员/本人申请人（无关主管与其他员工返回 `403`），清理旧指派/审批/解决残留字段并写入零黑话结构化 `transfer` `workflow_logs` 与 `last_transferred_at`；③ 前端 `tickets.js` 新增 `executeTicketAction`/`transferTicket`，`ticketStore.js` 引入 `mutationSeq` 竞态锁、自触发去重及扩展快照指纹（`department`/`ticket_type`/`transfer_count`/`latest_transfer_ts`）以感知跨部门转入与同状态转单，`TicketCenterView.vue` 新增「转移工单」按钮与 `<teleport to="body">` 弹窗（类型/部门联动+手动跨部门调整、可选优先级、必填原因、自然语言流转预览、实时刷新 `<Stepper>`/`<Counter>`/`<CometDial>`/时间线路由胶囊与离队提示）；④ 全量门禁通过（定向 `46 passed`、全仓 `612 passed, 0 failed`、`ruff` 0 errors、`mypy` 修改 3 文件 0 errors、`vite build` `8,005` modules / `0` errors / `8.94s`、`verify_frontend_dejargon.py` `63 files` / `0 violations` / `0 emojis`、`@vue/compiler-sfc` OK、`3x /api/v1/health` `[200, 200, 200]`、OpenAPI `45 paths` `IN_SYNC=True`、`APPROVED 100/100`）。 | `[DONE]` |
| **Issue-0089** | `P0` | **全链路 TTFT 降耗与零卡顿流畅流式输出重构** | `backend/core/{redis,llm}.py`, `backend/graph/checkpointer.py`, `backend/main.py`, `backend/core/guardrails/output_sanitizer.py`, `backend/api/v1/chat_ws.py`, `backend/graph/nodes/router_node.py`, `frontend/src/composables/useChatStream.js`, `frontend/src/components/chat/MessageItem.vue`, `backend/tests/unit/{test_checkpoint_persistence,test_llm_infra,test_guardrails,test_websocket,test_rag_pipeline_and_streaming,test_cognitive_router,test_llm_first_cognitive_rag,test_colloquial_retrieval_recall}.py` | ① **Redis 快速失败与 30s 熔断**：`redis.py` 将 `localhost` 规范为 `127.0.0.1`，配置 `0.5s`/`0.8s` 超时与线程安全 30s 熔断冷却（`check_redis_health()` 熔断期 0ms 返回 `False`、到期自动探测恢复），`checkpointer.py` 与 `llm.py`（`SemanticPromptCache.schedule_aset()`）将 Redis L1 与缓存写入移出流式尾帧阻塞路径（配合 `_scope_gen` 防竞态与 `main.py` `lifespan` 任务回收），消除无 Redis 下 6–12s 首屏阻塞与尾帧停顿；② **前置握手提速、0ms 制度短路与非思考强制**：`chat_ws.py` 在校验/归属检查后立即下发 `start` 帧并改用 `_has_existing_thread_checkpoint()` 消除流前重复 `_get_graph_state()`；`router_node.py` 恢复高置信制度问询 Tier 1B 0ms 快速短路（完整守住 `Issue-0082` 漂移与症状直聊契约）；`llm.py` 为 OpenAI 兼容通道补充 `extra_body={"enable_thinking": False}`；③ **按需脱敏前瞻与前端 rAF/64ms 平滑渲染**：重构 `StreamingSanitizer` 为按需前瞻模式（普通文本 0 字符滞留即时透传，仅命中 PII/密钥候选前缀启用最长 32 字符前瞻并覆盖 `>32` 字符超长密钥跨边界零泄露），`on_chain_end("generate")` 即刻 `flush()`；前端 `useChatStream.js` 接入 `requestAnimationFrame` 批处理队列并在所有终态/切会话/卸载路径同步排空取消，`MessageItem.vue` 落地 `64ms` 前后缘 Markdown 渲染节流（首字 0ms、终态同步完整渲染）；④ 全量门禁通过（`ruff` `0` errors、`mypy` 修改 7 `.py` 文件 `0` errors、全仓 `pytest` `624 passed, 0 failed`、`vite build` `8,005` modules / `0` errors / `8.82s`、`@vue/compiler-sfc` `MessageItem.vue` OK、`verify_frontend_dejargon.py` `63 files` / `0 violations / 0 emojis`、`3x /api/v1/health` `[200, 200, 200]`、OpenAPI `45 paths` `IN_SYNC=True`、Qdrant `82 pts` `healthy`、Evaluator `RECOMMEND_DEPLOY 96.58/100`、`APPROVED 100/100` Post-Fix-Cycle-2）。 | `[DONE]` |
| **Issue-0090** | `P1` | **`ThoughtLine` 思考流组件纯 JS/动效/双主题重构与极简文案** | `frontend/src/components/ui/ThoughtLine.vue`, `frontend/src/components/chat/ThoughtBadge.vue`, `frontend/src/components/chat/MessageItem.vue`, `frontend/src/composables/useChatStream.js`, `backend/api/v1/chat_ws.py`, `backend/tests/unit/test_websocket.py` | ① **纯 JS 规范化与 Tailwind v3 动效修复**：将 `ThoughtLine.vue` 重写为纯 JS Vue 3.4 组件，移除不兼容的 Tailwind v4 语法（`starting:*`、尾置 `!`、`opacity-55`），补全 `--tl-done`/`--tl-timer` 定义，采用 `<TransitionGroup>` + 标准 CSS `@keyframes` 落地脉冲呼吸点、流光文字（shimmer）、步骤逐条上浮淡入、完成态平滑模糊收敛（blur-settle）与手风琴丝滑展开/收起，并完整尊重 `prefers-reduced-motion`；② **双主题精致适配与复用整洁**：接入暖白/曜黑双主题语义令牌（`bg-bg-surface`/`border-border-subtle`/`text-text-secondary`/`text-text-main`），支持 `sparkle`/`dot` 图标、动态阶段标题与计时器平滑对齐，`MessageItem.vue` 在普通对话结束时保留收起态思考条避免卸载跳动；③ **步骤文案极简化**：将 `chat_ws.py` 与 `useChatStream.js` 中“意图理解与业务范畴分析”“语义重排并匹配核心条款 (置信度: 0.9231)”等技术长句精炼为 4~8 字自然短语（如 `理解问题`、`查阅制度`、`参考《xxx》`、`查询数据`、`整理工单`、`组织回复`），彻底清除裸浮点置信度与检索术语，通过 `vite build` 与 `verify_frontend_dejargon.py` 0 违规门禁。 | `[TODO]` |

---

## 4. 暂缓搁置与明确剔除摘要

> 完整搁置原因、代码锚点与重启触发条件见独立台账：[docs/DEFERRED_MODULES.md](file:///g:/LLM_Learning/product/docs/DEFERRED_MODULES.md)。

| 类别 | 模块项 | 处置状态 |
| :--- | :--- | :---: |
| **本轮搁置（原 P1 #6）** | MCP 协议独立 Server 解耦（`DF-01`）；Dify / n8n / 企微 Webhook 外部工作流真实联动（`DF-02`） | `⏸️ DEFERRED` |
| **历史前端搁置** | 外部工作流编排页 `/workflows`（`DF-03`）；DPO 标注工作台 `/eval` `/feedback`（`DF-04`） | `⏸️ DEFERRED` |
| **P2 剥离远期项** | 真 Neo4j GraphRAG（`DF-05`）；真 LLM Multi-Agent Swarm（`DF-06`）；K8s 金丝雀/容灾控制器（`DF-07`） | `⏸️ DEFERRED` |
| **永久剔除** | 4 级安全密级前端切换与密级演示（`EX-01`） | `❌ EXCLUDED` |
