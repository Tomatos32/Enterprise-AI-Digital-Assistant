# Enterprise AI Digital Assistant - Workflow & Agent State Machine
> 企业级 AI 数字员工平台 Agent 工作流与状态机说明书 (V1.0)

---

## 1. 业务流程与架构概述

企业数字员工平台的核心控制引擎基于 **LangGraph** 实现。LangGraph 是一个将大模型交互抽象为**有向图（Graph）**的框架，通过图中的**节点（Nodes）**表达业务处理逻辑，通过**边（Edges）**表达控制流转向，并通过统一的**通道状态（State）**管理多轮对话与工具调用的共享记忆。

本系统的设计核心在于将常规 RAG（检索增强生成）与企业工作流相结合，并针对敏感业务（如采购、修改信息等）引入 **Human-in-the-loop（人机协同审批）**。

---

## 2. 状态机全生命周期设计 (`Issue-0072` 环状 ReAct 拓扑 + `Issue-0083` 工单草稿 HITL)

大模型数字员工的整个运转周期由 `router`、`retrieve`、`agent`、`tool`、`approval`、`ticket_confirm`、`generate` 七大状态节点构成（见 `backend/graph/workflow.py`），其迁移状态路径如下图所示：

```mermaid
stateDiagram-v2
    [*] --> Idle : 会话启动
    Idle --> Router : 用户输入 Query

    state Router {
        [*] --> FastOrAgentRoute
        FastOrAgentRoute --> Intent_Chat : 闲聊与常规问答
        FastOrAgentRoute --> Intent_Retrieve : 知识库问答
        FastOrAgentRoute --> Intent_Tool : 单工具快速通道与槽位提取
        FastOrAgentRoute --> Intent_Approval : 大额采购审批直达
        FastOrAgentRoute --> Intent_Agent : 复合多工具 ReAct 规划
    }

    Router --> Retrieve : Intent_Retrieve
    Router --> Tool : Intent_Tool
    Router --> Approval : Intent_Approval
    Router --> Agent : Intent_Agent
    Router --> Generate : Intent_Chat

    Retrieve --> Retrieve : 低分且 retry_count < 1 (最多 1 次扩写重检)
    Retrieve --> Tool : secondary_intent == tool
    Retrieve --> Approval : secondary_intent == approval
    Retrieve --> Agent : secondary_intent == agent
    Retrieve --> Generate : 达标或重检后仍低分走硬拒答

    Agent --> Tool : bind_tools 产生 tool_calls (未超预算)
    Agent --> Approval : escalate_to_approval
    Agent --> TicketConfirm : escalate_to_ticket_confirm
    Agent --> Generate : 完成总结或触发 MAX_STEPS / MAX_TOKEN_BUDGET

    Tool --> Approval : create_purchase > 5000 元
    Tool --> TicketConfirm : create_ticket 提炼草稿等待确认 (0 写入)
    Tool --> Agent : ReAct 循环继续或 Exception Grounding 自愈 (<= 2 次)
    Tool --> Generate : 快速单工具完成或触发 MD5 熔断 / 校验耗尽

    Approval --> Generate : 主管审批通过并恢复状态 (Resume)
    TicketConfirm --> Generate : 用户确认/编辑落库或取消后恢复 (Resume)
    Generate --> [*] : WebSocket 流式输出结束
```

---

## 3. LangGraph 状态机拓扑结构

系统的 LangGraph 核心图结构由 `backend/graph/workflow.py` 中的 `build_graph()` 构建，包含受控的环状 ReAct 与限次重检条件路由。

### 3.1 状态机核心拓扑逻辑

```mermaid
graph TD
    START(("开始")) --> RouterNode["router_node (意图路由与状态清零)"]

    RouterNode -- "chat" --> GenerateNode["generate_node (合成输出 / 硬拒答)"]
    RouterNode -- "retrieve" --> RetrieveNode["retrieve_node (混合检索与限次重检)"]
    RouterNode -- "tool (快速通道)" --> ToolNode["tool_node (并发执行 / 自愈校验 / MD5熔断)"]
    RouterNode -- "approval" --> ApprovalNode["approval_node (HITL interrupt)"]
    RouterNode -- "agent (复合多工具)" --> AgentNode["agent_node (bind_tools ReAct 规划)"]

    RetrieveNode -- "低分且 retry < 1" --> RetrieveNode
    RetrieveNode -- "secondary=tool" --> ToolNode
    RetrieveNode -- "secondary=approval" --> ApprovalNode
    RetrieveNode -- "secondary=agent" --> AgentNode
    RetrieveNode -- "达标或已达重检上限" --> GenerateNode

    AgentNode -- "tool_calls 且未超限" --> ToolNode
    AgentNode -- "escalate_to_approval" --> ApprovalNode
    AgentNode -- "escalate_to_ticket_confirm" --> TicketConfirmNode["ticket_confirm_node (工单草稿 HITL interrupt)"]
    AgentNode -- "完成 / MAX_STEPS / MAX_TOKEN_BUDGET" --> GenerateNode

    ToolNode -- "金额 > 5000 元" --> ApprovalNode
    ToolNode -- "create_ticket 草稿待确认" --> TicketConfirmNode
    ToolNode -- "react_active / 自愈 <= 2 次" --> AgentNode
    ToolNode -- "单工具完成 / MD5 熔断 / 校验耗尽" --> GenerateNode

    ApprovalNode --> GenerateNode
    TicketConfirmNode --> GenerateNode
    GenerateNode --> END(("结束"))
```

### 3.2 节点与条件边设计

#### 1. 意图路由器 (`router_node` + `route_intent`)
- **输入**：用户最新提问、多轮对话历史及数据源/指令元数据。
- **动作**：每轮开始先清零 `agent_steps`、`token_budget_used`、`tool_call_hashes`、`tool_retry_count`、`retrieval_retry_count`（同时跨轮显式保留 `conversation_summary`），并无条件清理上一轮 `semantic_top3`、`semantic_shadow`、`semantic_decision`、`clarify_route`、`clarify_candidates` 等内部路由键；通过五档混合认知漏斗判断意图：
  1. `Tier 0`：显式状态覆盖（`override_intent` / `react_mode` / `tool_calls` / 空输入守卫）。
  2. `Tier 1A` & `Tier 1A-bis`：`/slash` 指令、`@data_source` 数据源指令与 `aresolve_clarification_or_escape`（取消/切话题逃生/槽位澄清续填）。
  3. `Tier 1B`：确定性规则守卫（闲聊、复合意图、多工具、显式工具、大额审批、硬件症状纯聊、借用、纯制度问询）。
  4. `Tier 1.5`（`SEMANTIC_ROUTER_ENABLED=True`，位于 Tier 1B 之后、Tier 2 之前）：调用 `aroute_semantic()` 基于进程内 `EmbeddingIndex` 对 20 个细粒度标签计算 `top-3` 均值与 `margin`，结合 `thresholds.json` 当前引擎指纹校准阈值判定 `hit` / `ambiguous` / `miss`。`SEMANTIC_ROUTER_SHADOW=True` 时仅记录 `semantic_shadow` 不改变决策或 LLM 输入；Active 模式下，`hit` 经政策/症状及 5,000 元采购金额双向守卫后直达 `tier_1_5_semantic`（附分桶校准 `confidence`），`ambiguous` 仅将 `top-3` 中文候选注入 Tier 2 动态 `HumanMessage`，`miss` 或嵌入/指纹异常则 fail-open 进入 Tier 2。
  5. `Tier 2` & `Tier 3`：`_classify_with_llm_outcome` 保持 `_ROUTER_SYSTEM_PROMPT` 静态前缀零改动；当 `ROUTER_CLARIFY_ENABLED=True` 且 LLM 返回 `low_confidence`（`< 0.5`）或 `parse_error`、且上一轮未触发澄清（连续上限 `1` 次）时，置 `intent="chat"`、`routing_method="llm_clarify_route"`、`metadata["clarify_route"]=True` 并附最多 2 个中文候选；否则进入 `Tier 3` 确定性规则兜底。高频单意图直达 `retrieve` / `tool` / `approval` / `generate` 快速通道，复合多工具诉求或显式 `react_mode` 路由至 `agent`。

#### 2. 检索节点 (`retrieve_node` + `route_after_retrieve`)
- **Pass 1**：`retrieve_node.py` 调用 `QueryRewriter.arewrite(..., skip_llm_on_clear_short=True)`。对于单轮、无指代/条件句、长度 `4..18` 字符且高置信命中单一内置制度域（`score >= 2.0`）的清晰短查询，安全旁路改写 LLM 以降低 TTFT；其余复杂查询及多轮指代仍执行混合改写，并经 `HyDEGenerator.agenerate()`（详见 [docs/HYDE_DESIGN.md](file:///g:/LLM_Learning/product/docs/HYDE_DESIGN.md)）生成瞬态假设文档（非思考路径 + `tags=["internal_hyde"]` 流隔离 + 6 域离线兜底）。随后 `HybridRetriever.aretrieve()` 通过 `asyncio.gather` **三路并行召回** `Dense (AsyncQdrantClient) || BM25 (asyncio.to_thread) || HyDE`，经 RRF 融合、`Reranker.arerank()` 重排与 `coalesce_parent_chunks()` 回填。仅将真实知识库 Top-K 文本块写入 `context`，`hyde_document` 严禁进入生成上下文。
- **Pass 2（限次重检环）**：当最高有效重排分低于 `resolve_effective_min_score()` 且 `retrieval_retry_count < RETRIEVAL_MAX_RETRIES`（默认 `1`）时，允许执行最多 1 次 `retrieve -> retrieve` 扩写重检；若仍低于门限，立即退出重检并交由 `generate_node` 执行 `Issue-0069` 工程层硬拒答。

#### 3. ReAct 规划节点 (`agent_node` + `route_after_agent`)
- **输入**：本轮消息链、按工具名固定字母序排列的 `registry.get_openai_tools()` 与预算计数器。
- **动作**：通过 `context_window.build_agent_prompt_messages()` 构造静态 `STATIC_AGENT_SYSTEM_PROMPT` 前置、`AtomicTurnFrame` 预算裁剪与 `ToolMessage` 限长后的输入消息链，使用非思考 `get_agent_llm()`（`thinking=False`、`streaming=False`、`callbacks=[]`、`tags=["internal_agent"]`，复用 `http_pool` 并受 `LLM_MAX_CONCURRENCY` 信号量与带抖动指数退避及多 Provider Failover/`local_fallback` 保护，`chat_ws.py` 严格拦截不向员工端流式输出）调用 `llm.bind_tools()` 生成 `tool_calls` 或完成总结，并上报 `record_llm_cached_tokens()`。每次调用前校验 `AGENT_MAX_STEPS=6` 与 `AGENT_MAX_TOKEN_BUDGET=12000`，超限即终止循环并标记 `react_halted=True`。

#### 4. 工具执行节点 (`tool_node` + `route_after_tool`)
- **双路径执行**：支持 ReAct 模型直出的 `tool_calls` / `invalid_tool_calls`（Path 1）以及单工具快速通道的确定性槽位提取（Path 2，基于 `backend/tools/slot_extractor.py` 与 `User`/`Inventory` DB 实体校验；`ToolRegistry` 共注册 8 个标准工具，含 `Issue-0075` 去 Mock 落地的 `grant_system_permission` 与 `submit_reimbursement`，并已移除孤儿 `swarm_router.py` 与 `graph/subgraphs/*`）。
- **核心护栏**：
  - **参数自愈与非阻塞并发**：调用 `json-repair` + 8 工具 Pydantic v2 `args_schema` 校验参数；若参数缺失或格式有误，通过 `Exception Grounding` 将结构化模式反馈给 `agent_node` 重试（最多 `TOOL_MAX_RETRIES=2` 次）；`ToolRegistry.execute_tool` 优先执行原生 `async_func` 或经 `asyncio.to_thread` 卸载同步 DB/适配器调用，保障 `asyncio.gather` 全链路不阻塞事件循环。
  - **防死循环熔断**：对规范化 `(tool_name, args)` 计算 MD5 并记录于 `tool_call_hashes`，重复调用立即触发 `CIRCUIT_BREAKER` 熔断终止循环。
  - **权限与审批门禁**：`create_ticket`、`grant_system_permission`、`submit_reimbursement` 强制绑定认证态 `state_uid`；`create_ticket` 经 `adistill_ticket_drafts()` 结合过滤后近轮上下文提炼 1~N 张规范工单草稿（不直接写入 MySQL），置 `metadata["escalate_to_ticket_confirm"] = True` 并转入 `ticket_confirm_node` 挂起等待用户确认（同批其余非工单工具正常执行且不重复回放）；`create_purchase` 若 `quantity * unit_price <= 5000.0` 元直接原子扣减库存并写 `purchases`，超过 `5000.0` 元（`APPROVAL_THRESHOLD_RMB = 5000.0`）则触发 `escalate_to_approval=True` 转入 `approval_node` 挂起 `interrupt()`。

#### 5. 生成与上下文工程节点 (`generate_node` + `context_window.py`)
- **Prefix Cache 与原子窗口**：通过 `build_generate_prompt_messages()` 严格将 `STATIC_GENERATE_SYSTEM_PROMPT` 置于 `messages[0]`，将检索制度依据（`Issue-0069` 低置信度先走工程层硬拒答）、工具输出（`trim_tool_output` 限长）、用户信息、当前日期、`conversation_summary` 及审批/草稿后置入 `[动态上下文]`，并以 `tiktoken` `AtomicTurnFrame` 保证多轮工具调用帧整体保留或淘汰（零孤立 `ToolMessage`）。
- **确定性路由澄清分支 (`clarify_route`)**：当 `router_node` 触发 `metadata["clarify_route"]=True`（连续最多 `1` 轮）时，`generate_node` 走独立确定性分支，经 `LocalEnterpriseChatModel(streaming=True)` 与 `[Agent Draft Synthesis]:` 钩子输出 `build_clarify_route_reply(clarify_candidates)`（最多 2 个纯中文自然语言选项，严禁暴露英文意图/工具标签或系统 Emoji），保持 `STATIC_GENERATE_*_SYSTEM_PROMPT` 静态前缀零改动。
- **非阻塞历史摘要与流隔离**：超出预算的历史帧即时采用缓存摘要或 `build_deterministic_summary()`，并通过 `schedule_background_summary()` 在后台调用 `get_summarizer_llm()`（`thinking=False`、`streaming=False`、`callbacks=[]`、`tags=["internal_summarizer"]`、严格超时及 `local_fallback`）异步精炼并写入 `AgentState.conversation_summary`；`chat_ws.py` 的 `on_chat_model_stream` 严格过滤 `"internal_summarizer"` 标签事件。
- **缓存与指标闭环**：`ResilientChatModel` 统一集成 `SemanticPromptCache`（基于 `backend/core/redis.py`，按模型、上下文哈希与 RBAC 域隔离，存在 `bound_tools` 时自动旁路），并经 `extract_token_usage()` 提取 `cached_tokens` 上报至 `record_llm_cached_tokens()`。

---

## 4. Human-in-the-loop (人机协同) 与持久化 Checkpointer 机制

在企业流程中，AI 不能拥有完全的财务与行政自主权。本系统设计了基于持久化 Checkpointer（`Issue-0073` `SQLAlchemyCheckpointSaver`）的中断与跨重启恢复协议。

### 4.1 持久化检查点底座 (`backend/graph/checkpointer.py`)
- **双层存储架构**：
  - **L2 持久层（MySQL 8.4）**：通过动态 `db_session.SessionLocal()`（在 `TESTING=1` 下自动隔离至测试库，不污染生产库）与 `asyncio.to_thread` 读写 `lg_checkpoints`、`lg_checkpoint_blobs`、`lg_checkpoint_writes` 三张表（`LONGBLOB` 载体，严格遵循 `WRITES_IDX_MAP` 语义），确保服务重启或 `build_graph()` 重建后所有 `thread_id` 快照完整留存。
  - **L1 可选热缓存（Redis）**：开启 `CHECKPOINT_REDIS_CACHE_ENABLED` 时缓存序列化快照（TTL=`CHECKPOINT_REDIS_TTL_SECONDS`），Redis 离线或异常时自动非致命降级回退 MySQL。

### 4.2 挂起与中断 (Interrupt)
当 Agent 或工具流程执行到高风险审批节点（例如：`create_purchase` 总价超过 `5000.0` 元）时，系统执行以下控制流：

1. **状态存盘**：`approval_node` 触发 LangGraph `interrupt()`，持久化 Checkpointer 将当前 Thread 状态及 `pending_writes` 落盘至 `lg_checkpoints` / `lg_checkpoint_writes`。
2. **通知创建**：`approval_node` 经 `asyncio.to_thread` 在 MySQL 的 `approvals` 表中幂等插入或复用关联 `thread_id`、状态为 `PENDING` 的审批单据（`interrupt()` 挂起前不提前生成 `Ticket` 或 `Purchase`）。
3. **推送到人**：通过企业微信 Webhook 或审批工作台向对应部门主管推送审批通知。
4. **会话冻结**：向前端 WebSocket 抛出 `approval_interrupt` 事件，客户端展现审批挂起状态卡片。

### 4.3 唤醒与恢复 (Resume)
1. **主管操作**：主管登录工作台（或通过 WebSocket `resume` 帧）点击“同意”或“驳回”。
2. **触发回调**：前端向 FastAPI 发送请求 `POST /api/v1/approval/action`（或 WS 发送 `{"type": "resume", "thread_id": "...", "resume": {"action": "approve"}}`）。
3. **状态查询与 Command 恢复**：
   FastAPI 业务层（`backend/api/v1/approval.py` / `chat_ws.py`）先通过 `aget_state` 校验持久化的 Thread 检查点，再使用 `Command(resume=...)` 唤醒状态机（即便经历服务重启与 `build_graph()` 重建仍可精确续跑）：
   ```python
   config = {"configurable": {"thread_id": thread_id}}
   # 非阻塞探查持久化检查点（Mock 图降级支持 get_state）
   snapshot = await graph.aget_state(config)
   # 传入 Command(resume=...) 从中断点继续执行至 generate_node
   result = await graph.ainvoke(Command(resume={"action": act}), config=config)
   ```
4. **闭环执行与真实 MySQL Saga 补偿**：`approval_node` 收到 `resume={"action": "approve"}` 后经 `asyncio.to_thread` 执行 `execute_procurement_saga()`（原子扣减 `inventories.stock`、创建 `Ticket` 与 `workflow_logs`、写入 `Purchase` 并回填 `Approval.purchase_id`/`ticket_id`；任一步骤失败则执行 LIFO 逆序补偿恢复库存并标记 `FAILED`）；若收到 `reject`，则执行幂等 `compensate_rejected_approval()` 置为 `REJECTED`（仅当存在已关联单据时补偿），随后交由 `generate_node` 生成最终答复。

### 4.4 工单草稿提炼与 HITL 确认节点 (`Issue-0083`)
- **草稿提炼与拆单 (`backend/tools/impl/ticket_tools.py`)**：`tool_node` 拦截 `create_ticket` 后调用 `adistill_ticket_drafts()`（先经 `filter_history_for_turn()` 隔离假设性/漂移历史，再调用非思考 `get_slot_extractor_llm` 并在超时/异常时确定性回落 `local_fallback`），将省略指代补全为完整语义标题与描述，并把复合诉求（如“借显示器 + 修工位网络”）拆分为多张草稿写入 `AgentState.ticket_drafts`。
- **挂起与恢复 (`ticket_confirm_node`)**：`ticket_confirm_node` 调用 `interrupt(build_ticket_draft_confirm_payload(...))` 暂停状态机；`chat_ws.py` 检测 `state_snapshot.next == ("ticket_confirm",)` 后向前端下发 `ticket_draft_confirm` 事件（此时 MySQL `tickets` 零写入）。用户通过 `POST /api/v1/tickets/confirm` 或 WS `{type: "resume"}` 提交 `confirm` / `edit` / `cancel` 后，由 `Command(resume=...)` 唤醒：`cancel` 执行 0 写入并返回取消文案；`confirm`/`edit` 绑定认证用户逐条调用 `get_oa_adapter().acreate_ticket(...)` 落库，经 `generate_node` 输出简洁人话回执并下发 `ticket_created` 实时通知与非致命 `ticket.created` Webhook。

---

## 5. 企业 SOP（标准作业程序）自动化执行示例

以研发部员工申请“采购 3 台组装测试用机”为例，系统 SOP 闭环执行路径如下：

| 步骤 | 角色 | 动作/状态机行为 | 数据变更 | 交互输出 |
| :--- | :--- | :--- | :--- | :--- |
| **1** | 用户 | 提出需求：“帮我买 3 台联想测试机，物料编码 PC-TEST-002” | - | 客户端展示用户 Query |
| **2** | IntentRouter | 语义匹配，识别为 **WORKFLOW_PURCHASE** 意图 | 状态更新: `current_intent = WORKFLOW_PURCHASE` | 提示：“正在为您起草采购申请...” |
| **3** | RetrieveNode | 查询知识库《研发部IT设备采购合规限制》 | 读取 Qdrant 匹配到单台限制 10,000 元 | 提示：“正在核实采购合规性...” |
| **4** | PlannerNode | 分析用户物料编码，调用 `query_inventory` 查询库存与单价 | 调用 MySQL 库存 Mock 表，单价 4500 元 | 提示：“正在向 ERP 查询物料单价...” |
| **5** | ToolExecutor | 检查到库存不足，需新购。起草采购单总额 13,500 元，超过免审额度，判定需要审批 | 写入 MySQL `tickets` 与 `approvals`；状态标记 `approval_needed=True` | 抛出 Interrupt。前端展示主管审批卡片，发送企业微信给主管 |
| **6** | 主管 | 收到企业微信通知，在 OA 页面点击“同意” | 更新 MySQL `approvals.status = APPROVED` | 界面显示：“主管已审批通过” |
| **7** | FastAPI Gateway| 接收到审批通过回调，通过 `thread_id` 唤醒 LangGraph 状态机，恢复运行 | 状态更新: `approval_status = APPROVED` | - |
| **8** | ToolExecutor | 执行 `create_purchase` 工具 | 调用 ERP 接口创建单据 | 提示：“采购单 ERP-2026-09 已创建成功” |
| **9** | RespondNode | 汇总所有执行细节，生成格式化报告 | 计入 MySQL `chat_messages`，计算 Token 成本写入 `token_logs` | 流式输出：“已成功为您向 ERP 系统提交采购。单据号：ERP-2026-09，后续审批详情...” |
