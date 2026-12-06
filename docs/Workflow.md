# Enterprise AI Digital Assistant - Workflow & Agent State Machine
> 企业级 AI 数字员工平台 Agent 工作流与状态机说明书 (V1.0)

---

## 1. 业务流程与架构概述

企业数字员工平台的核心控制引擎基于 **LangGraph** 实现。LangGraph 是一个将大模型交互抽象为**有向图（Graph）**的框架，通过图中的**节点（Nodes）**表达业务处理逻辑，通过**边（Edges）**表达控制流转向，并通过统一的**通道状态（State）**管理多轮对话与工具调用的共享记忆。

本系统的设计核心在于将常规 RAG（检索增强生成）与企业工作流相结合，并针对敏感业务（如采购、修改信息等）引入 **Human-in-the-loop（人机协同审批）**。

---

## 2. 状态机全生命周期设计 (`Issue-0072` 环状 ReAct 拓扑)

大模型数字员工的整个运转周期由 `router`、`retrieve`、`agent`、`tool`、`approval`、`generate` 六大状态节点构成（见 `backend/graph/workflow.py`），其迁移状态路径如下图所示：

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
    Agent --> Generate : 完成总结或触发 MAX_STEPS / MAX_TOKEN_BUDGET

    Tool --> Approval : create_purchase > 5000 元
    Tool --> Agent : ReAct 循环继续或 Exception Grounding 自愈 (<= 2 次)
    Tool --> Generate : 快速单工具完成或触发 MD5 熔断 / 校验耗尽

    Approval --> Generate : 主管审批通过并恢复状态 (Resume)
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
    RouterNode -- "retrieve" --> RetrieveNode["retrieve_node (混合检索与 Graph RAG)"]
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
    AgentNode -- "完成 / MAX_STEPS / MAX_TOKEN_BUDGET" --> GenerateNode

    ToolNode -- "金额 > 5000 元" --> ApprovalNode
    ToolNode -- "react_active / 自愈 <= 2 次" --> AgentNode
    ToolNode -- "单工具完成 / MD5 熔断 / 校验耗尽" --> GenerateNode

    ApprovalNode --> GenerateNode
    GenerateNode --> END(("结束"))
```

### 3.2 节点与条件边设计

#### 1. 意图路由器 (`router_node` + `route_intent`)
- **输入**：用户最新提问、多轮对话历史及数据源/指令元数据。
- **动作**：每轮开始先清零 `agent_steps`、`token_budget_used`、`tool_call_hashes`、`tool_retry_count`、`retrieval_retry_count`；通过三层混合认知路由判断意图：高频单意图直达 `retrieve` / `tool` / `approval` / `generate` 快速通道，复合多工具诉求或显式 `react_mode` 路由至 `agent`。

#### 2. 检索节点 (`retrieve_node` + `route_after_retrieve`)
- **Pass 1**：经 `QueryRewriter` 执行指代消解与跨领域子查询扩展，再通过 `HyDEGenerator`（详见 [docs/HYDE_DESIGN.md](file:///g:/LLM_Learning/product/docs/HYDE_DESIGN.md)）在内存态生成瞬态假设文档（非思考路径 + `tags=["internal_hyde"]` 流隔离 + 6 域离线兜底），驱动 `HybridRetriever` 执行向量融合、加权 BM25/RRF 融合与重排（并发检索 Qdrant 与图谱）。仅将检索到的真实知识库 Top-K 文本块写入 `context`，`hyde_document` 严禁进入生成上下文。
- **Pass 2（限次重检环）**：当最高有效重排分低于 `resolve_effective_min_score()` 且 `retrieval_retry_count < RETRIEVAL_MAX_RETRIES`（默认 `1`）时，允许执行最多 1 次 `retrieve -> retrieve` 扩写重检；若仍低于门限，立即退出重检并交由 `generate_node` 执行 `Issue-0069` 工程层硬拒答。

#### 3. ReAct 规划节点 (`agent_node` + `route_after_agent`)
- **输入**：本轮消息链、工具定义 `registry.get_openai_tools()` 与预算计数器。
- **动作**：使用非思考 `get_agent_llm()`（`thinking=False`、`streaming=False`、`callbacks=[]`、`tags=["internal_agent"]`，`chat_ws.py` 严格拦截不向员工端流式输出）调用 `llm.bind_tools()` 生成 `tool_calls` 或完成总结。每次调用前校验 `AGENT_MAX_STEPS=6` 与 `AGENT_MAX_TOKEN_BUDGET=12000`，超限即终止循环并标记 `react_halted=True`。

#### 4. 工具执行节点 (`tool_node` + `route_after_tool`)
- **双路径执行**：支持 ReAct 模型直出的 `tool_calls` / `invalid_tool_calls`（Path 1）以及单工具快速通道的确定性槽位提取（Path 2，基于精简至 **512 行** 的 `backend/tools/slot_extractor.py` 与 `User`/`Inventory` DB 实体校验）。
- **核心护栏**：
  - **参数自愈与并发**：调用 `json-repair` + 6 工具 Pydantic v2 `args_schema` 校验参数；若参数缺失或格式有误，通过 `Exception Grounding` 将结构化模式反馈给 `agent_node` 重试（最多 `TOOL_MAX_RETRIES=2` 次）；批量有效工具调用通过 `asyncio.gather` 并发执行。
  - **防死循环熔断**：对规范化 `(tool_name, args)` 计算 MD5 并记录于 `tool_call_hashes`，重复调用立即触发 `CIRCUIT_BREAKER` 熔断终止循环。
  - **权限与审批门禁**：`create_ticket` 强制绑定认证态 `state_uid`；`create_purchase` 若 `quantity * unit_price > 5000.0` 元（`APPROVAL_THRESHOLD_RMB = 5000.0`）则触发 `escalate_to_approval=True` 转入 `approval_node` 挂起 `interrupt()`。

---

## 4. Human-in-the-loop (人机协同) 机制深度设计

在企业流程中，AI 不能拥有完全的财务与行政自主权。本系统设计了严密的中断与恢复协议。

### 4.1 挂起与中断 (Interrupt)
当 Agent 执行到高风险节点（例如：`create_purchase(price=13500)`）时，系统执行以下控制流：

1. **状态存盘**：LangGraph 在执行 `tool_executor` 节点前触发 `interrupt()`，生成当前 Thread 唯一的检查点 ID（`checkpoint_id`）。
2. **通知创建**：FastAPI 后台捕获此事件，在 MySQL 的 `approvals` 表中插入一条关联当前 `session_id` 和 `langgraph_thread_id` 状态为 `PENDING` 的审批工单。
3. **推送到人**：通过企业微信 Webhook 或内部通知模块向主管张经理推送审批通知。
4. **会话冻结**：向前端 WebSocket 抛出 `approval_interrupt` 事件，客户端展现“已发起主管审批，会话挂起”的交互卡片。

### 4.2 唤醒与恢复 (Resume)
1. **主管操作**：张经理登录管理界面，查阅审批细节（包括 AI 检索出的采购条例依据、采购明细），点击“同意”按钮。
2. **触发回调**：前端向 FastAPI 发送请求 `POST /api/v1/workflow/approvals/182/action`，Body 携带状态 `APPROVED`。
3. **状态注入与恢复**：
   FastAPI 业务层获取到对应的 `langgraph_thread_id`，利用 LangGraph 客户端以 `approved` 状态恢复执行：
   ```python
   # 唤醒 LangGraph 状态机并注入审批通过状态
   app.update_state(
       config={"configurable": {"thread_id": thread_id}},
       values={"approval_status": "APPROVED", "approval_needed": False},
       as_node="tool_executor"
   )
   
   # 继续驱动执行后续节点
   async for event in app.astream(None, config={"configurable": {"thread_id": thread_id}}):
       # 实时向用户推送后续流式消息
       await connection_manager.send_json_message(session_id, event)
   ```
4. **闭环执行**：唤醒后的 `tool_executor` 检查到 `approval_status == 'APPROVED'`，解除拦截，成功调用真实 ERP 服务创建采购工单，将采购单号（如 ERP-20260721-09）回填入状态并正常生成回复。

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
