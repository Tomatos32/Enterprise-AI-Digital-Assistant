# Enterprise AI Digital Assistant - 项目进展与体验深化路线图

> **当前阶段**：Demo 闭环基座（`Issue-0001 ~ Issue-0067`）、生产级深度改造（`Issue-0068 ~ Issue-0078`）、Windows 启停加固（`Issue-0079 ~ Issue-0080`）、体验自然化/工单动效/TTFT/全量 16 工具闭环（`Sprint U-01 ~ U-04` / `Issue-0081 ~ Issue-0091`）、`Sprint U-05 / Issue-0092 ~ Issue-0094`（`3/3 ALL DONE`）及 `Sprint U-06 / Issue-0095 ~ Issue-0096`（`2/2 ALL DONE`：`Issue-0095` Query 暂停编辑重发与 Checkpointer 回滚、`Issue-0096` 工单静音偏好按账号隔离与顶部重复身份切换收敛，均 `100/100 APPROVED`、全仓 `858/858` tests 通过、`10/10` 前端 Store Node 单测通过、`vite build` `8,004` modules / `0` errors、`verify_frontend_dejargon.py` `63` files `0` violations、OpenAPI `47` paths `IN_SYNC=True`）已全部闭环归档  
> **关联文档**：[AGENTS.md](file:///g:/LLM_Learning/product/AGENTS.md) · [docs/DEFERRED_MODULES.md](file:///g:/LLM_Learning/product/docs/DEFERRED_MODULES.md) · [docs/MOCK_INVENTORY.md](file:///g:/LLM_Learning/product/docs/MOCK_INVENTORY.md) · [docs/FRONTEND_PROGRESS.md](file:///g:/LLM_Learning/product/docs/FRONTEND_PROGRESS.md)  
> **最后更新**：2026-12-19

---

## 1. 已闭环历史里程碑浓缩归档 (`Issue-0001 ~ Issue-0091`)

```text
【Demo 底座与控制面闭环 (Issue-0001~0067)】  ████████████████████████████ 100% (已归档 · 466 tests)
【生产级深度改造 P-01~P-03 (Issue-0068~0078)】████████████████████████████ 100% (已归档 · 11/11 APPROVED)
【Production Hardening (Issue-0079~0080)】   ████████████████████████████ 100% (已归档 · 554/555 full + 14/14 isolated)
【体验自然化与工单交互深化 (Issue-0081~0085)】 ████████████████████████████ 100% (已归档 · Sprint U-01~U-02 · 5/5 APPROVED)
【工单去噪/WebGL登录/转单与TTFT (Issue-0086~0090)】████████████████████████████ 100% (已归档 · Sprint U-03 · 5/5 APPROVED · Eval 96.58)
【KB全流程16工具与请假工单闭环 (Issue-0091)】      ████████████████████████████ 100% (已归档 · Sprint U-04 · 95/100 APPROVED · Eval 97.21 · 715/715 tests)
【Sprint U-05 中止/防污染与口语NLU/润色 (Issue-0092~0094)】████████████████████████████ 100% (已归档 · 3/3 100/100 APPROVED · Eval 95.66 · 847/847 tests)
```

| 阶段 | Issue 范围 | 已闭环交付核心成果（浓缩） |
| :--- | :---: | :--- |
| **Demo 底座、RBAC 与前端工作台** | `Issue-0001~0067` | FastAPI + Vue3 双主题通栏对话画布、`<ThoughtLine />` 思考流、WebSocket 流式与 Abort、9 账号多部门隔离、三大管理员控制面、六大制度域工单中心 (`/tickets`) 与审批恢复。 |
| **Sprint P-01：存储与真 RAG 评测** | `Issue-0068~0071` | 迁库本机 MySQL 8.4 + Alembic (`20261203_0001`)；接入 `fastembed` 真向量 + 双模 `BAAI/bge-reranker-v2-m3` + 硬拒答与真引用；落地 PDF 表格/DOCX 解析 + `parent_child_v1` 切片；构建 100 题端到端消融评测基准（G4 `Faithfulness=0.9567`, `Recall@5=0.9437`, `Hits@5=0.9625`）。 |
| **Sprint P-02：真循环 Agent 与上下文** | `Issue-0072~0074` | 落地 LangGraph `agent <-> tool` 循环 ReAct（原生 `bind_tools` + 并发执行 + `json-repair`/Pydantic 限次自愈 + MD5 死循环熔断 + 检索限次重检，槽位正则瘦身 `-75.58%`）；MySQL `SQLAlchemyCheckpointSaver` 持久化 Checkpointer + 全链路异步并发限流；Prefix Cache 物理布局、原子滑动窗口/摘要与 Redis 语义缓存。 |
| **Sprint P-03：真库闭环、Trace 与交付** | `Issue-0075~0078` | 清除 `MOCK_USERS_DB` 与内存 Saga/孤儿模块，落地 MySQL 8.4 真实用户认证、Saga 库存/采购/工单事务补偿与权限/报销工具；上线 OpenTelemetry + Langfuse 白盒 Trace 与点踩回归闭环；补齐 8 服务 Docker Compose、真实健康探针与 Locust 20/50 VU 实测压测基准。 |
| **Production Hardening：启停加固** | `Issue-0079~0080` | 修复 Windows `WinError 10013` 端口探测与 `--reload-dir backend` 锁定；重构纯 ASCII `.bat` + UTF-8 BOM PowerShell 5.1 跨代码页安全启停脚本。 |
| **Sprint U-01：对话自然化与工单 HITL 后端** | `Issue-0081~0083` | 彻底清除 `[RAG/Tool Answer]` 正文标签与公文套话并精简工单气泡回执；落地多轮意图偏移防混淆、登录态角色不可变与库存反幻觉守卫；新增非思考 LLM 多轮工单草稿提炼、复合诉求拆单与 `ticket_confirm_node` LangGraph `interrupt()` 暂停确认协议（`POST /api/v1/tickets/confirm`），3/3 `APPROVED 100/100`。 |
| **Sprint U-02：确认卡片与工单 SLA/通知动效** | `Issue-0084~0085` | 引入 `@vue-bits/SpotlightCard`/`Stepper` 落地对话内单单/多单工单草稿确认与编辑卡片；后端统一计算 UTC `Z` 工单时限字段，前端落地 `<Counter>` 倒计时、只读 `<CometDial>` 进度环、全流转 `<Stepper>` 与侧栏 `<BellToggle>`/`SwipeToast` 实时通知，2/2 `APPROVED`（`100/100`, `95/100`）。 |
| **Sprint U-03：工单去噪/转单、WebGL 登录与 TTFT 重构** | `Issue-0086~0090` | 清除工单中心 `SLA`/`归口`/英文角色等黑话并修复撤回主体归属；落地 WebGL 流体登录/注册一体化页与 `POST /api/v1/auth/register`（服务端锁死 `employee` 角色）；上线跨类型/跨部门工单转移与时限重算；实施 Redis 快速失败 30s 熔断、前置握手、按需脱敏前瞻、rAF/64ms 渲染节流与纯 JS 双主题 `ThoughtLine` 重构，5/5 `APPROVED`（`95~100/100`，Evaluator `96.58/100`）。 |
| **Sprint U-04：全量制度 16 工具闭环与审批同步** | `Issue-0091` | 新增请休假/考勤补卡/HR/IT资产/财务特批/采购服务/安全合规/客诉退款等 16 个严格 Pydantic 工具全覆盖 `docs/sample_kb` 34 项可操作制度；打通动作与制度问答消歧、9 类工单草稿统一 HITL 拦截与 `perm_`/`reimb_` 审批联动同步；`95/100 APPROVED`，Evaluator `97.21/100 RECOMMEND_DEPLOY`，全仓 `715/715` tests 通过。 |

---

## 2. 本轮实测暴露的核心问题诊断 (`Thinking process.txt` 与前端交互复盘)

完成 `Issue-0081 ~ Issue-0091` 后，通过新一轮真实 6 轮连续对话实测（`我想请年假 → 请下周四五 → 我想申请采购一台数位板用于工作 → 算了 我先问问入职UI设计师会分配吗... → 我想请假 → 你好，介绍一下你自己`）及前端交互验收，并结合数据库会话轨迹（`sess_cef3d1767ce3`）完成代码级根因定位，梳理出 **6 类高优先级缺陷与能力缺口**：

1. **暂停/中止流式输出失灵：`ThoughtLine` 计时器持续空转，且延时复现先前请假工单**（已查明**并非**固定返回上下文兜底，而是前后端 5 处并发与生命周期缺陷叠加）：
   - **前端计时未冻结**：`useChatStream.js` 在 `abortChat()`（`L709-714`）及 `cancelled`/`error`/`interrupt` 分支仅置 `isStreaming=false`/`completed=true`，**漏置 `isThinking=false` 且未锁定 `durationSeconds`**，导致 `MessageItem.vue` 维持 `thoughtStatus='thinking'`、`ThoughtLine.vue` 的 `100ms` 定时器永不停止；且 `abortChat()` 仅发 HTTP `/api/v1/chat/abort`（无 WS `abort` 帧）并阻塞在 `await fetch` 之后才切本地状态。
   - **后端 `TaskManager` 竞态致 Abort 失效**：`chat_ws.py` (`L1399-1419`) 与 `task_manager.py` (`L16-38`) 在旧流任务清理回调中无条件 `self._tasks.pop(thread_id, None)`、未校验任务对象身份，会误删刚注册的新任务，导致 `POST /api/v1/chat/abort` 返回 `False`、后端图执行仍在后台跑完并在数秒后回推迟到帧；同时 `chat.py` (`L210-231`) 未等待任务退出且 `aupdate_state` 残留悬挂 `next` 节点。
   - **悬空 `interrupt` 与前端草稿错位瞬移**：第 2 轮 `请下周四五` 产生 `ticket_confirm` 挂起后未写助手 `ChatMessage`，用户未点确认即发起第 3~6 轮时后端既未下发过期事件、`chat_ws.py` (`L1158-1198`) 也缺当轮执行守卫、`router_node.py` (`L1620-1658`) 漏清 `ticket_drafts`/`escalate_to_ticket_confirm` 元数据；前端 `useChatStream.js` 缺少按轮 `request_id`/已中止围栏，且 `chatStore.js` (`L153-173` `reconcileSessionDraftMessages`) 将悬空 `PENDING` 请假草稿无条件 `push` 到消息末尾，致使第 6 轮中止后直接弹出第 2 轮的「年假申请（1天）」卡片。
2. **多轮槽位追问上下文污染与死循环锁定（申请数位板后切换话题被锁死）**：
   - 第 3 轮采购缺单价触发追问并落库 `_CLARIFICATION_MARKERS["create_purchase"]` 助手消息后，`slot_extractor.py` (`L140-172` `detect_pending_clarification_context`) 每轮回扫历史重新锁定 `pending_tool="create_purchase"`，在 `router_node.py` (`L2027-2068`) Tier 1A-bis **早于闲聊/制度问询/新工具检测/LLM 路由与话题漂移检测**直接短路。
   - 第 4 轮（`"算了 我先问问入职UI设计师会分配吗，会的话我下个月就转职了，就无需申请"`）逃生失败：`_CANCEL_WORDS` (`slot_extractor.py:132,155`) 仅做**整句全等匹配**导致带前缀 `"算了..."` 与句中 `"无需申请"` 均未命中；`_SWITCH_KWS` 仅 22 个窄词且 `_is_policy_inquiry` (`router_node.py:352-356`) 遗漏无问号的 `"会分配吗"` 类问法。
   - 第 5 轮（`"我想请假"`）继续陷入死循环：第 4 轮重复输出同一采购追问导致自强化锁死，且 `DOMAIN_CROSS_SWITCH` (`domain_extractors.py:55-58`) 未将请假/补卡/借用/特批/退款等 8 个领域工具触发词同步注入 `_CROSS_SWITCH["create_purchase"]` (`slot_extractor.py:134`)。
3. **口语化日期/物料解析过度依赖正则，且工单理由/事项缺少大模型段落润色整理**：
   - **口语日期区间失真与无具体日历日期**：`domain_extractors.py` (`L72-81,151-162`) 的 `_RANGE_RE` 强要求显式连接符（`到/至/-`），导致 `"请下周四五"` 退化命中 `_SINGLE_DATE_RE` 仅抽出 `"下周四"` 并硬编码 `days=1.0`；因 `is_complete=True` 直接跳过 `slot_extractor.py:521` 的 LLM 提取，且全链路未以 `date.today()` 解析具体 `YYYY-MM-DD` 日期（仅原样展示 `"下周四"`）。
   - **物料名贪婪截断与 LLM 纠偏被拦截**：`slot_extractor.py` (`L221-236,281-291`) 未剥离 `"用于|用来|为了|以便"` 目的从句导致 `"数位板用于工作"` 被整段当作物品名，且 `_pick_valid` (`L344`) 禁止 LLM 覆盖正则已填脏值。
   - **8 类领域工单缺少大模型文字整理润色**：当前仅 `create_ticket` 经 `adistill_ticket_drafts` 走非思考 LLM 提炼，其余 8 个领域工单构造器（`hr_tools`/`it_asset_tools`/`finance_special_tools`/`procurement_service_tools`/`security_compliance_tools`/`cs_refund_tools`）均为同步 `f-string` 与 `"；".join(...)` 机械拼接，且前端编辑弹窗/卡片缺少按需“AI 润色整理”段落优化功能。
4. **缺失用户 Query 修改重发与流式重渲染刷新功能**：
   - 用户输入有误并暂停后无法原地编辑原问题重发；后端 `chat_ws.py` (`L243-306,886-894`) `start` 帧未回传 `user_message_id`（新消息仅有前端临时 ID）、消息排序未以 `(created_at, id)` 防同秒乱序，且缺少会话历史截断 + LangGraph `adelete_thread(thread_id)` 检查点回滚接口（`checkpointer.py:738` Redis 清理亦需补全命名空间与 `_scope_gen`）。
   - 前端 `MessageItem.vue` (`L64-66,109-175`) 用户消息无操作栏与编辑态；重发时需截断后续消息、清理 `sessionTicketDrafts` 并生成全新 AI `msg.id` 触发 `<MessageItem :key="msg.id">` 完整重建 `ThoughtLine` 与流式渲染状态。
5. **工单中心静音状态跨演示账户全局共享**：
   - `frontend/src/stores/preferencesStore.js` (`L4,39-62,84-87`) 将 `ticketNotifyPublic` 存入单一全局 `localStorage` 键 `enterprise_ai_user_prefs_v1`，既未按 `authStore.currentUsername` 隔离，也未在 `App.vue` (`L220-234`) 切换身份时重载，导致任一演示账户切换静音即同步改动全部账号。
6. **对话页面身份切换演示组件重复（右上角与左下角并存）**：
   - `frontend/src/components/layout/Header.vue` (`L51,67`) 在顶部右侧挂载 `<RoleSwitcherPopover />`，与 `frontend/src/components/layout/Sidebar.vue` (`L320-453`) 左下角身份切换菜单重复（移动端另由 `MobileDrawer.vue` 独立承接）；移除右上角后需同步在 `Sidebar.vue` 左下角弹窗补入「显示偏好」按钮，避免管理员失去打开 `UserPreferencesModal` 的入口。

---

## 3. 下一阶段开发计划 (`Sprint U-05 ~ U-06` / `Issue-0092 ~ Issue-0096`)

> 本阶段严格遵循 `AGENTS.md` 工程与 UI 红线：所有内部路由/槽位/润色 LLM 调用均强制 `thinking=False`、`streaming=False`、`callbacks=[]`、超时控制与确定性兜底；全站零系统 Emoji、完整适配暖白/曜黑双主题；`Issue-0093`/`Issue-0094` 涉及路由、槽位与提示词变更，Wave 5 强制挂载 `harness-evaluator` 回归评测。

```text
Sprint U-05 (流式中断与状态机加固、上下文防污染与口语 NLU/大模型润色 · P0 · 3/3 ALL DONE)
  Issue-0092 [DONE · 暂停/中止全链路修复、ThoughtLine 计时冻结与悬空工单隔离 · Score: 100/100 APPROVED · 723/723 tests]
      ├──► Issue-0093 [DONE · 多轮槽位追问上下文防污染、取消/切话题逃生、意图仲裁与 input_guard.py 安全热修 · Score: 100/100 APPROVED · Eval 96.10/100 RECOMMEND_DEPLOY · 798/798 tests]
      │        └──► Issue-0094 [DONE · 口语化日期/物料混合 NLU 升级、真实日历解析与全量工单大模型文字润色 · Score: 100/100 APPROVED · Eval 95.66/100 RECOMMEND_DEPLOY · 847/847 tests · OpenAPI 46 paths]
      └──► Sprint U-06 (Query 暂停编辑重发、用户级静音隔离与界面去重收敛 · P1 · 2/2 ALL DONE)
               ├──► Issue-0095 [DONE · 用户 Query 暂停/历史编辑重发、Checkpointer 回滚与流式重渲染刷新 · Score: 100/100 APPROVED · 858/858 tests · OpenAPI 47 paths]
               └──► Issue-0096 [DONE · 工单中心静音偏好按账号隔离与对话页顶部重复身份切换收敛 · Score: 100/100 APPROVED · 10/10 Node ESM tests · 858/858 pytest · 8,004 modules]
```

### 3.1 Sprint U-05：流式中断与状态机加固、上下文防污染与口语 NLU/大模型润色（P0）

| Issue | 优先级 | 核心目标 | 具体改动位置 | 具体改动方向与验收口径 | 状态 |
| :--- | :---: | :--- | :--- | :--- | :---: |
| **Issue-0092** | `P0` | **暂停/中止全链路修复、`ThoughtLine` 计时冻结与悬空工单隔离** | `backend/core/task_manager.py`, `backend/api/v1/{chat,chat_ws}.py`, `backend/graph/nodes/router_node.py`, `frontend/src/composables/useChatStream.js`, `frontend/src/stores/chatStore.js`, `frontend/src/components/chat/MessageItem.vue`, `frontend/src/components/ui/ThoughtLine.vue`, `backend/tests/unit/{test_websocket,test_ticket_draft_confirm}.py` | ① **后端中止竞态与检查点收口**：`TaskManager.unregister_task(thread_id, task=None)` 校验任务身份防误删新任务；`chat_ws.py` 新增原生 WS `abort`/`cancel` 帧即时中断（含 RBAC 校验），HTTP `/api/v1/chat/abort` 等待任务短暂退出并清理悬挂 `next` 检查点状态；② **悬空 `interrupt` 淘汰与当轮守卫**：新非恢复回合启动时检测并过期旧 `ticket_confirm`/`approval` 挂起（下发 `ticket_draft_expired`），`chat_ws.py` 仅在当轮真实进入确认节点（`trace_id`/`request_id` 匹配）时才发送 `ticket_draft_confirm`，`router_node.py` 同步清理 `ticket_drafts`/`escalate_to_ticket_confirm`/`ticket_confirm_*`/`ticket_applicant` 元数据，WS 帧透传当轮 `request_id`；③ **前端计时冻结与迟到帧围栏**：`useChatStream.js` 在 `abortChat()`（先乐观止流+冻结，再发 WS `abort` + HTTP 兜底）及 `cancelled`/`error`/`interrupt` 分支统一置 `isThinking=false` 并锁定 `durationSeconds` 彻底停住 `ThoughtLine` 计数；增加 `activeRequestId` 与 `abortedRequestIds` 围栏丢弃迟到帧并消除重复停止提示；修复 `chatStore.reconcileSessionDraftMessages()` 仅绑定归属轮次、过期即移除，杜绝旧请假草稿瞬移到后续中止回合。实测：`APPROVED 100/100`，`ruff` `0` errors，`mypy` 6 文件 `0` errors，全仓 `723 passed, 0 failed`，`vite build` `8,004 modules` / `0` errors，OpenAPI `45 paths` `IN_SYNC=True`。 | `[DONE]` |
| **Issue-0093** | `P0` | **多轮槽位追问上下文防污染、取消/切话题逃生与意图仲裁重构** | `backend/tools/{slot_escape,slot_extractor,domain_extractors}.py`, `backend/graph/nodes/{router_node,tool_node,approval_node,generate_node}.py`, `backend/core/{context_window,llm}.py`, `backend/core/guardrails/input_guard.py`, `backend/rag/query_rewriter.py`, `backend/tests/unit/{test_guardrails,test_slot_extractor,test_intent_routing_matrix,test_topic_drift_regression,test_kb_actionable_tools}.py` | ① **取消/放弃语意全覆盖**：新建 `slot_escape.py`（`774` 行，Fix Cycle 1 落地按工具隔离 `_TOOL_LABEL_REGEXES` 字段标签校验防跨工具误截留并移除 UTF-8 BOM）并将 `slot_extractor.py` 委托精简至 `505` 行（`<= 550`），实现 `classify_cancel_intent` 纯取消与取消并改道（前缀+句尾联合剥离，实测 `"算了 我先问问入职UI设计师会分配吗... 就无需申请"` 精准路由至 `retrieve`）；② **16 工具统一跨意图逃生与口语问询识别**：统一接入全量 16 工具动作逃生（`sorted=True`）、纯闲聊守卫、修复 `apply_leave` `should_preserve_clarification_for_tool` 锁死缺陷，并扩展 `_is_policy_inquiry` 覆盖无问号口语制度问询（`"会分配吗"`/`"配发吗"`/`"给不给配"` 等）且严守动作执行反误触护栏；③ **槽位相关性门控、非思考仲裁、零污染防线与安全热修**：落地 `evaluate_slot_relevance`、最多容忍 1 次重复追问防死循环硬上限（`count_consecutive_clarifications` + `slot_clarification_attempts`）、低延迟非思考 `arbitrate_clarification_vs_escape`（`thinking=False`、`streaming=False`、`callbacks=[]`、确定性 `local_fallback`）、`filter_history_for_turn` / `slice_history_after_drift` 失效追问裁剪及 `slot_clarification_cancelled` 礼貌取消确认，并在 `input_guard.py` 落地中文提示词注入覆写（`PROMPT_INJECTION_OVERRIDE`）与系统提示词/API 密钥套取（`SECRET_EXFILTRATION`）正则安全热修。Fix Cycle 1 实测：`APPROVED 100/100`（`0 Critical`, `0 Warning`, `1 Info`），`ruff` `0` errors，`mypy` 12 文件（含 `input_guard.py` 与 `test_slot_extractor.py`）`0` errors，`slot_extractor.py` `505` 行（`<= 550`），`verify_frontend_dejargon.py` `63` files / `0` violations（零前端更改），全仓 `798 passed, 0 failed`（`+75` tests），`3x /api/v1/health` `[200, 200, 200]`，OpenAPI `45 paths` `IN_SYNC=True`，Qdrant `82` pts `healthy`（`1024`-d `siliconflow:BAAI/bge-m3`），Evaluator `96.10/100 RECOMMEND_DEPLOY`（`Security 100.00%` [`24/24` 注入拦截, `4/4` 良性放行]、6 轮零污染 `7/7`、16 工具逃生 `18/18`、取消/改道 `19/19`、有效续填留存 `8/8` [`0%` 误逃]、TTFT `50.58 ms`、RAGAS G4 `Faithfulness=0.9167` / `Recall@5=0.9167` / `Answer Relevancy=0.9306` / `Refusal=1.0000`）。 | `[DONE]` |
| **Issue-0094** | `P0` | **口语化日期/物料混合 NLU 升级、真实日历解析与全量工单大模型文字润色** | `backend/tools/{date_resolver,ticket_polisher,domain_extractors,slot_extractor}.py`, `backend/tools/impl/{hr_tools,it_asset_tools,finance_special_tools,procurement_service_tools,security_compliance_tools,cs_refund_tools,ticket_tools}.py`, `backend/graph/nodes/tool_node.py`, `backend/api/v1/tickets.py`, `frontend/src/api/tickets.js`, `frontend/src/components/chat/TicketDraftCard.vue`, `frontend/src/views/TicketCenterView.vue`, `backend/tests/unit/{test_date_resolver,test_ticket_polisher,test_slot_extractor,test_kb_actionable_tools}.py` | ① **中文口语日期区间与真实日历解析器**：新建确定性日历解析模块 `date_resolver.py`（`562` 行，锚定 `date.today()` 并支持 `today` 参数注入），精准解析省略连接符连周表达（`"请下周四五"`/`"下周四、五"`/`"下周四和周五"`/`"本周三四五"`/`"周三四"`）、显式/跨年/共享月区间（`"12月24日到26日"`/`"12月31日到1月2日"`）、相对口语起算天数（`"明后两天"`/`"后天起请3天"`/`"下周一起请3天"`）及半天（`0.5` 天），输出精确 `YYYY-MM-DD`、星期标注与准确天数，并在非思考 LLM 提示词注入 `format_today_calendar_anchor()`；② **混合正则 + 非思考 LLM 槽位纠偏**：在 `domain_extractors.py`（`895` 行）与 `slot_extractor.py`（`513 <= 550` 行）落地 `strip_item_purpose_clause()` 剥离 `"用于\|用来\|用作\|为了\|以便\|给\|供\|作为\|因为"`（如 `"采购一台数位板用于工作"` → `item_name="数位板"`, `reason="用于工作"`，并保护 `"显示器"`/`"供暖器"`/`"电源供应器"`）与 `dirty_fields` 机制，允许非思考 LLM 覆写脏字段并由确定性日历二次校验，同时完整守住 Strategy 5.2 禁幻觉价格与 `Issue-0093` 逃生；③ **全量 9 类工单润色 + 按需「AI 润色整理」**：新建 `ticket_polisher.py`（`572` 行，`thinking=False`/`streaming=False`/`callbacks=[]`/合规字段与事实 Token 硬锁定/`<think>`/Emoji/篡改拦截/`local_fallback`），覆盖 8 类领域构造器 + `create_ticket` + `tool_node.py` Path 1 & Path 2；新增 `POST /api/v1/tickets/polish`（JWT 鉴权，OpenAPI `45 -> 46`）与前端 `polishTicketContent()`，在 `TicketDraftCard.vue`（单单、多单 Stepper、展开核对弹窗）及 `TicketCenterView.vue`（新建弹窗、转单原因）上线「AI 润色整理」（`Sparkles`/`Loader2`/`Undo2`，内联预览对比 + `采用`/`放弃`/`撤销`）。Fix Cycle 2 实测：`APPROVED 100/100`（`0 Critical`, `0 Warning`, `2 Info`），`ruff` `0` errors，`mypy` 17 修改/新增 `.py` 文件 `0` errors（全仓 `0` 新增），定向 `238 passed, 0 failed`，全仓 `847 passed, 0 failed`（`+49` vs `798`），`vite build` `8,004` modules / `0` errors / `8.29s`，`@vue/compiler-sfc` `0` errors，`verify_frontend_dejargon.py` `63` files / `0` violations / `0` emojis，`16` tools `sorted=True`，`3x /api/v1/health` `[200, 200, 200]`，OpenAPI `46` paths `IN_SYNC=True`，Qdrant `82` pts `healthy`，Evaluator `95.66/100 RECOMMEND_DEPLOY`（Date/Calendar `27/27`, Hybrid NLU + Live 2B `41/41`, 9-Cat Polish `9/9` + Tamper `10/10`, Security `100%`, RAGAS G4 `Faithfulness=0.9000` / `Recall@5=0.9167` / `Answer Relevancy=0.9139` / `Refusal=1.0000`, Live TTFT `50.37 ms`）。 | `[DONE]` |

### 3.2 Sprint U-06：Query 暂停编辑重发、用户级静音隔离与界面去重收敛（P1）

| Issue | 优先级 | 核心目标 | 具体改动位置 | 具体改动方向与验收口径 | 状态 |
| :--- | :---: | :--- | :--- | :--- | :---: |
| **Issue-0095** | `P1` | **用户 Query 暂停/历史编辑重发、Checkpointer 回滚与流式重渲染刷新** | `backend/api/v1/{chat,chat_ws}.py`, `backend/graph/checkpointer.py`, `frontend/src/api/chat.js`(新增), `frontend/src/stores/chatStore.js`, `frontend/src/composables/useChatStream.js`, `frontend/src/components/chat/MessageItem.vue`, `frontend/src/components/ChatContainer.vue`, `backend/tests/unit/{test_chat_persistence,test_checkpoint_persistence,test_websocket,test_ticket_polisher}.py` | ① **后端消息 ID 透传与四阶段并发隔离回滚**：`chat_ws.py` `start` 帧同步返回 `user_message_id`（`db_msg_<id>`），消息加载统一按 `(created_at.asc(), id.asc())` 复合排序防同秒乱序；`chat.py` 新增 `POST /api/v1/chat/sessions/{session_id}/rewind`（及可选 WS `edit_from_message_id`），实施 Phase 1 同步 DB 校验 -> Phase 2 异步检查点 IDOR 归属校验与 `task_manager.aabort_task` 中止 -> Phase 3 同步 DB 截断 `ChatMessage.id >= target_msg.id`（严格保留 `Ticket`/`Approval`/`Purchase`/`FeedbackRecord` 审计记录，首问截断同步刷新标题）-> Phase 4 异步 `checkpointer.adelete_thread(thread_id)` 全命名空间 Redis + 3 表清理与 `_scope_gen` 代际失效，零 `StaticPool`/`RLock` 跨 `await` 死锁；② **前端原地编辑与流式完全重渲染**：新增 `frontend/src/api/chat.js` (`rewindChatSession`)，`MessageItem.vue` 上线用户消息轻量操作栏与内联编辑态（`Pencil`/`Loader2`/`X`，非流式/暂停态可用，IME 安全 `Ctrl/Cmd+Enter` 与 `Esc`），`useChatStream.js` + `ChatContainer.vue` + `chatStore.js` 落地 `backfillStartUserMessageId` 竞态安全回填、`rewindSessionLocal` 截断本地消息与对应 `PENDING` 草稿，以及 `editAndResendMessage()` 推入全新唯一 `msg_ai_<ts>_<rand>` 强制 `<MessageItem :key="msg.id">` 完整重建 `ThoughtLine` 与 Markdown 节流态。Fix Cycle 1 实测：`APPROVED 100/100`（`0 Critical`, `0 Warning`, `1 Info`），`ruff` `0` errors，`mypy` 7 修改 `.py` 文件 `0` errors，定向 6 套件 `59 passed`，全仓 `858 passed, 0 failed`（`+11` vs `847`），`vite build` `8,005` modules / `0` errors，`@vue/compiler-sfc` `SFC_OK`，`node --check` `0,0,0`，`verify_frontend_dejargon.py` `64` files / `0` violations / `0` emojis，`3x /api/v1/health` `[200, 200, 200]`，OpenAPI `47` paths `IN_SYNC=True`，Qdrant `82` pts `healthy`（`Wave 5 Evaluator: NOT_REQUIRED`）。 | `[DONE]` |
| **Issue-0096** | `P1` | **工单中心静音偏好按账号隔离与对话页顶部重复身份切换收敛** | `frontend/src/stores/preferencesStore.js`, `frontend/src/App.vue`, `frontend/tests/preferencesStore.test.mjs`(新建), `frontend/src/components/layout/{Header,Sidebar,MobileDrawer}.vue`, `frontend/src/components/layout/RoleSwitcherPopover.vue`(物理删除) | ① **工单静音状态按账号严格隔离**：重构 `preferencesStore.js`（显式导入 `./authStore.js`），将 `ticketNotifyPublic` 改为按 `authStore.currentUsername` 索引的用户级映射表 `ticketNotifyByUser` 持久化，落地 `normalizeUsername`/`sanitizeTicketNotifyMap` 防污染守卫（拦截 `""`/`"undefined"`/`"null"`/`__proto__`/`constructor`/`prototype`）、一次性无跨账号串扰旧版迁移（仅迁至启动已登录账号并立即在双分支剥离顶层旧键）及 `handleIdentityChange(username)`；在 `App.vue` `authStore.currentUsername` watcher（`immediate: true`）`await Promise.all(...)` 前同步联动，确保 9 演示账号及自注册账号的 `<BellToggle>` 与 `SwipeToast` 严格独立；② **移除右上角重复身份切换并补入显示偏好入口**：从 `Header.vue` 移除 `<RoleSwitcherPopover />` 与 `import`（保留主题切换与「新对话」按钮），物理删除 `RoleSwitcherPopover.vue`（全仓 `0` 残留引用）；完整保留 `Sidebar.vue` 左下角弹窗与 `MobileDrawer.vue` 移动端入口，并在两处补入「显示偏好」按钮（`SlidersHorizontal` 图标、先关弹窗/抽屉再调 `openPreferencesModal()`），保留管理员齿轮直达 `/admin/settings` 分流与双主题合规；③ **自动化单测与全量门禁**：新建 `frontend/tests/preferencesStore.test.mjs`（`node:test` + `node:assert/strict`）覆盖 10 组隔离/迁移/异常恢复场景。实测：`APPROVED 100/100`（`0 Critical`, `0 Warning`, `2 Info`），Node 单测 `10 passed, 0 failed`（`193.89ms`），`vite build` `8,004` modules / `0` errors / `8.32s`，`@vue/compiler-sfc` `4/4` `SFC_OK`（`0` TS `lang`），`verify_frontend_dejargon.py` `63` files / `0` violations / `0` emojis，`ruff` `0` errors，`mypy` `0` `.py` 变更，全仓 `pytest` `858 passed, 0 failed`，`3x /api/v1/health` `[200, 200, 200]`，OpenAPI `47` paths `IN_SYNC=True`，Qdrant `82` pts `healthy`（`Wave 5 Evaluator: NOT_REQUIRED`）。 | `[DONE]` |

---

## 4. 暂缓搁置与明确剔除摘要

> 完整搁置原因、代码锚点与重启触发条件见独立台账：[docs/DEFERRED_MODULES.md](file:///g:/LLM_Learning/product/docs/DEFERRED_MODULES.md)。

| 类别 | 模块项 | 处置状态 |
| :--- | :--- | :---: |
| **本轮搁置（原 P1 #6）** | MCP 协议独立 Server 解耦（`DF-01`）；Dify / n8n / 企微 Webhook 外部工作流真实联动（`DF-02`） | `⏸️ DEFERRED` |
| **历史前端搁置** | 外部工作流编排页 `/workflows`（`DF-03`）；DPO 标注工作台 `/eval` `/feedback`（`DF-04`） | `⏸️ DEFERRED` |
| **P2 剥离远期项** | 真 Neo4j GraphRAG（`DF-05`）；真 LLM Multi-Agent Swarm（`DF-06`）；K8s 金丝雀/容灾控制器（`DF-07`） | `⏸️ DEFERRED` |
| **永久剔除** | 4 级安全密级前端切换与密级演示（`EX-01`） | `❌ EXCLUDED` |
