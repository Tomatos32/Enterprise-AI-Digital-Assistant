# Enterprise AI Digital Assistant - OpenAPI Specification
> 企业级 AI 数字员工平台接口设计规范 (V1.0)

---

## 1. 全局约定

### 1.1 基础路径 (Base URL)
- 系统所有 API 请求均基于统一前缀：`/api/v1`

### 1.2 认证授权 (Authentication)
- 采用 **JWT (JSON Web Token)** Bearer 认证机制。
- 客户端在 HTTP Header 中携带：`Authorization: Bearer <access_token>`。
- WebSocket 连接在握手建立阶段，通过 Query Parameter 携带 Token：`ws://domain/api/v1/chat/ws/{session_id}?token=<access_token>`。

### 1.3 通用响应格式 (Standard Response Format)
除流式推送（SSE / WebSockets）外，所有的常规 HTTP 请求均返回如下 JSON 格式：

```json
{
  "code": 200, 
  "message": "success",
  "data": {}
}
```

通用错误返回：
```json
{
  "code": 400,
  "message": "请求参数校验失败",
  "data": null
}
```

---

## 2. API 接口定义

### 2.1 认证管理 (Authentication)

#### 2.1.1 用户登录
- **接口路径**：`POST /auth/login`
- **功能描述**：基于 MySQL 8.4 `users` 表（`Depends(get_db)`，并幂等执行 `seed_demo_users(db)` 兼容未预置数据的测试库）校验 `username` 与 `hashed_password`（拒绝 `username` 为 `NULL` 的目录专属员工如 `EMP-1003`），验证成功后返回 JWT Access Token 及标准化非敏感身份元数据（`username`、`display_name`、`role`、`role_label`、`department`、`department_code`，绝不返回 `hashed_password`）。
- **请求 Body (JSON)**:
  ```json
  {
    "username": "manager",
    "password": "<your-password>"
  }
  ```
- **响应 Data**:
  ```json
  {
    "code": 200,
    "message": "success",
    "data": {
      "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
      "token_type": "bearer",
      "role": "manager",
      "username": "manager",
      "display_name": "陈志远",
      "department": "采购管理部",
      "department_code": "PROCUREMENT",
      "role_label": "部门主管"
    }
  }
  ```

#### 2.1.2 获取当前认证用户档案
- **接口路径**：`GET /auth/me`
- **鉴权要求**：Header 携带 `Authorization: Bearer <access_token>`。
- **响应 Data**:
  ```json
  {
    "code": 200,
    "message": "success",
    "data": {
      "username": "manager",
      "display_name": "陈志远",
      "role": "manager",
      "department": "采购管理部",
      "department_code": "PROCUREMENT",
      "role_label": "部门主管"
    }
  }
  ```

#### 2.1.3 获取演示身份列表（仅限开发/测试或 Mock 模式）
- **接口路径**：`GET /auth/identities`
- **功能描述**：从 MySQL `users` 表查询并返回 9 个预设演示账号（严格按 `User.username.in_(DEMO_ACCOUNT_ORDER)` 过滤，覆盖 `employee`、`emp_rd`、六大制度域部门主管 `mgr_it`/`mgr_hr`/`manager`/`mgr_finance`/`mgr_security`/`mgr_cs` 与 `admin`，均携带标准化 `department_code`，绝不包含密码或 `hashed_password`；自助注册员工账号不会出现在演示列表中）；在 `ENVIRONMENT=production` 且 `USE_MOCK_SYSTEMS=False` 时返回 `403`。
- **响应 Data**:
  ```json
  {
    "code": 200,
    "message": "success",
    "data": [
      { "username": "employee", "display_name": "林小晴", "role": "employee", "role_label": "普通员工", "department": "人力资源部", "department_code": "HR" },
      { "username": "emp_rd", "display_name": "李娜", "role": "employee", "role_label": "普通员工", "department": "研发部", "department_code": "RD" },
      { "username": "mgr_it", "display_name": "张伟", "role": "manager", "role_label": "IT运维主管", "department": "IT运维部", "department_code": "IT" },
      { "username": "mgr_hr", "display_name": "赵敏", "role": "manager", "role_label": "行政人事主管", "department": "行政人事部", "department_code": "HR" },
      { "username": "manager", "display_name": "陈志远", "role": "manager", "role_label": "部门主管", "department": "采购管理部", "department_code": "PROCUREMENT" },
      { "username": "mgr_finance", "display_name": "陈明", "role": "manager", "role_label": "财务主管", "department": "财务部", "department_code": "FINANCE" },
      { "username": "mgr_security", "display_name": "陆沉", "role": "manager", "role_label": "信息安全主管", "department": "信息安全与合规部", "department_code": "SECURITY" },
      { "username": "mgr_cs", "display_name": "苏晴", "role": "manager", "role_label": "客户服务主管", "department": "客户服务部", "department_code": "CS" },
      { "username": "admin", "display_name": "周明辉", "role": "admin", "role_label": "系统管理员", "department": "IT 系统管理部", "department_code": "IT" }
    ]
  }
  ```

#### 2.1.4 快捷角色上下文切换（仅限开发/测试或 Mock 模式）
- **接口路径**：`POST /auth/switch-role`
- **功能描述**：在开发/演示模式下从 `users` 表检索目标身份并签发真实 JWT Access Token；严格限定 `DEMO_ACCOUNT_ORDER` 中的 9 个预设演示账号之一（传入非演示或自助注册用户名返回 HTTP `404`，仅传 `role` 时亦限定在 `DEMO_ACCOUNT_ORDER` 内回落）。生产环境禁用并返回 `403`。
- **请求 Body (JSON)**:
  ```json
  {
    "username": "mgr_it"
  }
  ```
- **响应 Data**：与 `POST /auth/login` 保持一致（含 `department_code`）。

#### 2.1.5 员工自助注册（RBAC 锁定普通员工角色）
- **接口路径**：`POST /auth/register`（完整路径：`POST /api/v1/auth/register`）
- **功能描述**：面向前端登录/注册一体化页面的员工自助注册接口（公开访问）。仅接受 `username` 与 `password` 两个字段（客户端附带的 `role`/`department`/`rank` 等额外字段均由服务端忽略），服务端强制锁定 `role="employee"`、`role_label="普通员工"`、`department="综合事务部"`、`department_code="IT"`、`title="企业员工"`、`rank="P5"`、`status="Active"`，并使用 `get_password_hash()`（bcrypt）持久化写入 MySQL `users` 表。注册成功后**绝不签发 JWT Token，绝不回传明文密码或 `hashed_password`**。
- **参数校验与冲突语义**：
  - `username`：去除首尾空白后长度需为 `3..64` 个字符，且仅允许 `[A-Za-z0-9_.-]+`；不合法返回 HTTP `400`。
  - `password`：长度需为 `6..128` 个字符且 UTF-8 编码不超过 `72` 字节（满足 bcrypt 安全上限）；不合法返回 HTTP `400`。
  - 唯一性与保留名保护：前置幂等执行 `seed_demo_users(db)`，大小写不敏感拦截 9 个演示保留账号及已存在 `User.username`（含并发 `IntegrityError` 回滚拦截），冲突统一返回 HTTP `409`（`{"code": 409, "message": "用户名已存在，请更换其他用户名", "data": null}`）。
- **请求 Body (JSON)**:
  ```json
  {
    "username": "alice_01",
    "password": "<your-password>"
  }
  ```
- **响应 Data (HTTP 200)**:
  ```json
  {
    "code": 200,
    "message": "success",
    "data": {
      "username": "alice_01",
      "display_name": "alice_01",
      "role": "employee",
      "role_label": "普通员工",
      "department": "综合事务部",
      "department_code": "IT"
    }
  }
  ```

---

### 2.2 会话管理 (Session Management)

> **身份归属隔离约定**：当请求携带 `Authorization: Bearer <access_token>` 时，所有会话接口强制以当前认证用户 `current_user.username` 作为归属边界（忽略外部伪造的 `user_id` 参数），跨用户读写/改名/删除/中断会话返回 HTTP `403`。未携带 Header 时保持无头测试向后兼容。

#### 2.2.1 获取历史会话列表
- **接口路径**：`GET /chat/sessions`
- **功能描述**：按 `updated_at` 倒序获取当前用户未删除的历史会话列表（携带 Bearer Token 时自动按 `current_user.username` 过滤）。
- **请求 Query 参数**:
  - `user_id`: 字符串（无 Token 时的兼容过滤键，默认值 `u_ws_default`）
  - `limit`: 整数，默认值 `50`（1~100）
  - `offset`: 整数，默认值 `0`
- **响应 Data**:
  ```json
  [
    {
      "id": 1,
      "session_id": "sess_9a7d3bf015bd",
      "user_id": "employee",
      "title": "关于采购开发服务器的咨询",
      "is_deleted": false,
      "created_at": "2026-11-16T15:00:00",
      "updated_at": "2026-11-16T15:10:00"
    }
  ]
  ```

#### 2.2.2 创建会话
- **接口路径**：`POST /chat/sessions`
- **功能描述**：新建一条持久化会话；携带 Bearer Token 时强制绑定 `current_user.username`。
- **请求 Body (JSON)**:
  ```json
  {
    "title": "新对话",
    "user_id": "employee"
  }
  ```

#### 2.2.3 获取会话详情消息历史
- **接口路径**：`GET /chat/sessions/{session_id}/messages`
- **功能描述**：按 `(ChatMessage.created_at.asc(), ChatMessage.id.asc())` 复合排序获取当前会话历史消息（含 `thought`、`duration_seconds`、`thought_steps`、`sources`），防止同秒写入乱序；跨用户访问返回 `403`。

#### 2.2.4 重命名与删除会话
- **接口路径**：`PUT /chat/sessions/{session_id}/title`、`DELETE /chat/sessions/{session_id}`
- **功能描述**：重命名或软删除指定会话，携带 Bearer Token 时校验会话归属权，越权返回 `403`。

#### 2.2.5 中止流式生成并清理检查点状态 (`Issue-0092`)
- **接口路径**：`POST /chat/abort`（完整路径：`POST /api/v1/chat/abort`）
- **鉴权与归属要求**：携带 Bearer Token 时，按 `ChatSession.session_id == req.thread_id` 校验归属权，跨用户中止返回 HTTP `403`（无头测试兼容）。
- **功能描述**：HTTP 中止兜底接口，执行三层中断收口：① 通过 `task_manager.aabort_task(thread_id, request_id=..., timeout=0.5)` 按 `request_id` 守卫取消活跃流式任务并同循环短暂等待任务退出（跨循环采用 `call_soon_threadsafe` 无阻塞取消）；② 调用 `cleanup_aborted_thread_checkpoint(..., as_node="generate")` 将检查点状态置为 `status="CANCELLED"`、`current_step="cancelled"`、清空 `ticket_drafts` 及 `ticket_confirm_*` 残留元数据并清除悬挂 `next` 节点状态，避免后续恢复误弹出旧挂起草稿。
- **请求 Body (`ChatAbortRequest` JSON)**:
  ```json
  {
    "thread_id": "sess_a1b2c3d4",
    "request_id": "req_1765971200000_a1b2c3"
  }
  ```
  - `thread_id`：必填，会话/线程 ID。
  - `request_id`：可选（`string | null`，`Issue-0092` 新增）；传入时仅取消并清理匹配的活跃请求，避免竞态误杀新轮次任务。
- **响应 Data (`200 OK`)**:
  ```json
  {
    "status": "SUCCESS",
    "thread_id": "sess_a1b2c3d4",
    "task_cancelled": true,
    "checkpointer_snapshot_saved": true,
    "message": "会话线程 'sess_a1b2c3d4' 已物理成功中断，更新快照为 CANCELLED",
    "request_id": "req_1765971200000_a1b2c3"
  }
  ```
  - 仅当请求携带非空 `request_id` 时响应体附加 `request_id` 字段，原有字段 `status`、`thread_id`、`task_cancelled`、`checkpointer_snapshot_saved`、`message` 保持向后兼容。

#### 2.2.6 回滚会话至指定用户消息并清理检查点 (`Issue-0095`)
- **接口路径**：`POST /chat/sessions/{session_id}/rewind`（完整路径：`POST /api/v1/chat/sessions/{session_id}/rewind`，OpenAPI 全量接口数随本次同步更新为 `47` paths）
- **鉴权与归属/IDOR 保护**：携带 Bearer Token 时强制校验 `ChatSession.user_id == current_user.username`（越权返回 HTTP `403`）；当请求显式传入 `thread_id != session_id` 时，额外校对目标线程对应的 `ChatSession` 归属及检查点 `user_id`/`session_id`，阻断跨用户或跨会话 IDOR 回滚（返回 HTTP `403`）。无头测试（未携带 Token）保持向后兼容。
- **功能描述**：按四阶段并发隔离流程（Phase 1 同步 DB 校验 -> Phase 2 异步检查点归属校验与任务中止 -> Phase 3 同步 DB 截断与提交 -> Phase 4 异步清理检查点，任何 DB 事务/锁均不跨越 `await` 边界）安全回滚会话至指定用户消息以便编辑重发：
  1. 校验会话存在（未软删除）及目标消息归属当前会话且 `role == "user"`；支持正整数或 `"db_msg_<id>"` 解析，拒绝布尔值 `true`/`false`、`<= 0`、前导零或前端临时 ID（如 `msg_u_*`）。
  2. 先通过 `task_manager.aabort_task(..., timeout=0.5)` 中止活跃流式任务，防止旧协程继续写库污染状态。
  3. 在数据库事务中按 `ChatMessage.id >= target_msg.id` 截断目标消息及其后续全部对话记录；**严格保留**已落库的工单（`Ticket`）、审批（`Approval`）、采购（`Purchase`）与反馈（`FeedbackRecord`）等审计表记录，不做级联删除。若截断覆盖首条用户消息或剩余消息为空，同步使用 `new_content.strip()[:30]`（空串回退 `"新对话"`）刷新会话标题。
  4. 调用 `await checkpointer.adelete_thread(thread_id)` 清理持久化表（`lg_checkpoints`、`lg_checkpoint_blobs`、`lg_checkpoint_writes`）及全部命名空间下的 Redis 键（glob 转义 + 前缀校验 + DB 键兜底），并全命名空间递增 `_scope_gen`，确保重发轮次按剩余 DB 历史无污染冷启。
- **请求 Body (`ChatRewindRequest` JSON)**:
  ```json
  {
    "message_id": "db_msg_42",
    "thread_id": "sess_a1b2c3d4",
    "new_content": "修改后的问题文本"
  }
  ```
  - `message_id`（`int | str`，必填）：目标用户消息 ID，匹配 `^(?:db_msg_)?[1-9][0-9]*$`（布尔值及非法格式返回 HTTP `400`）。
  - `thread_id`（`str | null`，可选，`max_length=128`）：默认等于 `session_id`。
  - `new_content`（`str | null`，可选，`max_length=4000`）：仅当首条用户消息被截断时用于刷新会话标题。
- **响应 Data (`ChatRewindResponse`, HTTP `200`)**:
  ```json
  {
    "status": "SUCCESS",
    "session_id": "sess_a1b2c3d4",
    "thread_id": "sess_a1b2c3d4",
    "rewound_from_message_id": "db_msg_42",
    "deleted_count": 3,
    "remaining_count": 2,
    "title": "修改后的问题文本",
    "task_cancelled": false,
    "checkpoint_cleared": true
  }
  ```
- **状态码契约**：
  - `200`：回滚成功。
  - `400`：非法 `message_id` 格式（如 `msg_u_1`、`0`、`-1`、布尔值），或目标消息 `role` 非 `"user"`。
  - `403`：跨用户会话访问，或 `thread_id != session_id` 触发 IDOR 归属校验拦截。
  - `404`：会话不存在/已软删除，或目标消息不存在/不属于该会话。
  - `422`：请求体 JSON Schema 类型或长度校验失败。

---

### 2.3 实时流式通信 (WebSocket)

#### 2.3.1 对话与执行流式管道 (Duplex Websocket)
- **协议地址**：`WS /api/v1/ws/chat/{client_id}?token=<access_token>`（兼容路径说明：`chat_ws` 路由挂载于 `/api/v1` 前缀下）
- **鉴权要求**：推荐在握手 Query `?token=<access_token>` 或 `Authorization: Bearer <token>` 中提供 JWT。若提供无效/过期 Token，服务端下发 `{"type": "error", "status": 401}` 并以关闭码 `4401` 断开；若绑定已有会话但归属其他用户，下发 `{"type": "error", "status": 403}` 拒绝写入。
- **工作流向说明**：
  1. 客户端发送 JSON 格式的用户请求消息（或原生 `abort`/`cancel` 中止控制帧）。
  2. 服务端实时推送各个中间节点状态（Intent Router、Retrieval、Tool Call 等）的事件，并以分片流式输出（Tokens Chunk）最终回复；所有流式输出帧均携带当轮 `request_id` 以支持前端迟到帧围栏。

##### 1. 客户端输入消息 (Client Message Payload)
```json
{
  "message": "请帮我核对研发部 MacBook Pro 采购申请的最新制度标准，并提交审批。",
  "thread_id": "sess_a1b2c3d4",
  "session_id": "sess_a1b2c3d4",
  "request_id": "req_1765971200000_a1b2c3",
  "edit_from_message_id": "db_msg_42",
  "metadata": {
    "data_source": "ERP 采购与供应链",
    "data_source_id": "erp_sap",
    "slash_command": ""
  }
}
```
> **可选 WS 编辑回滚字段 `edit_from_message_id` (`Issue-0095`)**：
> - 非恢复（non-resume）客户端消息可携带可选字段 `"edit_from_message_id": "db_msg_<id>"`（或整型 ID）请求原地编辑重发。
> - 服务端严格在 `validate_input(user_message)` 输入安全护栏校验**之后**才执行共享 `rewind_chat_session(..., skip_request_id=request_id)` 回滚逻辑（不合法/越权提示词绝不截断历史）；失败时下发 `{"type": "error", "status": 400|403|404, ...}` 并立即返回；成功后清理 `_mock_pending_interrupts` 并按剩余 DB 历史与新问题冷启流式生成。
> - 前端标准路径优先调用 `POST /api/v1/chat/sessions/{session_id}/rewind`（失败时保留原对话与编辑器内容），成功后发送不含 `edit_from_message_id` 的干净 WS 对话帧以避免双重回滚。
> **Per-Turn `request_id` 透传与原生 WebSocket 中止帧 (`Issue-0092`)**：
> - **请求追踪标识 `request_id`**：客户端发起对话轮次时可携带 `request_id`（格式如 `req_<timestamp>_<rand>`）；若旧版客户端省略，服务端自动生成 `f"req_{trace_id[:12]}"` 并写入 `metadata["request_id"]`，随后在 `process_ws_chat_stream` 发出的全部下游帧（`start`、`ticket_draft_expired`、`node_start`、`thought_step`、`sources`、`thought`、`token`、`tool_log`、`interrupt`、`ticket_draft_confirm`、`complete`、`cancelled`、`error` 与 `ticket_created`）中原样回传 `"request_id"`，供客户端过滤已中止或过期请求的历史迟到帧。
> - **原生客户端中止控制帧 (`abort` / `cancel`)**：在心跳 `ping` 之后、空消息过滤之前优先处理，支持客户端零 HTTP 等待即时中止：
>   ```json
>   {
>     "type": "abort",
>     "thread_id": "sess_a1b2c3d4",
>     "session_id": "sess_a1b2c3d4",
>     "request_id": "req_1765971200000_a1b2c3"
>   }
>   ```
>   服务端同时接受 `"type": "abort"` 与 `"type": "cancel"`（`request_id` 与 `session_id` 可选向后兼容）。若携带已认证非 `admin` 身份，先通过 `_check_ws_abort_ownership` 校验 `ChatSession` 及检查点归属权（跨用户中止下发 `{"type": "error", "status": 403, "thread_id", "session_id", "message": "无权中止其他用户的会话线程"}`）。校验通过后按 `(thread_id, request_id)` 精确取消活跃流式任务并短暂等待退出（`0.25s`），调用 `task_manager.aabort_task` 与 `cleanup_aborted_thread_checkpoint` 清除悬挂 `next` 状态，并保证每轮中止仅下发单次 `{"type": "cancelled", "thread_id", "session_id", "request_id"?, "message": "Chat generation cancelled by user"}`。
> **数据源与快捷指令元数据契约 (`Issue-0060`)**：
> - `metadata.data_source_id`：支持 `kb_all`（全量企业规章制度库 -> `retrieve`）、`db_mysql`（MySQL 业务台账 -> `tool`）、`erp_sap`（ERP 采购与供应链 -> 按制度咨询/审批/库存动态分流），向后兼容仅传 `metadata.data_source` 名称。
> - `metadata.slash_command`：支持 `/kb`（制度检索）、`/audit`（无提交意图时为角色感知只读待审查询，仅 `manager`/`admin` 可阅全局队列，普通员工与未认证调用严格 fail-closed 拦截；含采购提交意图时路由至 `approval`）、`/help`（功能与快捷指令指引）、`/ticket`（快速建单）。
> - **内部路由、改写、语义抽槽与上下文摘要事件隔离及流式标签/脱敏净化 (`Issue-0060` ~ `Issue-0062`, `Issue-0074`, `Issue-0081`, `Issue-0083`, `Issue-0089`)**：LangGraph 混合认知路由器 (`router`)、多轮上下文 Query 改写器 (`retrieve`)、双层语义槽位提取器 (`tool` / `approval` / `ticket_confirm`)、ReAct 规划器 (`agent`) 与超窗历史异步摘要器 (`context_window.asummarize_overflow_frames`) 的轻量非思考 LLM 调用均已与客户端事件流完全隔离（`callbacks=[]` + `langgraph_node in ("router", "retrieve", "tool", "approval")` / `langgraph_node in ("agent", "ticket_confirm")` / `"internal_router"` / `"internal_rewriter"` / `"internal_slot_extractor"` / `"internal_ticket_draft"` / `"internal_hyde"` / `"internal_agent"` / `"internal_summarizer"` 过滤），绝不向用户流推送内部 JSON，亦不污染 TTFT 首字延迟指标。流式输出侧经 `StreamingAnswerTagFilter` 串联按需前瞻模式 `StreamingSanitizer(window_size=32)` 实时剥离跨 chunk 的 `[RAG/Tool/Chat Answer]:`、`2. [RAG Answer]:`、`[人机协同审批结果]`、`【依据制度】` 行并完成 6 类 PII/密钥跨边界脱敏（未命中敏感前缀时 0 字符滞留即时透传，并在 `on_chain_end("generate")` 即刻 `flush()` 剩余缓冲）。前端不再注入演示用硬编码 `purchase_args`；缺失必填业务参数时后端执行零落库、零 `interrupt()` 自然语言澄清追问，并在下一轮消息中跨轮合并补齐槽位及动态重判 5,000 元审批门槛。
> - **早握手、持久化 Thread 续聊、实时消息 ID 回传与 WS HITL Resume (`Issue-0073` / `Issue-0083` / `Issue-0089` / `Issue-0095`)**：服务端在输入校验与会话归属校验通过后立即下发 `{"type": "start", ...}` 事件；自 `Issue-0095` 起，非恢复轮次只要用户消息完成数据库落库，服务端即在 `start` 帧内附加 `"user_message_id": "db_msg_<id>"` 供前端即时绑定真实数据库 ID（支持发完即暂停后原地编辑重发）：
>   ```json
>   {
>     "type": "start",
>     "thread_id": "sess_a1b2c3d4",
>     "session_id": "sess_a1b2c3d4",
>     "request_id": "req_1765971200000_a1b2c3",
>     "status": "PROCESSING",
>     "user_message_id": "db_msg_42"
>   }
>   ```
>   普通对话帧通过快速 `_has_existing_thread_checkpoint(thread_id)`（仅在存在历史记录时查询 `lg_checkpoints` 索引前缀）探测续聊状态，消除进入 `astream_events` 前重复的 `_get_graph_state()` 调用，若同一 `thread_id` 已有历史检查点仅注入增量消息 `[HumanMessage(content=user_message)]`。若处于大额采购审批挂起态 (`approval`) 或工单草稿确认挂起态 (`ticket_confirm`)，客户端可发送恢复帧：
>   ```json
>   {
>     "type": "resume",
>     "thread_id": "ws_thread_c1",
>     "session_id": "s_ws_c1",
>     "resume": {
>       "action": "confirm",
>       "drafts": [],
>       "comment": ""
>     }
>   }
>   ```
>   其中大额采购审批支持 `action: "approve" | "reject"`，工单草稿确认支持 `action: "confirm" | "edit" | "cancel"`（`edit` 时附带修改后的 `drafts` 数组）；服务端将其转换为 `Command(resume=...)` 从持久化检查点精确续跑（跨服务重启保持有效），并校验会话归属权（越权返回 `{"type": "error", "status": 403}`）。

##### 2. 服务端实时推送事件序列 (Server Message Payloads)

- **意图路由判定状态事件 (Event: `node_intent`)**
  ```json
  {
    "event": "node_intent",
    "intent": "WORKFLOW_PURCHASE",
    "message": "数字员工正在为您规划采购申报流程..."
  }
  ```

- **RAG 检索动作事件 (Event: `node_retrieve`)**
  ```json
  {
    "event": "node_retrieve",
    "status": "searching",
    "message": "正在知识库中匹配《企业IT采购资产明细与合规标准》..."
  }
  ```

- **思考过程与节点进度事件 (Event: `node_start` / `thought_step`, `Issue-0090`)**
  > 面向员工端 `ThoughtLine` 的极简自然语言进度事件（`Issue-0090` 精炼为 4–8 字短语，绝不包含浮点置信度或检索/重排技术术语；WebSocket 帧 Schema 保持不变）：
  - `node_start`：`{"type": "node_start", "node": "<node_name>", "title": "<concise_title>", "thread_id": "...", "session_id": "..."}`
    - 节点文案映射：`router` -> `"理解问题"`、`retrieve` -> `"查阅制度"`、`agent` -> `"拆解任务"`、`tool` -> `"查询数据"`、`approval` -> `"准备审批"`、`ticket_confirm` -> `"整理工单"`、`generate` -> `"组织回复"`，未知节点兜底 `"处理中"`。
  - `thought_step`：仅当检索通过置信度门禁后推送：
    - 补充重检（`retrieval_retried=true`）：`{"type": "thought_step", "step": "rerank_retry", "title": "补充查阅", "thread_id": "...", "session_id": "..."}`
    - 制度参考：`{"type": "thought_step", "step": "rerank", "title": "参考《{doc_name}》", "thread_id": "...", "session_id": "..."}`（文档名缺失时兜底 `"企业制度"`，不拼接置信度数值）。

- **RAG 检索上下文推送 (Event: `sources` / `node_retrieve_result`)**
  - **触发门禁与伪引用消除 (`Issue-0069` / `Issue-0070`)**：仅当 `retrieve` 输出通过 `_is_low_confidence_context(context, min_score=effective_min_score)` 置信度校验时，服务端才会下发 `"type": "thought_step"` (`step="rerank"`)、`"type": "sources"` 事件以及持久化 `ChatMessage.sources`；低置信度拒答时不推送来源卡片。`doc_id` 已彻底移除早期 `SOP-2026-0{idx}` 伪造编号，统一由 `build_traceable_sources()` 构造确定性可追溯标识 `{source_file}::{section_path}::{chunk_id}`（无 `section_path` 时为 `{source_file}::{chunk_id}`，纯 BM25 命中缺少 `chunk_id` 时附加内容 MD5 短摘要）。在 `parent_child_v1` Parent 回填模式下，`snippet` 优先提取胜出 Child 的 `matched_child_content[:180]`，保证高亮摘录精确对应命中的条款句段而非整段 Parent 头部文本。
  ```json
  {
    "type": "sources",
    "sources": [
      {
        "doc_id": "02_PROCUREMENT_采购与供应链合规SOP.md::采购审批分级标准::02_PROCUREMENT_采购与供应链合规SOP.md#chunk_3",
        "title": "《02_PROCUREMENT_采购与供应链合规SOP.md》",
        "source_file": "02_PROCUREMENT_采购与供应链合规SOP.md",
        "section_path": "采购审批分级标准",
        "chunk_id": "02_PROCUREMENT_采购与供应链合规SOP.md#chunk_3",
        "point_id": "9f18c72e-6d4b-5a12-901e-22ab33cd44ef",
        "snippet": "单笔采购金额超过 5,000 元须提交部门主管审批...",
        "tag": "PROCUREMENT",
        "score": 0.892,
        "rerank_score": 0.9412
      }
    ],
    "thread_id": "ws_thread_c1",
    "session_id": "s_ws_c1"
  }
  ```

- **工具执行开始事件 (Event: `node_tool_start`)**
  ```json
  {
    "event": "node_tool_start",
    "tool_name": "query_inventory",
    "arguments": {
      "item_code": "PC-TEST-002"
    }
  }
  ```

- **工具执行完毕事件 (Event: `node_tool_end`)**
  ```json
  {
    "event": "node_tool_end",
    "tool_name": "query_inventory",
    "status": "success",
    "result": {
      "available_quantity": 0,
      "price": 4500.00
    }
  }
  ```

- **流式文本分片事件 (Event: `text_chunk`)**
  ```json
  {
    "event": "text_chunk",
    "delta": "根据"
  }
  ```

- **中途人工审批拦截事件 (Event: `approval_interrupt`)**
  ```json
  {
    "event": "approval_interrupt",
    "approval_id": 182,
    "ticket_id": 10092,
    "message": "由于采购总金额(13,500元)超限，此任务已被挂起，正在向您的主管[张经理]发起审批申请。审批通过后，我将在此为您继续执行。"
  }
  ```

- **工单草稿 HITL 确认挂起事件 (Event: `ticket_draft_confirm`, `Issue-0083` / `Issue-0091` / `Issue-0092`)**
  > 当 LangGraph 在 `ticket_confirm` 节点挂起 `interrupt()` 时下发；自 `Issue-0091` 起统一拦截全部 9 个工单草稿工具（`create_ticket` 及 8 个制度领域工具：`apply_leave`、`apply_attendance_correction`、`apply_hr_workflow`、`request_it_asset`、`apply_finance_special_request`、`submit_procurement_service`、`submit_security_compliance`、`apply_customer_refund`）。自 `Issue-0092` 起，服务端仅当本轮真实进入 `ticket_confirm` 节点且 `trace_id`/`request_id` 均匹配当轮执行时才允许下发本事件（并附带 `"request_id"`），彻底阻断历史遗留悬空 `interrupt` 跨轮透传。用户确认提交前，服务端不向 MySQL `tickets` 表写入任何记录。客户端可据此渲染可编辑单卡或多张复合拆单卡片（保留逐草稿 `requires_approval` 与可选 `source_tool`），再经 `POST /api/v1/tickets/confirm` 或 WS `{type: "resume"}` 唤醒恢复。
  ```json
  {
    "type": "ticket_draft_confirm",
    "thread_id": "ws_thread_c1",
    "session_id": "s_ws_c1",
    "request_id": "req_1765971200000_a1b2c3",
    "drafts": [
      {
        "draft_id": "draft_1",
        "title": "备用显示器借用申请",
        "description": "申请借用备用显示器，请目标部门主管审批并协助安排设备领用。",
        "department": "IT",
        "department_name": "IT运维部",
        "ticket_type": "ASSET_LOAN",
        "ticket_type_label": "设备借用",
        "priority": "P2",
        "requires_approval": true,
        "response_sla": "< 1 小时",
        "resolution_sla": "< 8 小时",
        "sla_action": "分配至值班工程师工单池",
        "sla": {
          "response_sla": "< 1 小时",
          "resolution_sla": "< 8 小时",
          "action": "分配至值班工程师工单池"
        }
      }
    ],
    "editable_fields": ["title", "description", "department", "ticket_type", "priority"],
    "sla_metadata": {},
    "department_options": [{ "code": "IT", "name": "IT运维部" }],
    "ticket_type_options": [
      { "code": "ASSET_LOAN", "label": "设备借用", "requires_approval": true }
    ],
    "priority_options": ["P0", "P1", "P2", "P3", "P4"]
  }
  ```

- **悬空工单确认草稿过期通知事件 (Event: `ticket_draft_expired`, `Issue-0092`)**
  > 当非 `resume` 新对话轮次启动前检测到该 `thread_id` 仍存在未确认的悬空 `__interrupt__` 写入（`_has_pending_interrupt_write`，零额外 `get_state` 开销探测正常轮次）且挂起于 `ticket_confirm`，或流式结束后当轮执行守卫拦截到不匹配当前 `trace_id`/`request_id` 的残余 `ticket_confirm` 状态时，服务端自动清理旧检查点（`ticket_confirm_expired=true` 并推进 `next=()`）并下发本事件通知前端移除对应轮次未确认草稿卡片（启动前清理于 `start` 帧之后立即发送，保证 `start` 始终为首帧）。
  ```json
  {
    "type": "ticket_draft_expired",
    "thread_id": "ws_thread_c1",
    "session_id": "s_ws_c1",
    "request_id": "req_1765971260000_d4e5f6",
    "expired_thread_id": "ws_thread_c1",
    "expired_session_id": "s_ws_c1",
    "expired_request_id": "req_1765971200000_a1b2c3",
    "draft_ids": ["draft_1"],
    "reason": "superseded_by_new_turn",
    "message": "先前的工单确认草稿已过期失效。"
  }
  ```
  - `reason` 枚举：`"superseded_by_new_turn"`（新非恢复轮次启动前过期清理）| `"stale_interrupt_cleared"`（流后当轮守卫拦截清理）。

- **工单创建完成实时通知事件 (Event: `ticket_created`, `Issue-0083` / `Issue-0091`)**
  > 当 `POST /api/v1/tickets/confirm`（`confirm`/`edit`）或 WS `resume` 成功落库创建工单后，由 `notify_ticket_created_realtime()` 推送至绑定该 `thread_id`/`user_id` 的活跃 WebSocket 连接；自 `Issue-0091` 起，非 `resume` 轮次中由直写工具（`grant_system_permission`、`submit_reimbursement` 等）直接写入 MySQL 的工单亦由 `chat_ws.py` 主动广播本事件，驱动前端 `ticketStore` 与 `/tickets` 实时刷新。`message` 经过脱敏清洗，绝不包含 `TICK-` 内部编号、`P0-P4` 优先级或 `SLA` 明细（工单明细由 `tickets[]` 结构化承载）。
  ```json
  {
    "type": "ticket_created",
    "thread_id": "ws_thread_c1",
    "session_id": "s_ws_c1",
    "count": 1,
    "tickets": [
      {
        "ticket_id": "TICK-20261211-1001",
        "title": "备用显示器借用申请",
        "department": "IT",
        "department_name": "IT运维部",
        "ticket_type": "ASSET_LOAN",
        "ticket_type_label": "设备借用",
        "priority": "P2",
        "status": "PENDING_APPROVAL",
        "requires_approval": true
      }
    ],
    "message": "已为您提交工单申请，您可以在「工单中心」随时查看进展。"
  }
  ```

- **最终生成完成事件 (Event: `complete` / `done`)**
  > `Issue-0077` 起服务端主管道在持久化助手消息后下发 `"type": "complete"`（含可选 `"message_id": "db_msg_<id>" | null` 供前端反馈按钮绑定）；`Issue-0081` 起对 `final_answer` 执行 `strip_internal_answer_tags(sanitize_text(...))` 终态去标签净化（并同步去除对话气泡内的工单编号/优先级/SLA 冗余，保留结构化 `sources` 事件与管理员 `/audit` 队列摘要），同时在存在 `metadata["answer_kind"]` 时向后兼容附带可选字段 `answer_kind`（枚举值：`"rag" | "tool" | "approval" | "chat" | "refusal"`）。员工侧 WebSocket 严禁下发 `trace_id`、`faithfulness_score` 或任何内部节点调试信息；`chat_ws.py` `_INTERNAL_WS_METADATA_KEYS` 与 `strip_internal_ws_metadata()` 强制拦截全部内部路由与分类头元数据键（`semantic_top3`、`semantic_shadow`、`semantic_decision`、`semantic_scorer`、`head_version`、`semantic_head_label`、`clarify_route`、`clarify_candidates`）。
  ```json
  {
    "type": "complete",
    "thread_id": "ws_thread_c1",
    "session_id": "s_ws_c1",
    "request_id": "req_1765971200000_a1b2c3",
    "final_answer": "单笔采购金额超过 5,000 元需要提交部门主管审批。",
    "current_step": "completed",
    "message_id": "db_msg_1024",
    "answer_kind": "rag"
  }
  ```

---

### 2.4 知识库管理 (RAG Management)

> **RBAC 权限边界**：`GET /knowledge/status` 与 `GET/POST /knowledge/search` 对已登录全部角色（`employee`、`manager`、`admin`）开放；文档上传（`POST /knowledge/upload`）、文档台账查询（`GET /knowledge/documents`）与全库重建/增量同步（`POST /knowledge/sync`）强制要求 `Depends(require_role([RoleEnum.ADMIN]))`（未认证返回 `401`，非管理员返回 `403`）。

#### 2.4.1 查询知识库向量底座状态
- **接口路径**：`GET /knowledge/status`
- **鉴权要求**：`employee` / `manager` / `admin`（未认证返回 `401`）
- **功能描述**：通过非阻塞 `aget_qdrant_info()` 返回 Qdrant 运行模式、集合名称、点位总数、向量维度、Embedding 引擎与内置/上传文档统计（内部通过 `_QDRANT_CLIENT_LOCK` 协调 `local_storage` 单进程锁，避免阻塞异步事件循环）。

#### 2.4.2 获取已索引知识文档清单（管理员专属）
- **接口路径**：`GET /knowledge/documents`
- **鉴权要求**：仅限 `admin`（非管理员返回 `403`）
- **功能描述**：返回 `docs/sample_kb/` 内置标准制度库与 `backend/data/` 管理员上传文档台账（含分类、格式、体积、切片数、执行模式与最近更新时间）。

#### 2.4.3 上传知识库文档（管理员专属）
- **接口路径**：`POST /knowledge/upload`
- **鉴权要求**：仅限 `admin`（非管理员返回 `403`）
- **功能描述**：接收单文件（白名单 `.md`、`.pdf`、`.docx`、`.xlsx`、`.xls`、`.txt`，防路径穿越、非空且 ≤ 20 MB；PDF 通过 `pdfplumber` + `pymupdf` 解析矢量表格与多栏正文，DOCX 通过 `python-docx` 解析标题层级与合并单元格表格，损坏流返回 HTTP `400` 并清理暂存文件），采用 `parent_child_v1` 分层切片（~256-token Child 建向量与 BM25 索引、~1024-token Parent 上下文绑定 payload，并在覆盖同名文件前清理旧切片）入库；支持同步快速入库（`is_async=false`）与异步入库（`is_async=true`：优先 Celery 队列，Redis/Worker 未启动时自动平滑降级至 FastAPI 后台异步任务队列 `async_fallback`）。入库完成时自动执行 `upsert_kb_catalog_documents`（标记 `source_type="uploaded"`），将新文档标题与章节摘要热刷新至动态知识库目录（`backend/rag/kb_catalog.py`，上传文档优先保留且硬控 `<= 400` tokens），无需修改代码枚举词表即可立即参与 Rewriter/Router 的目录感知检索与改写。
- **Content-Type**: `multipart/form-data`
- **请求参数**:
  - `file`: 二进制文件数据
  - `category`: 可选业务分类（如 `HR`、`PROCUREMENT`、`FINANCE`、`IT`、`SECURITY`、`CS`、`GENERAL`）
  - `is_async`: 布尔值（默认 `false`）
- **响应 Data（同步模式示例）**:
  ```json
  {
    "code": 200,
    "message": "Knowledge document uploaded and indexed successfully",
    "data": {
      "filename": "gpu_quota_policy.md",
      "filepath": "backend/data/gpu_quota_policy.md",
      "size_bytes": 124,
      "category": "IT",
      "chunks_indexed": 1,
      "chunks_count": 1,
      "task_id": "sync-a1b2c3d4e5f6",
      "status": "COMPLETED",
      "execution_mode": "sync",
      "is_async": false,
      "uploader": "admin"
    }
  }
  ```
- **响应 Data（异步/降级模式示例）**:
  ```json
  {
    "code": 200,
    "message": "Async document ingestion task submitted via local fallback queue",
    "data": {
      "filename": "async_policy.pdf",
      "filepath": "backend/data/async_policy.pdf",
      "size_bytes": 48120,
      "category": "PROCUREMENT",
      "task_id": "fb-9f8e7d6c5b4a",
      "status": "SUBMITTED",
      "is_async": true,
      "execution_mode": "async_fallback",
      "fallback_reason": "Redis Broker (localhost:6379) 未在线 (ConnectionRefusedError)，已平滑降级为后台异步队列",
      "uploader": "admin"
    }
  }
  ```

#### 2.4.4 全库索引同步与重建（管理员专属）
- **接口路径**：`POST /knowledge/sync`
- **鉴权要求**：仅限 `admin`（非管理员返回 `403`）
- **请求 Query 参数**:
  - `recreate`: 布尔值（默认 `false`；`true` 时清空重建 Qdrant 集合并重新全量向量化内置库与上传库）
- **功能描述**：重索引 `docs/sample_kb/` 与 `backend/data/` 有效文档，刷新 `HybridRetriever` BM25 索引与动态知识库目录摘要（`refresh_kb_catalog` / `upsert_kb_catalog_documents`），并返回同步自检报告与任务 ID。

#### 2.4.5 混合检索知识库
- **接口路径**：`POST /knowledge/search`、`GET /knowledge/search`
- **鉴权要求**：`employee` / `manager` / `admin`（未认证返回 `401`）
- **功能描述**：执行 Qdrant 稠密检索 + BM25 稀疏检索 + RRF 融合 + Reranker 重排。
- **POST 请求 Body (JSON)**:
  ```json
  {
    "query": "笔记本采购金额上限是多少",
    "top_k": 5,
    "category_filter": "PROCUREMENT"
  }
  ```
- **响应 Data**:
  ```json
  {
    "code": 200,
    "message": "Hybrid retrieval completed",
    "data": {
      "query": "笔记本采购金额上限是多少",
      "count": 1,
      "results": [
        {
          "content": "采购超过 5,000 元需提交主管审批...",
          "metadata": {
            "filename": "02_PROCUREMENT_采购与供应链合规SOP.md",
            "category": "PROCUREMENT",
            "rerank_score": 0.9412
          }
        }
      ]
    }
  }
  ```

---

### 2.5 流程与审批控制 (Workflow & Approval)

> **角色权限边界**：当请求携带 `Authorization: Bearer <access_token>` 时，全局审批查询（`/approval/pending`、`/approval/list`）与审批决策接口（`/approval/action`）严格限制 `manager`（部门主管）或 `admin`（系统管理员）访问；普通员工（`employee`）越权访问返回 HTTP `403`。普通员工可通过专属只读端点 `GET /approval/mine` 追踪本人提交的大额采购审批进度。

#### 2.5.1 获取待审批与全量审批列表
- **接口路径**：`GET /approval/pending`、`GET /approval/list`
- **功能描述**：部门主管或系统管理员获取待处理（`PENDING`）或全部历史审批单据列表，序列化结果包含申请人与审批人署名及审批意见。
- **响应 Data**:
  ```json
  {
    "status": "SUCCESS",
    "count": 1,
    "data": [
      {
        "approval_id": "APP-20261116-1001",
        "thread_id": "sess_8f8b340a24ad",
        "purchase_id": null,
        "ticket_id": null,
        "item_name": "MacBook Pro 16",
        "quantity": 1,
        "unit_price": 22999.0,
        "total_price": 22999.0,
        "department": "采购管理部",
        "reason": "AI 数字人研发高配置要求",
        "status": "PENDING",
        "applicant_username": "emp_rd",
        "applicant_name": "李娜",
        "approver_username": null,
        "approver_name": null,
        "comment": null,
        "created_at": "2026-11-16 15:53:00",
        "updated_at": "2026-11-16 15:53:00"
      }
    ]
  }
  ```

#### 2.5.2 处理审批单 (批准/拒绝)
- **接口路径**：`POST /approval/action`
- **功能描述**：主管或管理员审批同意或驳回，经 `asyncio.to_thread` 非阻塞持久化 `approver_username`、`approver_name`、`comment` 至 `approvals` 表：
  - **采购审批 (`purchase_id` 非空或非 `perm_`/`reimb_` 线程)**：通过 `await graph.aget_state(config)` 与 `await graph.ainvoke(Command(resume={...}), config=config)` 从持久化 LangGraph Checkpointer（`lg_checkpoints`）唤醒对应挂起线程（支持进程重启与图重建后的 `thread_id` 恢复）。审批同意后由真实 MySQL Saga（`execute_procurement_saga`）原子扣减 `inventories.stock`、创建关联 `Ticket`（含 `workflow_logs`）与 `Purchase` 并回填 `Approval.purchase_id` / `ticket_id`（失败时执行 LIFO 逆序补偿并置 `db_status="FAILED"`）；审批驳回时执行幂等 `compensate_rejected_approval()`（仅当存在已关联单据时补偿），并在唤醒后重新读取最新 `Approval` 状态序列化返回 `purchase_id` 与 `ticket_id`（已处理的重复请求同样返回 `ALREADY_PROCESSED` 及对应 `purchase_id`、`ticket_id`）。
  - **非采购直写审批 (`Issue-0091`, `purchase_id is None` 且 `thread_id` 以 `perm_` 或 `reimb_` 开头)**：跳过采购 Saga `Command(resume=...)` 与 `compensate_rejected_approval()`，通过 `asyncio.to_thread(_sync_linked_non_purchase_ticket, ...)` 同步将关联 `Ticket.status` 更新为 `APPROVED` 或 `REJECTED`（不误置为 `CANCELLED`），写入主管审批人、`approved_at` 与 `workflow_logs` 审计记录，使 `/approvals` 与 `/tickets` 状态严格保持一致。
- **请求 Body (JSON)**:
  ```json
  {
    "approval_id": "APP-20261116-1001",
    "action": "approve",
    "comment": "情况属实，予以通过"
  }
  ```
- **响应 Data**:
  ```json
  {
    "status": "SUCCESS",
    "approval_id": "APP-20261116-1001",
    "thread_id": "sess_8f8b340a24ad",
    "purchase_id": "PO-20261116-9A2B1C",
    "ticket_id": "TICK-20261116-4821",
    "action": "approve",
    "approver": "陈志远 (采购管理部 · 部门主管)",
    "db_status": "APPROVED",
    "graph_output": "Resumed"
  }
  ```

#### 2.5.3 获取个人采购审批追踪列表
- **接口路径**：`GET /approval/mine`（完整路径：`GET /api/v1/approval/mine`）
- **鉴权要求**：强制要求有效 JWT Bearer Token（`get_current_user`），对 `employee`、`manager`、`admin` 全角色开放，且仅返回 `applicant_username == current_user.username` 的本人审批单据（按 `created_at` 倒序）。
- **响应 Data**:
  ```json
  {
    "status": "SUCCESS",
    "count": 1,
    "data": [
      {
        "approval_id": "APP-20261202-1002",
        "thread_id": "sess_9a1b2c3d4e5f",
        "purchase_id": "PO-20261202-7C3D4E",
        "ticket_id": "TICK-20261202-3109",
        "item_name": "工作站主机",
        "quantity": 1,
        "unit_price": 12000.0,
        "total_price": 12000.0,
        "department": "采购管理部",
        "reason": "研发算力扩容",
        "status": "APPROVED",
        "applicant_username": "emp_rd",
        "applicant_name": "李娜",
        "approver_username": "manager",
        "approver_name": "陈志远",
        "comment": "预算内准予采购",
        "created_at": "2026-12-02 10:12:00",
        "updated_at": "2026-12-02 10:15:30"
      }
    ]
  }
  ```

---

### 2.6 运维监控与成本分析 (Analytics)

#### 2.6.1 获取 Token 用量与成本看板
- **接口路径**：`GET /analytics/token-usage`
- **功能描述**：按时间窗口（如日、周、月）统计大模型 Token 消耗及美元开销占比。
- **请求 Query 参数**:
  - `start_date`: 格式 `YYYY-MM-DD`
  - `end_date`: 格式 `YYYY-MM-DD`
- **响应 Data**:
  ```json
  {
    "code": 200,
    "message": "success",
    "data": {
      "total_cost_usd": 154.281,
      "total_tokens": 12894100,
      "model_distribution": [
        {
          "model_name": "GPT-4o-Mini",
          "tokens_used": 8942100,
          "cost_usd": 124.52
        },
        {
          "model_name": "Local-Qwen-72B",
          "tokens_used": 3952000,
          "cost_usd": 29.761
        }
      ]
    }
  }
  ```

---

### 2.7 管理员大模型参数与节点配置中心 (Admin Control Plane)

> **严格鉴权与零密钥外泄规范**：本分组全部接口强制要求 `Depends(require_role([RoleEnum.ADMIN]))`；未登录返回 HTTP `401`，普通员工（`employee`）与部门主管（`manager`）越权访问返回 HTTP `403`。所有响应均只返回脱敏后的密钥掩码与布尔配置状态，**严禁回传明文 `LLM_API_KEY` 或 `SECRET_KEY`**。

#### 2.7.1 读取脱敏运行时配置与引擎预设
- **接口路径**：`GET /admin/config`（完整路径：`GET /api/v1/admin/config`，OpenAPI `47` paths `IN_SYNC=True`）
- **功能描述**：读取当前生效的白名单大模型参数、LangGraph / RAG / Reranker 检索重排配置、认知与语义路由策略配置（含 `Issue-0100` `semantic_router_enabled`/`semantic_router_shadow`/`router_clarify_enabled` 及 `Issue-0101` Shadow-Safe 4 项路由治理参数：`router_head_version`、`router_rules_disabled`、`router_semantic_scorer`、`router_hard_case_capture_enabled`）、脱敏凭据状态（含 `api_key_masked`、`rerank_api_key_masked`、`embedding_api_key_masked`，严禁返回明文密钥）、引擎遥测及预设清单。
- **响应 Data**:
  ```json
  {
    "code": 200,
    "message": "管理员运行时配置读取成功",
    "data": {
      "llm_provider": "auto",
      "llm_model": "deepseek-chat",
      "llm_api_base": null,
      "llm_thinking": false,
      "llm_temperature": 0.2,
      "llm_max_tokens": 4096,
      "rag_top_k": 3,
      "rag_min_score": 0.16,
      "rerank_provider": "auto",
      "rerank_model": "BAAI/bge-reranker-v2-m3",
      "rerank_api_base": null,
      "rerank_top_k": 5,
      "rerank_min_score": 0.16,
      "rerank_max_chunks_per_doc": 4,
      "rerank_overlap_tokens": 80,
      "rerank_local_device": "auto",
      "system_prompt_instruction": "",
      "router_llm_enabled": true,
      "router_llm_timeout": 5.0,
      "semantic_router_enabled": false,
      "semantic_router_shadow": true,
      "router_clarify_enabled": false,
      "router_head_version": "",
      "router_rules_disabled": "",
      "router_semantic_scorer": "knn",
      "router_hard_case_capture_enabled": true,
      "query_rewriter_llm_enabled": true,
      "query_rewriter_llm_timeout": 5.0,
      "slot_extractor_llm_enabled": true,
      "slot_extractor_llm_timeout": 5.0,
      "hyde_enabled": true,
      "hyde_llm_timeout": 5.0,
      "unified_cognitive_pass_enabled": true,
      "api_key_configured": false,
      "api_key_masked": "未配置",
      "rerank_api_key_configured": false,
      "rerank_api_key_masked": "未配置",
      "embedding_api_key_configured": false,
      "embedding_api_key_masked": "未配置",
      "jwt_secret_configured": true,
      "jwt_secret_masked": "****** (HS256 已启用保护)",
      "active_engine": "LocalEnterpriseChatModel",
      "updated_at": null,
      "updated_by": null
    }
  }
  ```

#### 2.7.2 更新并热生效白名单参数
- **接口路径**：`PUT /admin/config`（完整路径：`PUT /api/v1/admin/config`）
- **功能描述**：校验并热更新白名单参数（同步刷新内存 `settings`、持久化非密钥字段至 `logs/runtime_config.json`，并立即作用于 `get_chat_llm`、`HybridRetriever`、`Reranker`、`retrieve_node`、`generate_node`、`router_node`、`QueryRewriter`、`HyDEGenerator` 与 `slot_extractor`）。支持只写字段 `llm_api_key` / `clear_api_key` 及重排网关只写字段 `rerank_api_key` / `clear_rerank_api_key`（留空或含 `****` 掩码保留原值，绝不回传明文或写入 `runtime_config.json`）。`rerank_min_score` 与 `rag_min_score` 保持双向同步（`[0.0, 1.0]`，`allow_inf_nan=False`）；`rerank_provider` 支持 `auto | siliconflow | local | lexical_fallback`，`rerank_local_device` 支持 `auto | cuda | cpu`，`rerank_top_k` 范围 `[1, 20]`，`rerank_max_chunks_per_doc` 范围 `[1, 16]`，`rerank_overlap_tokens` 范围 `[0, 512]`。`router_llm_timeout`、`query_rewriter_llm_timeout`、`slot_extractor_llm_timeout`、`hyde_llm_timeout` 默认均为 `5.0` 秒，并强制要求在 `[0.2, 15.0]` 秒合法范围内（越界或非有限浮点返回 `400/422`）；`unified_cognitive_pass_enabled`（默认 `true`）控制是否在 `query_rewriter_llm_enabled` 与 `hyde_enabled` 同时启用时合并 Rewriter 与 HyDE 为单次非思考 JSON 调用。`Issue-0101` 新增 Shadow-Safe 路由治理字段：`router_head_version`（字符串 `<= 64`，默认 `""`，切换 `"v1"` 等或置空回滚 kNN）、`router_rules_disabled`（字符串 `<= 1000`，默认 `""`，逗号分隔可瘦身 Tier 1B 规则名，绝对保护规则自动忽略）、`router_semantic_scorer`（枚举 `"knn" | "head" | "blend"`，默认 `"knn"`，非法值返回 `400/422`）、`router_hard_case_capture_enabled`（布尔，默认 `true`，控制 4 类难例信号是否写入 `route_hard_cases`）。
- **请求 Body (JSON)**:
  ```json
  {
    "llm_provider": "ollama",
    "llm_model": "qwen3.5:2b",
    "llm_api_base": "http://127.0.0.1:11434",
    "llm_thinking": true,
    "llm_temperature": 0.25,
    "llm_max_tokens": 4096,
    "rag_top_k": 5,
    "rag_min_score": 0.24,
    "rerank_provider": "auto",
    "rerank_model": "BAAI/bge-reranker-v2-m3",
    "rerank_api_base": "https://api.siliconflow.cn/v1",
    "rerank_top_k": 5,
    "rerank_min_score": 0.24,
    "rerank_max_chunks_per_doc": 4,
    "rerank_overlap_tokens": 80,
    "rerank_local_device": "auto",
    "system_prompt_instruction": "涉及报销与采购金额时须列出审批层级。",
    "router_llm_enabled": true,
    "router_llm_timeout": 5.0,
    "semantic_router_enabled": false,
    "semantic_router_shadow": true,
    "router_clarify_enabled": false,
    "router_head_version": "",
    "router_rules_disabled": "",
    "router_semantic_scorer": "knn",
    "router_hard_case_capture_enabled": true,
    "query_rewriter_llm_enabled": true,
    "query_rewriter_llm_timeout": 5.0,
    "slot_extractor_llm_enabled": true,
    "slot_extractor_llm_timeout": 5.0,
    "hyde_enabled": true,
    "hyde_llm_timeout": 5.0,
    "unified_cognitive_pass_enabled": true
  }
  ```

#### 2.7.3 恢复启动基线默认配置
- **接口路径**：`POST /admin/config/reset`
- **功能描述**：将全部运行时白名单参数（含 `rerank_*` 配置、`5.0s` 认知超时基线与 `unified_cognitive_pass_enabled: true`）以及 `LLM_API_KEY` / `RERANK_API_KEY` 恢复至进程启动期基线值，并清理 `logs/runtime_config.json` 覆盖文件。

#### 2.7.4 非破坏性连通性探活测试
- **接口路径**：`POST /admin/config/probe`
- **功能描述**：针对当前或表单预览的 `llm_provider`、`llm_model`、`llm_api_base`、`llm_thinking` 执行非破坏性连通性探活（Ollama `/api/tags`、OpenAI 兼容 `/models` 或离线 `local_fallback`），并返回本地 Qdrant 向量集合健康点数与延迟毫秒数。

---

### 2.8 管理员知识入库与异步任务中心 (Admin Tasks Center)

> **严格鉴权规范**：本分组全部接口强制要求 `Depends(require_role([RoleEnum.ADMIN]))`；未认证返回 HTTP `401`，`employee` / `manager` 越权返回 HTTP `403`。状态查询自动兼容 Celery `AsyncResult` 与本地线程安全台账 `logs/knowledge_tasks_ledger.json`，Redis 离线时不报错崩溃。

#### 2.8.1 获取近期文档入库与同步任务台账
- **接口路径**：`GET /tasks`
- **请求 Query 参数**:
  - `limit`: 整数（1~100，默认 `30`）
- **响应 Data**:
  ```json
  {
    "code": 200,
    "message": "Tasks ledger retrieved successfully",
    "data": {
      "tasks": [],
      "summary": {
        "total": 2,
        "running": 0,
        "completed": 2,
        "failed": 0
      },
      "celery_eager_mode": false
    }
  }
  ```

#### 2.8.2 查询单个异步/同步任务进度与 5 阶段明细
- **接口路径**：`GET /tasks/{task_id}/status`
- **功能描述**：返回单条任务状态（`PENDING` / `PROGRESS` / `SUCCESS` / `FAILURE`）、当前阶段（`QUEUED` / `PARSING` / `CHUNKING` / `INDEXING` / `COMPLETED` / `FAILED`）、百分比进度与 5 阶段 `steps` 数组（供前端 `@vue-bits/StatusMark` 渲染）。
- **响应 Data**:
  ```json
  {
    "code": 200,
    "message": "Task 'sync-a1b2c3d4e5f6' status retrieved",
    "data": {
      "task_id": "sync-a1b2c3d4e5f6",
      "status": "SUCCESS",
      "stage": "COMPLETED",
      "stage_label": "向量入库与索引刷新完成",
      "ready": true,
      "successful": true,
      "progress": { "current": 100, "total": 100 },
      "steps": [
        { "key": "QUEUED", "label": "任务排队", "status": "success" },
        { "key": "PARSING", "label": "文档解析", "status": "success" },
        { "key": "CHUNKING", "label": "语义切片", "status": "success" },
        { "key": "INDEXING", "label": "向量入库", "status": "success" },
        { "key": "COMPLETED", "label": "完成入库", "status": "success" }
      ]
    }
  }
  ```

---

### 2.9 管理员系统遥测、工具审计与 SLA 监控看板 (Admin Monitoring & SLA)

> **严格鉴权与零密钥外泄规范**：本分组接口强制要求 `Depends(require_role([RoleEnum.ADMIN]))`；未认证返回 HTTP `401`，普通员工（`employee`）与部门主管（`manager`）越权访问返回 HTTP `403`。所有响应均只返回脱敏后的密钥掩码（`api_key_masked`）与脱敏工具审计摘要（自动抹除 `sk-*` / `Bearer *` 凭据片段），**严禁回传明文 `LLM_API_KEY` 或 `SECRET_KEY`**。

#### 2.9.1 获取系统遥测、工具审计与 P0~P4 SLA 监控全景
- **接口路径**：`GET /admin/monitoring/overview`
- **功能描述**：在读取前执行轻量非阻塞队列刷盘（`flush_telemetry_queue(0.15)`），基于 MySQL 8.4 持久化遥测表（`telemetry_events`、`trace_records`、`knowledge_task_records`）与业务 ORM 表按域优先聚合系统全景指标（防与 Prometheus 计数器重复累加；仅当指定域在 DB 为 `0` 行且 `window == "all"` 时回退内存/Prometheus 快照；`active_websocket_connections`、`celery_queue_depth`、`system_health` 与 `cognitive.catalog` 始终读取实时态）。包含：实时组件健康探针（`llm_engine.status` 在远程/Ollama 就绪时返回 `"READY"`，在 `LocalEnterpriseChatModel` 兜底态如实返回 `"FALLBACK"`，不改变 `overall_status = mysql_ok and redis_ok and qdrant_ok` 规则）、持久化状态元数据 `telemetry.persistence`、Token 与 Prefix Cache 命中率、Redis `SemanticPromptCache` 命中率、5 档 TTFT 分桶、`ToolRegistry` 工具审计、认知链路遥测 `telemetry.cognitive`（含历史回溯层级 `tier_historical` -> `"历史回溯"`）、白盒追踪 `telemetry.tracing`、忠实度质检 `telemetry.faithfulness`（含 `recent_alerts`）以及严格对齐 `departments.py` 口径（`extract_latest_transfer_at` 转单重置锚点、`resolved_at`/`closed_at` 闭环履约判定、单列 `cancelled_tickets` / `sla_state="已取消"`）的 P0~P4 工单 SLA 统计。
- **请求 Query 参数**:
  - `window`: 枚举字符串（`all` | `24h` | `7d` | `30d`，默认 `all`），对 `telemetry_events`、`trace_records`、`ChatSession`、`ChatMessage`、`Approval` 与 `Ticket` 统一执行时间窗口切片过滤
  - `audit_limit`: 整数（1~100，默认 `20`），控制返回的近期工具调用安全审计流水与认知决策/改写样本条数
  - `ticket_limit`: 整数（1~100，默认 `20`），控制返回的近期企业服务工单台账条数
- **响应 Data**:
  ```json
  {
    "code": 200,
    "message": "系统遥测、工具审计与 SLA 监控全景已加载",
    "data": {
      "generated_at": "2026-12-23T08:00:00+00:00",
      "operator": {
        "username": "admin",
        "display_name": "周明辉",
        "role": "admin",
        "department": "IT 系统管理部"
      },
      "system_health": {
        "overall_status": "DEGRADED",
        "components": [],
        "llm_engine": {
          "provider": "ollama",
          "model": "qwen3.5:2b",
          "active_engine": "NativeOllamaChatModel",
          "status": "READY",
          "thinking": false,
          "has_api_key": true,
          "api_key_masked": "**** (已配置)",
          "endpoint": "http://127.0.0.1:11434"
        },
        "qdrant": {
          "status": "healthy",
          "client_mode": "local_storage",
          "collection_name": "enterprise_knowledge",
          "points_count": 82,
          "vector_size": 1024,
          "dimension_aligned": true,
          "embedding_fingerprint": "siliconflow:BAAI/bge-m3:1024"
        },
        "active_ingestion_tasks": 0
      },
      "telemetry": {
        "persistence": {
          "backend": "mysql",
          "window": "all",
          "window_start": null,
          "event_count": 45,
          "trace_count": 24,
          "backfilled_event_count": 44,
          "last_event_at": "2026-12-23T07:55:59+00:00"
        },
        "active_websocket_connections": 0,
        "celery_queue_depth": 0,
        "tokens": {
          "input_tokens": 0,
          "output_tokens": 0,
          "cached_tokens": 0,
          "prefix_cache_hit_rate_percent": 0.0,
          "total_tokens": 0,
          "by_model": []
        },
        "prompt_cache": {
          "hits": 0,
          "misses": 0,
          "total_lookups": 0,
          "hit_rate_percent": 0.0,
          "cached_tokens": 0,
          "prefix_cache_rate_percent": 0.0
        },
        "ttft": { "total_observations": 0, "avg_ms": 0.0, "buckets": [] },
        "tools": { "registered_count": 16, "total_calls": 0, "success_calls": 0, "error_calls": 0, "success_rate_percent": 0.0, "by_tool": [], "recent_audits": [] },
        "cognitive": {
          "routing": {
            "total_routed": 0,
            "compound_count": 0,
            "llm_fallback_count": 0,
            "by_intent": [],
            "by_tier": [
              { "tier": "tier_historical", "label": "历史回溯", "count": 22 }
            ],
            "recent_decisions": []
          },
          "rewriting": {
            "total_rewrites": 0,
            "llm_rewrite_count": 0,
            "deterministic_count": 0,
            "coreference_resolved_count": 0,
            "fallback_count": 0,
            "unified_pass_count": 0,
            "unified_pass_rate_percent": 0.0,
            "llm_hit_rate_percent": 0.0,
            "fallback_rate_percent": 0.0,
            "avg_latency_ms": 0.0,
            "by_domain": [],
            "recent_samples": []
          },
          "slots": {
            "total_extractions": 0,
            "complete_count": 0,
            "clarification_count": 0,
            "hybrid_llm_count": 0,
            "multi_turn_merge_count": 0
          },
          "hyde": {
            "total_generations": 0,
            "llm_count": 0,
            "deterministic_count": 0,
            "disabled_count": 0,
            "cache_hit_count": 0,
            "cache_hit_rate_percent": 0.0,
            "fallback_count": 0,
            "unified_pass_count": 0,
            "unified_pass_rate_percent": 0.0,
            "llm_hit_rate_percent": 0.0,
            "fallback_rate_percent": 0.0,
            "avg_latency_ms": 0.0,
            "by_domain": [
              { "domain": "IT", "count": 0 },
              { "domain": "HR", "count": 0 },
              { "domain": "FINANCE", "count": 0 },
              { "domain": "PROCUREMENT", "count": 0 },
              { "domain": "SECURITY", "count": 0 },
              { "domain": "CS", "count": 0 },
              { "domain": "GENERAL", "count": 0 }
            ],
            "recent_samples": []
          },
          "catalog": {
            "version": 1,
            "doc_count": 6,
            "builtin_count": 6,
            "uploaded_count": 0,
            "estimated_tokens": 280,
            "updated_at": "2026-12-01T10:44:45+00:00"
          }
        },
        "tracing": {
          "otel_enabled": true,
          "otel_configured": false,
          "langfuse_enabled": true,
          "langfuse_configured": false,
          "langfuse_host": "http://localhost:3000",
          "total_traces": 0,
          "recent_traces": [
            {
              "trace_id": "tr_9a8b7c6d5e4f",
              "session_id": "sess_a1b2c3d4",
              "intent": "retrieve",
              "total_latency_ms": 412.5,
              "top_rerank_score": 0.912,
              "cached_tokens": 512,
              "cache_hit": true,
              "node_count": 3,
              "faithfulness_score": 0.92,
              "faithfulness_alert": false,
              "timestamp": "2026-12-07T10:00:00+00:00"
            }
          ]
        },
        "faithfulness": {
          "sampling_enabled": true,
          "sampling_rate": 0.25,
          "alert_threshold": 0.7,
          "total_sampled": 0,
          "low_score_alerts": 0,
          "alert_rate_percent": 0.0,
          "avg_score": 0.0,
          "recent_samples": [],
          "recent_alerts": []
        }
      },
      "business": {
        "chat": { "active_sessions": 0, "total_sessions": 0, "total_messages": 0, "user_messages": 0, "assistant_messages": 0, "avg_thinking_seconds": 0.0 },
        "approvals": { "pending_count": 0, "approved_count": 0, "rejected_count": 0, "closed_count": 0, "total_count": 0, "closure_rate_percent": 0.0 },
        "sla": { "total_tickets": 0, "open_tickets": 0, "closed_tickets": 0, "cancelled_tickets": 0, "breached_tickets": 0, "overall_compliance_percent": 100.0, "tiers": [], "recent_tickets": [] }
      }
    }
  }
  ```

---

### 2.10 多部门闭环工单协同中心 (Multi-Department Closed-Loop Tickets)

> **六大规范制度域与严格 RBAC 隔离约定 (`Issue-0067` / `Issue-0091`)**：
> - **规范受理部门 (`CANONICAL_DEPARTMENTS`)**：`IT`（IT运维部）、`HR`（行政人事部）、`PROCUREMENT`（采购管理部）、`FINANCE`（财务部）、`SECURITY`（信息安全与合规部）、`CS`（客户服务部）。
> - **10 类工单类型 (`TICKET_TYPE_REGISTRY`)**：`ASSET_LOAN`（设备借用，`requires_approval=True`）、`REPAIR`（故障报修，`False`）、`HR_SERVICE`（行政人事，`False`）、`LEAVE_REQUEST`（请休假申请，`HR`，`True`，`Issue-0091` 新增）、`ATTENDANCE_CORRECTION`（考勤补卡，`HR`，`True`，`Issue-0091` 新增）、`FINANCE_REQUEST`（财务特批，`True`）、`SECURITY_REVIEW`（安全合规，`True`）、`CS_SUPPORT`（客户售后，`False`）、`PROCUREMENT_SERVICE`（采购验收，`True`）、`GENERAL`（通用工单，`False`）。
> - **闭环状态机 (`TRANSITION_TABLE`)**：
>   - `PENDING_APPROVAL` --(`approve`/`reject`/`cancel`/`transfer`)--> `APPROVED` / `REJECTED` / `CANCELLED` / (`PENDING_APPROVAL` | `OPEN`)
>   - `OPEN` / `APPROVED` / `REOPENED` --(`start`/`resolve`/`cancel`/`transfer`)--> `IN_PROGRESS` / `RESOLVED` / `CANCELLED` / (`PENDING_APPROVAL` | `OPEN`)
>   - `IN_PROGRESS` --(`resolve`/`cancel`/`transfer`)--> `RESOLVED` / `CANCELLED` / (`PENDING_APPROVAL` | `OPEN`)
>   - `RESOLVED` --(`close`/`reopen`/`cancel`)--> `CLOSED` / `REOPENED` / `CANCELLED`
>   - `CLOSED` --(`reopen`)--> `REOPENED`（`RESOLVED`、`CLOSED`、`REJECTED` 与 `CANCELLED` 终态严禁执行 `transfer`，调用返回 HTTP `400`）
> - **权限边界**：`employee` 仅可查看与操作本人发起的工单（允许 `close`/`reopen`/`cancel` 及本人未终结工单的 `transfer`，执行 `approve`/`reject`/`start`/`resolve` 返回 HTTP `403`）；当前被指派的处理人（`assignee_username == user.username`）可通过 `_can_view_ticket` / `scope="auto"` 查看并执行 `transfer`（转单清空指派后即丧失处理人视角）；`manager` 仅可审批/受理/转派本部门工单及追踪本人提交工单，跨部门查询详情或执行操作返回 HTTP `403`；`admin` 拥有跨部门全量只读与操作权限；未携带 Bearer Token 的无头测试保持向后兼容。

#### 2.10.1 获取闭环工单列表
- **接口路径**：`GET /tickets`（完整路径：`GET /api/v1/tickets`）
- **请求 Query 参数**:
  - `scope`：视图范围（`auto|mine|department|all`，默认 `auto`）
  - `status`：状态筛选（支持逗号分隔多状态，如 `PENDING_APPROVAL,OPEN`）
  - `department`：部门代码或别名筛选（如 `IT`、`FINANCE`）
  - `ticket_type`：工单类型筛选（如 `ASSET_LOAN`、`REPAIR`）
  - `priority`：优先级筛选（`P0`~`P4`）
  - `q`：关键词检索（匹配 `ticket_id`、`title`、`description`、`applicant_name`、`applicant_username`）
  - `limit`（`1~200`，默认 `50`）、`offset`（`>= 0`，默认 `0`）
- **响应 Data**:
  ```json
  {
    "status": "SUCCESS",
    "count": 1,
    "total": 1,
    "data": [
      {
        "ticket_id": "TICK-20261202-1001",
        "title": "申请借用备用笔记本电脑",
        "description": "出差参会需要借用备用 MacBook 一台，预计使用 5 天",
        "ticket_type": "ASSET_LOAN",
        "ticket_type_label": "设备借用",
        "requires_approval": true,
        "priority": "P2",
        "department": "IT",
        "department_name": "IT运维部",
        "status": "PENDING_APPROVAL",
        "status_label": "待审批",
        "applicant_username": "emp_rd",
        "applicant_name": "李娜",
        "applicant_department": "研发部",
        "assignee_username": null,
        "assignee_name": null,
        "reviewer_username": null,
        "reviewer_name": null,
        "review_comment": null,
        "resolution_note": null,
        "response_sla": "< 1 小时",
        "resolution_sla": "< 8 小时",
        "action_taken": "分配至值班工程师工单池",
        "workflow_logs": [
          {
            "action": "create",
            "from_status": null,
            "to_status": "PENDING_APPROVAL",
            "actor_username": "emp_rd",
            "actor_name": "李娜",
            "actor_role": "employee",
            "comment": "已提交设备借用申请至IT运维部，等待主管审批",
            "timestamp": "2026-12-02 10:00:00"
          }
        ],
        "allowed_actions": ["cancel", "transfer"],
        "approved_at": null,
        "started_at": null,
        "resolved_at": null,
        "closed_at": null,
        "last_transferred_at": null,
        "created_at": "2026-12-02 10:00:00",
        "updated_at": "2026-12-02 10:00:00",
        "sla_response_deadline": "2026-12-02T11:00:00Z",
        "sla_resolve_deadline": "2026-12-02T18:00:00Z",
        "sla_server_now": "2026-12-02T10:05:00Z",
        "sla_total_seconds": 3600,
        "sla_response_total_seconds": 3600,
        "sla_resolve_total_seconds": 28800,
        "sla_stage": "response",
        "sla_is_overdue": false
      }
    ],
    "departments": [],
    "ticket_types": []
  }
  ```

> **标准 SLA 倒计时基准字段约定 (`Issue-0085` & `Issue-0088`)**：
> - 上述 8 个 SLA 字段由 `backend/core/departments.py :: compute_ticket_sla_fields(..., sla_anchor_at=None)` 统一计算，并在 `GET /api/v1/tickets`、`GET /api/v1/tickets/{ticket_id}`、`POST /api/v1/tickets`、`POST /api/v1/tickets/{ticket_id}/action` 的 `TicketItem` 以及 `MockOAAdapter.create_ticket`（含 WS `ticket_created` 载荷）中保持一致输出（零 ORM 变更）。
> - **零迁移转单倒计时重置 (`sla_anchor_at`, `Issue-0088`)**：`extract_latest_transfer_at(workflow_logs)` 从 `workflow_logs` 逆序提取最新 `action == "transfer"` 节点的 UTC 时间作为 `sla_anchor_at`（序列化同时输出 `last_transferred_at`）；若存在转单锚点，则响应截止时间与未开工解决截止时间以 `max(created_at, sla_anchor_at)` 为起算基准（完整保留原始 `created_at` 不变，避免旧单跨部门/跨类型转单后立即误判超时）。
> - **UTC `Z` 时钟对齐**：`sla_response_deadline`、`sla_resolve_deadline`、`sla_server_now` 与 `last_transferred_at` 均将数据库 naive UTC 时间戳强制视为 UTC（aware 时间戳归一化至 UTC），统一以 `%Y-%m-%dT%H:%M:%SZ` 输出，消除浏览器 UTC+8 本地解析产生的 8 小时偏移。
> - **优先级基准秒数 (`TICKET_SLA_DURATIONS`)**：`P0` (`300s / 1800s`)、`P1` (`900s / 7200s`)、`P2` (`3600s / 28800s`)、`P3` (`14400s / 86400s`，未知优先级兜底)、`P4` (`28800s / 172800s`)。
> - **阶段与超时判定**：`sla_stage` 取值 `response`（响应阶段，如 `PENDING_APPROVAL`/`OPEN`/`APPROVED`）、`resolve`（解决阶段，如 `IN_PROGRESS`/`REOPENED`）、`completed`（终态 `RESOLVED`/`CLOSED`/`REJECTED`）或 `cancelled`（`CANCELLED`）；`sla_total_seconds` 对应当前阶段总秒数，`sla_is_overdue` 标明是否已超过当前阶段截止时间（终态与取消态恒为 `false`）。

#### 2.10.2 获取工单统计看板
- **接口路径**：`GET /tickets/stats`（完整路径：`GET /api/v1/tickets/stats`）
- **请求 Query 参数**: `scope`（`auto|mine|department|all`，默认 `auto`）
- **响应 Data**:
  ```json
  {
    "status": "SUCCESS",
    "data": {
      "total": 12,
      "pending_approval": 2,
      "open": 3,
      "approved": 1,
      "in_progress": 2,
      "reopened": 0,
      "resolved": 1,
      "closed": 2,
      "rejected": 1,
      "cancelled": 0,
      "active_count": 8,
      "by_department": {
        "IT": 4,
        "HR": 2,
        "PROCUREMENT": 2,
        "FINANCE": 2,
        "SECURITY": 1,
        "CS": 1
      }
    }
  }
  ```

#### 2.10.3 获取工单详情
- **接口路径**：`GET /tickets/{ticket_id}`（完整路径：`GET /api/v1/tickets/{ticket_id}`）
- **功能描述**：按 `_can_view_ticket` 校验可见性（未找到返回 `404`，跨部门或非本人无权查看返回 `403`），返回包含完整 `workflow_logs` 与动态 `allowed_actions` 的工单对象。

#### 2.10.4 创建闭环服务工单
- **接口路径**：`POST /tickets`（完整路径：`GET/POST /api/v1/tickets`）
- **请求 Body (JSON)**:
  ```json
  {
    "title": "申请借用备用笔记本电脑",
    "description": "出差参会需要借用备用笔记本一台，周期 5 天",
    "department": "IT",
    "ticket_type": "ASSET_LOAN",
    "priority": "P2",
    "requires_approval": null
  }
  ```
- **功能描述**：结合 `resolve_ticket_creation_fields()` 规范化六大部门代码与工单类型，自动绑定当前认证用户 `applicant_username`/`applicant_name`/`applicant_department`，按 `requires_approval` 决定初始状态为 `PENDING_APPROVAL` 或 `OPEN` 并初始化 `workflow_logs` 审计轨迹。

#### 2.10.5 执行工单闭环状态流转（含跨类型/跨部门转移 `transfer`）
- **接口路径**：`POST /tickets/{ticket_id}/action`（完整路径：`POST /api/v1/tickets/{ticket_id}/action`）
- **请求 Body (`TicketActionPayload` JSON)**:
  - 常规状态流转示例：
    ```json
    {
      "action": "approve",
      "comment": "同意借用备用机，请按期归还",
      "assignee_username": "mgr_it"
    }
    ```
  - 转移工单示例（`action="transfer"`，`Issue-0088`）：
    ```json
    {
      "action": "transfer",
      "target_ticket_type": "REPAIR",
      "target_department": "IT",
      "target_priority": "P2",
      "comment": "备用机暂无库存，转为设备故障报修处理"
    }
    ```
  - `action` 支持：`approve`、`reject`、`start`、`resolve`、`close`、`reopen`、`cancel`、`transfer`。
  - **可选转移参数（向后 100% 兼容原有请求体）**：
    - `target_ticket_type`（可选 `str | null`）：目标工单类型（`TICKET_TYPE_REGISTRY` 合法枚举，缺省沿用原类型；非法值返回 HTTP `400`）。
    - `target_department`（可选 `str | null`）：目标受理部门（`CANONICAL_DEPARTMENTS` 或别名，缺省且 `target_ticket_type` 变化时自动联动该类型默认负责部门，否则沿用原部门；非法值返回 HTTP `400`）。
    - `target_priority`（可选 `str | null`）：目标优先级（`P0`~`P4`，缺省沿用原优先级；非法值返回 HTTP `400`）。
  - **转移语义、旧字段清理与错误码**：
    - 允许全部 5 个非终态（`PENDING_APPROVAL`、`OPEN`、`APPROVED`、`IN_PROGRESS`、`REOPENED`）执行 `transfer`；4 个终态（`RESOLVED`、`CLOSED`、`CANCELLED`、`REJECTED`）严禁转单，返回 HTTP `400`。
    - `target_ticket_type` 与 `target_department` 均未实质变化时拦截空转单，返回 HTTP `400`（`"转单时目标工单类型或目标受理部门至少需变更一项"`）。
    - 保留原 `ticket_id`、`created_at` 与历史 `workflow_logs`；按目标类型重算 `requires_approval` 与新状态（需审批入 `PENDING_APPROVAL`，免审批直达 `OPEN`），同步更新 `response_sla` / `resolution_sla` / `action_taken`；自动清理失效的旧指派/审批/解决字段（`assignee_username`、`assignee_name`、`reviewer_username`、`reviewer_name`、`review_comment`、`resolution_note`、`approved_at`、`started_at`、`resolved_at`、`closed_at` 置 `null`）。
    - 在 `workflow_logs` 追加结构化 `transfer` 节点（含 `from_status`、`to_status`、`from_type`、`to_type`、`from_type_label`、`to_type_label`、`from_department`、`to_department`、`from_department_name`、`to_department_name`、`from_priority`、`to_priority`、`actor_username`、`actor_name`、`actor_role`、`reason`、`comment`、`timestamp`、`timestamp_utc`），并在序列化响应输出 `last_transferred_at`（UTC `Z`）与基于 `sla_anchor_at` 重算的 8 项倒计时字段。
    - **RBAC 权限校验**：仅允许 `admin`、当前所属部门 `manager`、当前指派处理人（`assignee_username == user.username`）与工单申请人本人（仅限非终态）执行 `transfer`（无头测试 `user=None` 保持兼容）；无关部门主管或非本人/非处理人员工越权操作返回 HTTP `403`。
- **响应 Data (`200 OK`)**:
  ```json
  {
    "status": "SUCCESS",
    "ticket_id": "TICK-20261215-1001",
    "action": "transfer",
    "previous_status": "PENDING_APPROVAL",
    "current_status": "OPEN",
    "data": {
      "ticket_id": "TICK-20261215-1001",
      "ticket_type": "REPAIR",
      "ticket_type_label": "故障报修",
      "requires_approval": false,
      "priority": "P2",
      "department": "IT",
      "department_name": "IT运维部",
      "status": "OPEN",
      "status_label": "待受理",
      "assignee_username": null,
      "approved_at": null,
      "started_at": null,
      "last_transferred_at": "2026-12-15T05:40:00Z",
      "sla_response_deadline": "2026-12-15T06:40:00Z",
      "sla_resolve_deadline": "2026-12-15T13:40:00Z",
      "sla_server_now": "2026-12-15T05:40:00Z",
      "sla_stage": "response",
      "sla_is_overdue": false,
      "allowed_actions": ["cancel", "transfer"],
      "workflow_logs": [
        {
          "action": "transfer",
          "from_status": "PENDING_APPROVAL",
          "to_status": "OPEN",
          "from_type": "ASSET_LOAN",
          "to_type": "REPAIR",
          "from_type_label": "设备借用",
          "to_type_label": "故障报修",
          "from_department": "IT",
          "to_department": "IT",
          "from_department_name": "IT运维部",
          "to_department_name": "IT运维部",
          "from_priority": "P2",
          "to_priority": "P2",
          "actor_username": "mgr_it",
          "actor_name": "张伟",
          "actor_role": "manager",
          "reason": "备用机暂无库存，转为设备故障报修处理",
          "comment": "由IT运维部（设备借用）转移至IT运维部（故障报修）：备用机暂无库存，转为设备故障报修处理",
          "timestamp": "2026-12-15 05:40:00",
          "timestamp_utc": "2026-12-15T05:40:00Z"
        }
      ]
    }
  }
  ```

#### 2.10.6 确认、修改或取消工单草稿（HITL Resume，`Issue-0083`）
- **接口路径**：`POST /tickets/confirm`（完整路径：`POST /api/v1/tickets/confirm`）
- **鉴权与归属要求**：强制要求已认证用户（未认证返回 `401`）。校验 `state_snapshot.next == ("ticket_confirm",)`（未找到草稿返回 `404`，非确认阶段返回 `400`）；非 `admin` 用户严禁跨人操作其他用户的 `thread_id` 或 `ChatSession`（越权返回 `403`）。
- **功能描述**：通过 `Command(resume=...)` 恢复挂起中的 `ticket_confirm` 状态机：
  - `action="cancel"`：0 写入 MySQL `tickets`，持久化自然语言取消回执并返回 `count=0`、`tickets=[]`。
  - `action="confirm"` / `"edit"`：校验 `department`、`ticket_type`、`priority` 均取值于 `backend/core/departments.py` 规范集合（非法值、空标题/超 200 字、空描述或 `edit` 空草稿列表均返回 `400`），按当前认证用户身份真实落库创建 1 至 N 张工单，持久化去噪后的助手 `ChatMessage`（绝不含 `TICK-`、`P0-P4` 或 `SLA` 字样），推送 WS `ticket_created` 实时事件并异步非致命触发 `ticket.created` Webhook。
- **请求 Body (JSON)**:
  ```json
  {
    "thread_id": "ws_thread_c1",
    "action": "edit",
    "drafts": [
      {
        "draft_id": "draft_1",
        "title": "备用显示器借用申请",
        "description": "主显示器故障，申请临时借用一台备用显示器保障日常办公。",
        "department": "IT",
        "ticket_type": "ASSET_LOAN",
        "priority": "P2",
        "requires_approval": true
      }
    ],
    "comment": "确认提交"
  }
  ```
- **响应 Data**:
  ```json
  {
    "status": "SUCCESS",
    "action": "edit",
    "thread_id": "ws_thread_c1",
    "message": "已为您提交备用显示器借用申请。您可以在「工单中心」随时查看最新进度。",
    "count": 1,
    "tickets": [
      {
        "ticket_id": "TICK-20261211-1001",
        "title": "备用显示器借用申请",
        "department": "IT",
        "ticket_type": "ASSET_LOAN",
        "priority": "P2",
        "status": "PENDING_APPROVAL"
      }
    ],
    "realtime_notified": true
  }
  ```

#### 2.10.7 按需润色整理工单标题/描述或转单原因（`Issue-0094`）
- **接口路径**：`POST /tickets/polish`（完整路径：`POST /api/v1/tickets/polish`，OpenAPI 全量接口数随本次同步更新为 `46` paths；路由声明严格位于 `GET /tickets/{ticket_id}` 之前，防止路径匹配遮蔽）
- **鉴权要求**：强制要求有效 JWT Bearer Token（`Depends(get_current_user)`，未认证返回 HTTP `401`），对 `employee`、`manager`、`admin` 全角色开放。
- **功能描述**：面向前端草稿编辑器（`TicketDraftCard.vue`）及工单中心新建/转单弹窗（`TicketCenterView.vue`）提供按需文字整理润色能力。内部通过 `backend/tools/ticket_polisher.py :: apolish_ticket_text()` 调用非思考轻量模型（`thinking=False`、`streaming=False`、`callbacks=[]`、`tags=["internal_slot_extractor", "internal_ticket_polish"]`），支持超时或离线时无缝降级至确定性整理（`polish_source: "local_fallback"`）。
- **合规字段硬锁定与安全防线**：
  - 仅润色自然语言 `title`、`description` 或 `reason`，**绝不修改或回传** `department`、`ticket_type`、`priority`、`requires_approval` 或时限等合规元数据，且通过事实 Token 校验锁定既有 ISO 日期、天数、金额、编号与审批链路关键词。
  - 自动拦截并拒收包含 `<think>` 块、代码围栏、系统 Emoji、系统提示词回显或篡改/捏造事实的候选输出（触发合规锁定退回原文或确定性整理）。
- **请求 Body (`TicketPolishRequest` JSON)**:
  ```json
  {
    "mode": "ticket_draft",
    "title": "请下周四五年假",
    "description": "假期类型：年假；时段：2026-12-24（下周四）至 2026-12-25（下周五），共 2 天",
    "reason": "",
    "department": "HR",
    "ticket_type": "LEAVE_REQUEST",
    "priority": "P3",
    "target_department": "",
    "target_ticket_type": "",
    "raw_context": ""
  }
  ```
  - `mode`（必填）：仅允许 `"ticket_draft"` | `"new_ticket"` | `"transfer_reason"`（非法值返回 HTTP `400`）。
  - 字段长度约束（超限由 Pydantic 返回 HTTP `422`）：`title <= 200`、`description <= 2000`、`reason <= 1000`、`department <= 32`、`ticket_type <= 40`、`priority <= 8`、`target_department <= 32`、`target_ticket_type <= 40`、`raw_context <= 1000`。
  - 必填内容校验（HTTP `400`）：`mode == "transfer_reason"` 时要求 `reason.strip()` 或 `description.strip()` 非空；`ticket_draft` / `new_ticket` 时要求 `title.strip()` 或 `description.strip()` 非空。
- **响应 Data (`TicketPolishResponse`, HTTP `200`)**:
  ```json
  {
    "status": "SUCCESS",
    "mode": "ticket_draft",
    "title": "年假申请（2026-12-24 至 2026-12-25，共 2 天）",
    "description": "申请于 2026-12-24（下周四）至 2026-12-25（下周五）休年假，共 2 天。请主管审批。",
    "reason": "",
    "polish_source": "llm",
    "changed": true,
    "locked_facts_preserved": true
  }
  ```
  - `polish_source` 枚举：`"llm"`（非思考大模型润色）| `"local_fallback"`（离线/超时/校验兜底规范整理）。
  - `locked_facts_preserved`：布尔值，指示锁定事实与合规边界校验通过状态。

#### 2.10.8 企业制度可操作工具目录（16 Tools · `Issue-0091`）
> `ToolRegistry.get_openai_tools()` 按工具名称字母序输出 16 个 Pydantic v2（`ConfigDict(extra="forbid")`）工具，覆盖 `docs/sample_kb/` 六大制度域全部 34 项可操作流程；其中 9 个工单草稿工具在对话路径经 `tool_node` 零写库生成草稿并进入 `ticket_confirm` HITL 确认（严禁虚构日期/金额/天数/客户名，缺参自动发起自然语言追问）。

| 工具名称 | 归属域 | 覆盖制度流程 | 目标部门 / 工单类型 / 审批策略 |
| :--- | :---: | :--- | :--- |
| `apply_attendance_correction` | `HR` | `HR-01` 考勤补打卡（3工作日/月上限3次） | `HR` / `ATTENDANCE_CORRECTION` / `requires_approval=True` |
| `apply_customer_refund` | `CS` | `CS-02` 客户退款与赔偿分级授权 | `CS` / `CS_SUPPORT` / `requires_approval=(amount > 500)`（`>50k` 升 `P1`） |
| `apply_finance_special_request` | `FINANCE` | `FIN-02` 超标住宿、`FIN-03` 商务招待、`FIN-04` 超期报销 | `FINANCE` / `FINANCE_REQUEST` / `requires_approval=True`（`>60d` 硬拒绝 0 写库） |
| `apply_hr_workflow` | `HR` | `HR-03` 年假折薪、`HR-07` PIP、`HR-08` 晋升、`HR-09` 福利 | `HR` / `HR_SERVICE` / `requires_approval=True` |
| `apply_leave` | `HR` | `HR-02` 年假、`HR-04` 病假、`HR-05` 婚/产/陪产/育儿、`HR-06` 事假/调休 | `HR` / `LEAVE_REQUEST` / `requires_approval=True` |
| `create_purchase` | `PROCUREMENT` | `PROC-01` 四级采购审批与库存 Saga | `PROCUREMENT` / `<=5k` 直采、`>5k` HITL 审批 |
| `create_ticket` | `ALL` | `IT-01`/`IT-04`/`IT-06`、`CS-01`（Critical/Major/Minor SLA）及通用 6 域 | 6 规范部门 / 10 类工单 / 按类型或显式覆写 |
| `grant_system_permission` | `IT`/`SECURITY` | `IT-05`、`SEC-01` 系统/VPN/ZTNA 权限（12h 会话提示） | `IT` or `SECURITY` / `SECURITY_REVIEW` / `perm_` 审批联动 |
| `query_employee` | `HR` | 员工目录查询 | 只读查询 |
| `query_inventory` | `IT`/`ERP` | `IT-08` 办公设备与 IT 资产库存查询 | 只读查询 |
| `request_it_asset` | `IT` | `IT-02` 入职配机/换新、`IT-03` 临时借用/续借/归还（`<=14d`） | `IT` / `ASSET_LOAN` / `requires_approval=True` |
| `search_knowledge_base` | `ALL` | `FIN-05` 开票信息与全量制度问答（`intent="retrieve"`） | 只读检索 |
| `send_email` | `GENERAL` | 企业邮件发送 | 事务执行 |
| `submit_procurement_service` | `PROCUREMENT` | `PROC-02~07` 准入/合同/验收/三方对账/急采补签/廉洁举报 | `PROCUREMENT` / `FINANCE` / `SECURITY` / `requires_approval=True` |
| `submit_reimbursement` | `FINANCE` | `FIN-01` 差旅与费用报销（含 `city_tier` 封顶/超期提示） | `FINANCE` / `FINANCE_REQUEST` / `reimb_` 审批联动 |
| `submit_security_compliance` | `SECURITY` | `SEC-01~03` 数据导出/外部 AI/安全事件与 `IT-07` 开源/密钥泄露 | `SECURITY` / `SECURITY_REVIEW` / `requires_approval=True` |

---

### 2.11 用户反馈与点踩上下文快照 (Human Feedback)

#### 2.11.1 提交对话消息点赞或点踩反馈
- **接口路径**：`POST /chat/feedback`（完整路径：`POST /api/v1/chat/feedback`，路由定义于 `backend/api/v1/feedback.py` `@router.post("/feedback")` 并挂载至 `/api/v1/chat`）
- **功能描述**：采集用户对 AI 回复的点赞（`score=1`）或点踩（`score=-1`）及可选纠正建议（`user_correction`）。服务端依次从内存 `TurnTraceSnapshot` 环形缓冲、MySQL `ChatMessage`/`ChatSession` ORM 与 `graph.aget_state()` 自动关联 `session_id` 并补全缺失的 `prompt`、`llm_output`、`contexts`、`sources`、`rerank_scores`、`trace_id`、`faithfulness_score`、`alert_tags` 与 `intent`，对 `user_correction` 与 `context_snapshot` 执行 PII/密钥脱敏后写入 `feedback_records` 表，并异步/安全上送评分至 Langfuse（未配置时静默跳过）。当 `score == -1` 时（`Issue-0101` Signal 4），在 `FeedbackRecord` 提交后以 fail-safe 方式调用 `write_hard_case_sync()` 将脱敏提问（含 `signal_type="user_thumbs_down"`，零 `user_id`）写入 `route_hard_cases` 表（内部捕获异常并回滚难例事务，绝不影响 `/chat/feedback` 正常响应）；点踩记录亦可通过 `benchmark/export_badcases.py` 与 `scripts/route_distill/export_hard_cases.py` 导出以闭环回归。
- **请求 Body (JSON)**:
  ```json
  {
    "thread_id": "sess_a1b2c3d4",
    "message_id": "db_msg_1024",
    "score": -1,
    "user_correction": "出差备用机借用期限应为 14 天而非 7 天。",
    "context_snapshot": {
      "session_id": "sess_a1b2c3d4",
      "prompt": "出差临时借用备用机期限是多久？"
    }
  }
  ```
  - `score` 仅接受 `1`（有帮助）或 `-1`（不准确），其余值返回 HTTP `400`。
- **响应 Data**:
  ```json
  {
    "id": 42,
    "status": "success",
    "message": "Feedback successfully recorded for model alignment.",
    "session_id": "sess_a1b2c3d4",
    "trace_id": "tr_9a8b7c6d5e4f"
  }
  ```

---

### 2.12 系统健康与集成探针 (Health & Integration Probes)

#### 2.12.1 核心基础设施存活与就绪探针
- **接口路径**：`GET /health`（完整路径：`GET /api/v1/health`）
- **功能描述**：并发探测 MySQL（`check_mysql_health`）、Redis（`check_redis_health`）、Qdrant（`acheck_qdrant_health`）与 Celery Worker（`celery_app.control.inspect().ping()`）的真实连通性与延迟，受 `settings.HEALTH_PROBE_TIMEOUT`（默认 `2.0s`）超时保护。当 Redis 离线时自动对 `celery_worker` 执行快速短路（`status="DOWN"`, `latency_ms=0.0`, `workers=0`）。保留向后兼容的 `status`、`version` 与 `services` 字段，并补充 `checks` 详细延迟字典。
- **响应 Data**:
  ```json
  {
    "status": "HEALTHY",
    "version": "1.0.0",
    "services": {
      "mysql": "UP",
      "redis": "UP",
      "qdrant": "UP",
      "celery_worker": "UP"
    },
    "checks": {
      "mysql": { "status": "UP", "latency_ms": 3.99 },
      "redis": { "status": "UP", "latency_ms": 1.42 },
      "qdrant": { "status": "UP", "latency_ms": 0.57 },
      "celery_worker": {
        "status": "UP",
        "latency_ms": 42.15,
        "workers": 1,
        "message": "1 worker(s) responded"
      }
    }
  }
  ```

#### 2.12.2 外部企业集成与核心依赖动态探针
- **接口路径**：`GET /health/integrations`（完整路径：`GET /api/v1/health/integrations`）
- **功能描述**：并发探测外部企业集成矩阵（`hr`、`erp`、`oa`、`wecom`、`dify`）与核心运行时依赖（`dependencies`：`mysql`、`redis`、`qdrant`、`celery_worker`、`langfuse`）。
  - **Mock 适配器真实数据库探针**：当 `USE_MOCK_SYSTEMS=true` 时，`MockHRAdapter` / `MockERPAdapter` / `MockOAAdapter` 通过 `asyncio.to_thread(self.ping_sync)` 对本地 MySQL 执行真实 `SELECT 1` 探活并记录实际 `latency_ms`，数据库不可达时如实返回 `"DOWN"`（彻底消除硬编码 `"UP"` 与假延迟）。
  - **WeCom / Dify 真实连通性与未配置语义**：未配置 `WECOM_WEBHOOK_URL` 或 `DIFY_API_BASE` / `DIFY_API_KEY` 时返回 `"status": "NOT_CONFIGURED"` 与 `"latency_ms": 0.0`；已配置时通过异步连接池发起真实 HTTP 探针（Dify `/parameters` 返回 `401`/`403` 判定为 `"DEGRADED"`，`< 500` 为 `"UP"`，`>= 500` 或网络异常为 `"DOWN"`）。
  - **动态状态聚合**：`overall_status` 按所有子项真实状态动态聚合（任意子项为 `"DOWN"` 或 `"DEGRADED"` 时返回 `"DEGRADED"`，否则 `"HEALTHY"`）。
  - **Langfuse 依赖探测**：`dependencies.langfuse` 真实探测 `{LANGFUSE_HOST}/api/public/health`；未启用或未配置主机/密钥且不可达时返回 `"NOT_CONFIGURED"`。
- **响应 Data**:
  ```json
  {
    "overall_status": "HEALTHY",
    "use_mock_systems": true,
    "integrations": {
      "hr": {
        "service_name": "HR",
        "adapter_type": "MOCK",
        "status": "UP",
        "latency_ms": 4.21,
        "endpoint": "mysql://enterprise_ai/users (SELECT 1)",
        "message": "Mock HR database connection healthy"
      },
      "erp": {
        "service_name": "ERP",
        "adapter_type": "MOCK",
        "status": "UP",
        "latency_ms": 3.85,
        "endpoint": "mysql://enterprise_ai/inventories (SELECT 1)",
        "message": "Mock ERP database connection healthy"
      },
      "oa": {
        "service_name": "OA",
        "adapter_type": "MOCK",
        "status": "UP",
        "latency_ms": 4.10,
        "endpoint": "mysql://enterprise_ai/tickets (SELECT 1)",
        "message": "Mock OA database connection healthy"
      },
      "wecom": {
        "service_name": "WeCom",
        "adapter_type": "MOCK",
        "status": "NOT_CONFIGURED",
        "latency_ms": 0.0,
        "endpoint": null,
        "message": "WeCom webhook URL not configured"
      },
      "dify": {
        "service_name": "Dify",
        "adapter_type": "MOCK",
        "status": "NOT_CONFIGURED",
        "latency_ms": 0.0,
        "endpoint": null,
        "message": "Dify API base URL or API key not configured"
      }
    },
    "dependencies": {
      "mysql": { "status": "UP", "latency_ms": 3.95 },
      "redis": { "status": "UP", "latency_ms": 1.38 },
      "qdrant": { "status": "UP", "latency_ms": 0.62 },
      "celery_worker": {
        "status": "UP",
        "latency_ms": 38.40,
        "workers": 1,
        "message": "1 worker(s) responded"
      },
      "langfuse": {
        "status": "NOT_CONFIGURED",
        "latency_ms": 0.0,
        "endpoint": "http://localhost:3000/api/public/health",
        "configured_keys": false,
        "message": "Langfuse API keys not configured and host unreachable"
      }
    }
  }
  ```




