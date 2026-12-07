# 全局资产清单审计、真实化割接与个人可及落地规范
# Global Asset Inventory & Feasible Realization Specification

> **文档性质**：面向用户视角的真实化落地、可及性边界与 Mock 割接规范  
> **版本定义**：V2.11 (V2.0 真实化割接规范 + Sprint R-05 ~ P-03 / Issue-0056~0075 全仓 Mock、多部门演示数据、MySQL 8.4/Alembic、持久化 Checkpointer、真 Embedding/Reranker、全链路异步韧性、Context Engineering 与工单/认证/Saga 去 Mock 核销台账)  
> **最后维护**：2026-12-07  

---

## 1. 现实边界与设计哲学纠偏 (Pragmatic Philosophy)

在前期开发阶段，项目规划了大量大型企业专有系统（如飞书人事、SAP ERP、泛微 OA、企业微信 Bot 等），并在核心链路（对话持久化、向量化 Embedding、LLM 生成）上大量采用了内存 Mock 与伪算法。

面向个人独立开发者与实际演示交付视角，必须明确**可及性边界 (Feasibility Boundaries)**：
1. **不可及/非核心企业系统（退居模拟桩）**：
   - 飞书开放平台、SAP ERP、泛微 e-cology、企业微信企业内审批网关等，由于个人开发者无企业组织认证、无内网专线、无百万级商业授权，**强制接入既不现实也无必要**。这部分保留清晰的**标准化 OpenAPI 协议模拟桩（Mock Stub）**即可，不再作为核心攻坚重点。
2. **个人完全能及且必须真实化的核心资产（主攻真实闭环）**：
   - **大模型推理引擎**：统一 OpenAI 兼容格式接口，真实支持商用模型（DeepSeek、通义千问 Qwen、OpenAI 等）以及本地自建推理引擎（vLLM、Ollama）。
   - **开源自建工作流平台**：全面真实打通个人可在本地或云端一键拉起的 **Dify**（Workflow/Agent API）与 **N8N**（Webhook 编排与事件处理）。
   - **真实向量数据库与知识库**：摒弃哈希正弦波伪向量，接入真实的轻量级 Embedding 模型（fastembed / BGE-M3 / OpenAI 兼容 Embedding），提供物理持久化的 Qdrant 存储、离线切片入库脚本与可视化健康探针。
   - **端到端 RAG 真实闭环**：用户输入 -> 意图与 Query 解析 -> 密集+稀疏检索 -> 真实重排 -> 检索相关性自校验 -> 真实 LLM 流式生成与溯源。
   - **数据库会话与工单持久化**：补充 `chat_sessions`、`chat_messages` 实体表，用真实数据库持久化替代易失的内存 `MemorySaver`。

---

## 2. 全景资产状态与割接规划矩阵 (Master Realization Matrix)

```text
┌────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│                              面向个人可运行交付的 5 大维度资产真实化分级图                               │
├──────────────────┬──────────────────┬──────────────────┬──────────────────┬────────────────────────────┤
│ 1. 核心大模型与生成 │ 2. 知识库与向量库  │ 3. 数据库与会话  │ 4. 开源工作流平台 │ 5. 企业业务系统 (模拟桩)   │
│    (LLM / vLLM)  │    (Vector & RAG)│    (MySQL/SQLite)│    (Dify / N8N)  │    (HR / ERP / OA)         │
├──────────────────┼──────────────────┼──────────────────┼──────────────────┼────────────────────────────┤
│ 🔴 现状: 假字符串 │ 🔴 现状: 伪哈希  │ 🔴 现状: 缺表    │ 🟡 现状: 内存队列 │ 🟢 定位: 标准化轻量模拟桩  │
│ 🎯 目标: 真实API/│ 🎯 目标: 真实Embed│ 🎯 目标: Session/│ 🎯 目标: 真实API/ │ 🎯 目标: 保持标准 REST API │
│    vLLM 流式生成  │    一键构建与探针│    Message持久化 │    Webhook 双向流│    个人无需购买真实企业软件 │
└──────────────────┴──────────────────┴──────────────────┴──────────────────┴────────────────────────────┘
```

| 序号 | 资产模块 | 当前现状排查 (Current State) | 纠偏后的真实化方案 (Realization Plan) | 可行性等级与配置项 |
| :---: | :--- | :--- | :--- | :--- |
| **01** | **LLM 网关与降级 (大模型生成引擎)** | `[已完成真实化]` `backend/core/llm.py` (`ResilientChatModel` + `SemanticPromptCache`) 统一接入 OpenAI/DeepSeek/Ollama 与离线 `LocalEnterpriseChatModel` 降级；冗余 `llm_gateway.py` 与 `llm_infra.py` 已在 `Issue-0074` 收敛移除 | 接入通用 OpenAI 兼容客户端（`EnterpriseChatOpenAI` / `NativeOllamaChatModel` / `ResilientChatModel`），支持真实 API（DeepSeek / Qwen / OpenAI）与本地自建 **vLLM / Ollama** | **P0 (已完成真实化)**<br/>`LLM_PROVIDER=openai/deepseek/vllm/ollama`<br/>`OPENAI_API_BASE=...`<br/>`OPENAI_API_KEY=...`<br/>`LLM_MODEL=...` |
| **02** | **冷启动知识库文档 (Embedding 与向量底座)** | `vector_store.py` 使用 `hashlib.sha256 + sin` 计算伪向量；连不上远程则降级为内存易失库 | 引入真实的轻量级 Embedding 引擎（默认支持 `fastembed` 本地免配置运行 / BGE-M3 / OpenAI Embedding API）；提供 Qdrant 物理持久化目录与健康探测 | **P0 (必须真实化)**<br/>`EMBEDDING_PROVIDER=fastembed/bge/openai`<br/>`QDRANT_HOST=localhost`<br/>`QDRANT_PORT=6333` |
| **03** | **端到端 RAG 闭环与自校验** | 无语义 Rerank，无相关性校验，无幻觉反思，直接输出拼接假文本 | 实现真实 Top-K 检索 -> 真实重排得分计算 -> 检索相关性阈值过滤与自校验（低相关性时反思并引导提问） -> LLM 结合上下文生成并附带标注引用 | **P0 (必须真实化)**<br/>`RAG_RERANK_ENABLED=True`<br/>`RAG_SCORE_THRESHOLD=0.3` |
| **04** | **对话会话与历史消息存储 (E2E 演示数据库与持久化)** | `[已落地]` `chat_sessions`/`chat_messages` 已入 MySQL 8.4；`Issue-0073` 已以 `SQLAlchemyCheckpointSaver`（`lg_checkpoints`/`lg_checkpoint_blobs`/`lg_checkpoint_writes` + 可选 Redis L1 缓存）替换内存 `MemorySaver` | 新建 SQLAlchemy ORM 模型，支持多会话隔离、历史消息分页查询与前端回显；持久化 Checkpointer 支持跨重启恢复 HITL 状态 | **P0 (已完成真实化)**<br/>`CHECKPOINTER_BACKEND=mysql`<br/>`SQLALCHEMY_DATABASE_URI=...` |
| **05** | **知识库批量构建与探针** | 每次检索时临时读本地文件临时 upsert；开发者无法得知库内现状 | 编写一键离线切片入库脚本 `scripts/ingest_knowledge.py`；新增 `GET /api/v1/knowledge/status` 实时查看集合点数、向量维度与分段详情 | **P1 (必须真实化)**<br/>支持一键构建与控制台可视化查询 |
| **06** | **n8n / Dify 事件联动 (开源工作流平台接入)** | `workflow.py` 内部使用 `EVENT_HISTORY` 内存列表 | 真实对接个人部署的 **Dify**（通过 REST API 触发 Agent/Chatflow）与 **N8N**（通过 Webhook 接收审批事件并执行后续自动化） | **P1 (个人完全可及)**<br/>`DIFY_API_BASE=http://localhost:8001/v1`<br/>`DIFY_API_KEY=...`<br/>`N8N_WEBHOOK_URL=http://localhost:5678/webhook/...` |
| **07** | **工单流转与人机协同审批** | ORM 表已有，但缺乏统一查询接口与前端会话上下文强绑定 | 完善工单与审批列表 REST API，支持根据会话 ID 联动查看、通过/驳回审批，与真实会话流互通 | **P1 (必须真实化)**<br/>`POST /api/v1/approval/action` 真实写库并唤醒状态机 |
| **08** | **HR 员工信息查询** | `backend/api/v1/mock/hr_mock.py` 查本地 MySQL `users` 表 | **保留本地标准化模拟桩**（个人无需购买飞书/北森账号，本地数据库即可完美支撑员工信息查询与演示） | **P3 (维持优质模拟桩)**<br/>`USE_MOCK_SYSTEMS=True` |
| **09** | **ERP 物料库存查询** | `backend/api/v1/mock/erp_mock.py` 读取本地 `inventories` 表 | **保留本地标准化模拟桩**（个人无需对接 SAP/用友/金蝶，本地模拟桩具备完整的物料查询能力） | **P3 (维持优质模拟桩)**<br/>`USE_MOCK_SYSTEMS=True` |
| **10** | **ERP 采购订单创建** | `backend/api/v1/mock/erp_mock.py` 向本地 `purchases` 表插入记录 | **保留本地标准化模拟桩**（本地模拟桩具备完整的单据生成与采购流程流转） | **P3 (维持优质模拟桩)**<br/>`USE_MOCK_SYSTEMS=True` |
| **11** | **OA 故障工单流转** | `backend/api/v1/mock/oa_mock.py` 读写本地 `tickets` 表 | **保留本地标准化模拟桩**（个人无需对接 Jira/泛微，本地模拟桩具备完整的 SLA 与状态流转逻辑） | **P3 (维持优质模拟桩)**<br/>`USE_MOCK_SYSTEMS=True` |
| **12** | **企业微信 Bot 通知** | `workflow.py` 内存收集卡片消息 | **双模支持**：未配 Webhook 时在管理界面回显卡片数据；配置真实 Webhook 时一键向真实群发送 Markdown 卡片 | **P2 (可选配置)**<br/>`WECOM_WEBHOOK_URL=...` |

---

## 3. 核心真实化改造技术方案详述

### 3.1 改造一：统一 LLM 调用层与 vLLM/Ollama 适配
- **痛点**：目前 `generate_node` 仅仅是字符串截取拼接，没有流式输出，更没有大模型推理。
- **真实化方案**：
  1. 在 `backend/core/llm.py` 中封装统一的 `get_chat_llm()` 工厂函数，返回标准 LangChain `BaseChatModel` 或 `AsyncOpenAI` 实例。
  2. 支持标准环境变量切换：
     ```bash
     # 方案 A: 商业大模型 (以 DeepSeek / 通义千问 / OpenAI 为例)
     OPENAI_API_BASE=https://api.deepseek.com/v1
     OPENAI_API_KEY=sk-your-deepseek-key
     LLM_MODEL=deepseek-chat
     
     # 方案 B: 本地推理引擎 (vLLM 或 Ollama)
     OPENAI_API_BASE=http://localhost:8000/v1
     OPENAI_API_KEY=EMPTY
     LLM_MODEL=qwen2.5-7b-instruct
     ```
  3. 重构 `generate_node`，利用 Prompt 模板注入 System Prompt、历史对话与检索到的 Context，调用真实模型完成生成并流式输出。

### 3.2 改造二：真实 Embedding 与 Qdrant 离线切片管理
- **痛点**：当前使用 sha256 + sin 生成无意义伪向量，无法进行任何语义召回；且每次运行实时遍历文件，Qdrant 状态黑盒不可见。
- **真实化方案**：
  1. 引入免网络、轻量级的本地向量计算（如 `fastembed`，内置 `bge-small-zh-v1.5`，CPU 秒级加载），或配置远程 Embedding API。
  2. 编写 `backend/scripts/ingest_knowledge.py` 命令行工具：
     ```bash
     python -m backend.scripts.ingest_knowledge --kb-dir docs/sample_kb --recreate
     ```
     输出明确的控制台日志：文档解析数、生成切片数、写入 Qdrant 点位数量、耗时，并执行一道语义自检测试题。
  3. 提供 `GET /api/v1/knowledge/status` 接口，返回：
     - Qdrant 运行模式（物理服务 / 本地嵌入）；
     - 当前集合名称与点数（Points Count）；
     - 向量维度与距离度量（1024/512, Cosine）；
     - 已索引知识库文档列表与切片概览。

### 3.3 改造三：端到端 RAG 闭环与自校验
- **痛点**：检索结果无论相关与否均直接拼装，缺乏相关性过滤与自校验，存在严重幻觉隐患。
- **真实化方案**：
  1. **双路召回**：BM25 关键词匹配 + 真实密集向量检索。
  2. **相关性过滤与 Rerank**：对候选文档计算相关性得分，低于阈值（如 < 0.25）的切片予以剔除。
  3. **自校验与反思 (Self-Correction)**：若最终有效上下文为空，自动触发 `No-Context-Fallback` 机制，告知用户知识库中未检索到相关内容，并提供针对性的追问指引，而不是胡乱生成。
  4. **溯源标注**：在最终生成的回复末尾自动附加引用源 `[参考来源: 采购审批管理制度.md (第 3 章)]`。

### 3.4 改造四：数据库会话历史持久化
- **痛点**：数据库只有用户和业务表，没有对话表；LangGraph 使用内存 MemorySaver，重启即丢失。
- **真实化方案**：
  1. 在 `backend/models/chat.py` 中新增：
     - `ChatSession`: `id`, `session_id`, `user_id`, `title`, `created_at`, `updated_at`
     - `ChatMessage`: `id`, `session_id`, `role` (user/assistant/system/tool), `content`, `sources`, `created_at`
  2. 暴露标准 REST API：
     - `GET /api/v1/chat/sessions`：获取当前用户历史会话列表（供前端侧边栏历史抽屉回显）；
     - `GET /api/v1/chat/sessions/{session_id}/messages`：加载指定会话的历史聊天记录；
     - `DELETE /api/v1/chat/sessions/{session_id}`：删除会话。
  3. WebSocket 对话开始与结束时，自动将提问与回答真实存入数据库。

### 3.5 改造五：个人可及的开源工作流平台真实集成 (Dify & N8N)
- **痛点**：过去代码中只在内存列表记录了假事件，没有真正和外部平台对话。
- **真实化方案**：
  1. **N8N 真实联动**：当发生大额采购或报修工单创建时，系统真正通过 HTTP POST 向用户配置的 N8N Webhook 发送 JSON 载荷，可触发 N8N 后续的邮件、自动化脚本或通知流。
  2. **Dify 真实联动**：系统提供专用适配器，支持调用本地/云端部署的 Dify Workflow API，将复杂业务子流程委托给 Dify 执行并取回结果。

---

## 4. 生产/个人开发一键配置模板 (`.env.example`)

用户仅需在根目录配置 `.env` 即可完成全部真实能力的挂载：

```bash
# ==============================================================================
# Enterprise AI Digital Assistant - 个人可运行高保真配置模板 (.env)
# ==============================================================================

# 1. 核心运行模式
ENVIRONMENT=development
DEBUG=true
USE_MOCK_SYSTEMS=true   # HR/ERP/OA 保留高质量本地标准化模拟桩

# 2. 真实大模型配置 (支持 DeepSeek / 通义千问 / OpenAI / vLLM / Ollama)
OPENAI_API_BASE=https://api.deepseek.com/v1
OPENAI_API_KEY=sk-your-real-api-key
LLM_MODEL=deepseek-chat

# 若使用本地 vLLM 或 Ollama:
# OPENAI_API_BASE=http://localhost:8000/v1
# OPENAI_API_KEY=EMPTY
# LLM_MODEL=qwen2.5-7b-instruct

# 3. 真实 Embedding 向量计算配置 (fastembed: 本地免GPU极速运行; openai: API模式)
EMBEDDING_PROVIDER=fastembed
EMBEDDING_MODEL=BAAI/bge-small-zh-v1.5

# 4. 向量数据库 Qdrant 配置 (支持本地 Docker 或内嵌存储)
QDRANT_HOST=localhost
QDRANT_PORT=6333
QDRANT_COLLECTION=enterprise_knowledge

# 5. 持久化关系数据库 (默认支持零配置 SQLite，亦可直连本地 MySQL)
SQLALCHEMY_DATABASE_URI=sqlite:///./enterprise_ai.db
# 或使用 MySQL: mysql+pymysql://root:password@localhost:3306/enterprise_ai

# 6. 开源工作流平台对接 (选填，自建 Dify / N8N 时生效)
DIFY_API_BASE=http://localhost:8001/v1
DIFY_API_KEY=app-your-dify-api-key
N8N_WEBHOOK_URL=http://localhost:5678/webhook/your-webhook-uuid

# 7. 企业微信机器人通知 (选填，填写后审批消息将真实推送到群)
WECOM_WEBHOOK_URL=
```

---

## 5. 总结

通过本次纠偏：
1. **去伪存真**：剔除了纸面宣传中的不可及假设，锁定了个人开发者完全掌控的五大核心能力；
2. **彻底消灭 Fake Mock**：假 Embedding、假 LLM 生成、假会话记忆将被真实工业级实现全面替换；
3. **交付高保真产品**：用户 demo 时将拥有真实的 AI 多轮对话、真实的知识库规章问答、真实的会话历史留存与真实的本地工作流自动化！

---

## 6. Sprint R-05 / Issue-0056 全仓 Mock 与演示数据登记台账 (Complete Mock & Demo Registry)

为确保项目内所有内存模拟数据、演示身份、离线降级桩及静态展示数据集**100% 登记在案、可审计、可按环境开关隔离**，特建立本全仓台账（最后审计基线：`2026-12-07` / `Issue-0075`）。

### 6.1 认证与角色切换演示资产（Issue-0056 ~ Issue-0075）

| 资产名称 / 标识符 | 代码物理位置 | 数据内容与用途说明 | 生产隔离开关与安全约束 |
| :--- | :--- | :--- | :--- |
| **`MOCK_USERS_DB` (已移除 -> 迁入 MySQL `users` 表)** | `backend/models/user.py`, `backend/db/seed.py`, `backend/core/rbac.py`, `backend/api/v1/auth.py` | `[RESOLVED / REMOVED in Issue-0075]` 运行时内存字典 `MOCK_USERS_DB` 已从 `rbac.py`/`auth.py`/`tickets.py`/`mock_impl.py` 彻底清除，9 个多部门演示账号与目录专属 `EMP-1003`（共 10 行）已迁移至 MySQL 8.4 `users` 表（Alembic `20261206_0003` + 幂等 `seed_demo_users(db)` 预计算 Bcrypt 缓存哈希）。 | `serialize_demo_identity()` 与 `/api/v1/auth/*` 严格禁止返回 `hashed_password` / 明文密码，并拒绝 `username IS NULL`（如 `EMP-1003`）登录或切换。 |
| **`/identities` & `/switch-role`** | `backend/api/v1/auth.py` | 开发/演示态免密快捷角色上下文切换接口（`GET /api/v1/auth/identities`、`POST /api/v1/auth/switch-role`），支持按 `username` 精确切换至 9 个演示账号之一并透传 `department_code`。 | 由 `_ensure_demo_switching_enabled()` 强门禁守卫：当 `ENVIRONMENT not in ("development", "test")` 且 `USE_MOCK_SYSTEMS=False` 时强制返回 HTTP `403`。 |
| **`FALLBACK_DEMO_IDENTITIES`** | `frontend/src/stores/authStore.js` | 前端首屏在后端 `/auth/identities` 未响应时的兜底展示名单（9 个角色姓名、部门、`department_code` 与角色标签，按普通员工/部门主管/系统管理员分组展示，**无密码、无 Token**）。 | 真实 JWT Token 与认证状态完全以服务端 `/auth/login` 或 `/auth/switch-role` 签发结果为准，兜底数组不可绕过鉴权。 |
| **`AdminSlotPlaceholderView` (已退役卸除)** | `frontend/src/views/AdminSlotPlaceholderView.vue` | 原 `Issue-0056` 预留的管理员静态插槽占位组件；`/admin/settings`（`Issue-0057` `AdminSettingsView.vue`）、`/admin/tasks`（`Issue-0058` `AdminTasksView.vue`）与 `/admin/monitoring`（`Issue-0059` `AdminMonitoringView.vue`）三大管理路由现已全部接通真实后端控制面，`router/index.js` 中不再挂载该占位视图。 | 全部 `/admin/*` 路由受 `router.beforeEach` (`meta.roles: ['admin']`) 拦截保护。 |
| **`get_available_providers()` & `FALLBACK_READY` 探针** | `backend/core/runtime_config.py`, `backend/api/v1/admin_config.py` | 为管理员配置台提供 6 大引擎推荐模型与默认端口预设，并在本地 Ollama / 远程网关未启动时于 `/admin/config/probe` 返回诚实的 `FALLBACK_READY` 状态（不伪造在线连通）。 | 强制 `Depends(require_role([RoleEnum.ADMIN]))` 拦截；`runtime_config.json` 仅持久化非密钥白名单参数，严禁落盘或回传 `LLM_API_KEY` / `SECRET_KEY`。 |
| **`knowledge_tasks_ledger` & `async_fallback`** | `backend/core/knowledge_ledger.py`, `backend/api/v1/knowledge.py`, `backend/api/v1/tasks.py` | 持久化真实文档上传与入库任务台账至 `logs/knowledge_tasks_ledger.json`；当 Redis/Celery Worker 未在线时，异步上传自动降级至 FastAPI `BackgroundTasks` 真实执行解析切片与向量入库并如实标注 `execution_mode="async_fallback"`（绝不伪造虚构进度）。 | 所有上传、同步、文档台账与任务接口强制 `Depends(require_role([RoleEnum.ADMIN]))` 鉴权；单文件严格限制白名单后缀与 <= 20 MB。 |
| **`GET /admin/monitoring/overview` 实时遥测与 SLA 聚合** | `backend/api/v1/monitoring.py`, `backend/core/metrics.py` | 从 `prometheus_client.REGISTRY`（非累积 TTFT 分桶、Token、Prompt Cache、WS、Celery 队列、Tool 计数）、线程安全工具审计环形缓冲、SQLAlchemy ORM（`ChatSession`、`ChatMessage`、`Approval`、`Ticket`）及 `knowledge_tasks_ledger` 实时聚合；`CLOSED_TICKET_STATUSES` 纳入 `REJECTED`/`CANCELLED`，`recent_tickets` 返回 `ticket_type`、`requires_approval`、`applicant_name`、`assignee_name`、`department_name`；P0~P4 基准响应/解决时效沿用 `TICKET_SLA_METRICS` 协议定义，Redis 离线时如实标记 `redis: DOWN` 与 `overall_status: DEGRADED`。 | 强制 `Depends(require_role([RoleEnum.ADMIN]))` 拦截（401/403）；严禁回传明文 `LLM_API_KEY` / `SECRET_KEY`，并自动将工具审计摘要中的 `sk-*` / `Bearer *` 凭据脱敏为 `[REDACTED]`。 |

### 6.2 业务系统模拟桩、种子数据与工作流/工具 Stub

| 模块分类 | 资产 / 函数名 | 代码物理位置 | 模拟行为说明 | 控制开关 / 真实化状态 |
| :--- | :--- | :--- | :--- | :--- |
| **数据库种子与迁移基座** | `DEFAULT_USERS`, `DEFAULT_INVENTORY`, `init_db.py` | `backend/db/seed.py`, `backend/db/session.py`, `backend/scripts/init_db.py`, `alembic.ini`, `backend/migrations/` | 10 名预设员工（`EMP-1001`~`EMP-1010` 与 9 账号体系对齐）与 5 类 IT 资产库存（`DEV-001`~`DEV-005`）；DDL 升级已由 `ensure_schema_columns()` 迁移至标准 Alembic（`alembic upgrade head`），并移除 `backend/core/database.py` 与非测试静默回退 `enterprise_ai_demo.db`。 | 由 `backend/scripts/init_db.py` 与 `seed_initial_data(db)` 在 MySQL 8.4 (`utf8mb4`) 中幂等初始化；pytest 通过 `TESTING=1` (`backend/tests/conftest.py`) 隔离。 |
| **系统适配器模拟桩** | `MockHRAdapter`, `MockERPAdapter`, `MockOAAdapter`, `MOCK_EMPLOYEES_DATA`, `MOCK_INVENTORY_DATA`, `SLA_METRICS` | `backend/adapters/mock_impl.py`, `backend/adapters/production_impl.py`, `backend/core/departments.py` | 读写本地数据库（经 `session_scope` 保护 SQLite 测试线程安全，异常时回退内存样例）；`Issue-0073` 补齐异步接口 (`aget_*`/`acreate_*`/`asend_email`)，`Production*Adapter` 使用 `http_pool` + `ADAPTER_MAX_CONCURRENCY` + 抖动退避异步执行（无 `time.sleep`）；`MockOAAdapter.create_ticket()` 支持六大规范部门、8 类 `ticket_type`、自动审批判定、申请人绑定与 `workflow_logs` 落库。 | 由 `backend/adapters/factory.py` 根据 `settings.USE_MOCK_SYSTEMS` 切换 Mock / `Production*Adapter`，与 `/api/v1/tickets` 闭环工作台持久化打通。 |
| **Mock REST 路由** | `hr_mock`, `erp_mock`, `oa_mock` | `backend/api/v1/mock/{hr,erp,oa}_mock.py` | 暴露 `/api/v1/mock/{hr,erp,oa}/*` 供本地测试与独立演示调用；`POST /api/v1/mock/oa/tickets` 对齐六大部门、8 类工单、`requires_approval`、`applicant_*` 与 `workflow_logs` 落库（与真实 `/api/v1/tickets` 共用 `resolve_ticket_creation_fields`）。 | 个人/本地演练保留标准化模拟桩（对应表 2 #08~#11）。 |
| **邮件发送工具** | `send_email()` | `backend/tools/impl/email_tools.py` | 校验邮箱格式后本地模拟生成 `MSG-EML-*` 发送回执，不连接外部 SMTP 服务器。 | 仅用于工具链调用演示与单测。 |
| **HR 领域 Subgraph (已移除)** | `hr_subgraph.py` (`query_attendance`, `query_salary_slip`) | `backend/graph/subgraphs/hr_subgraph.py` (已删除), `backend/graph/swarm_router.py` (已删除) | `[REMOVED in Issue-0075]` 未接入主流程的硬编码考勤/薪资模拟子图与 `swarm_router.py` 已物理删除。 | 孤儿模块清理完成（0 残留引用）。 |
| **费用报销能力 (已去 Mock 真实落库)** | `submit_reimbursement()` (原 `finance_subgraph.py` 已移除) | `backend/tools/impl/reimbursement_tools.py` (现行真实工具), `backend/graph/subgraphs/finance_subgraph.py` (已删除) | `[RESOLVED / DE-MOCKED in Issue-0075]` 清理 `finance_subgraph.py` 假预算/假发票桩；升级为 `ToolRegistry` 标准工具 `submit_reimbursement`，遵循策略 5.2A（禁止虚构金额）并在 MySQL 真实写入 `tickets` (`FINANCE` / `FINANCE_REQUEST`) 与关联 `approvals` (`PENDING`)。 | 真实写入 MySQL，受 `state_uid` 与审批流约束。 |
| **系统权限申请能力 (已去 Mock 真实落库)** | `grant_system_permission()` (原 `it_subgraph.py` 已移除) | `backend/tools/impl/permission_tools.py` (现行真实工具), `backend/graph/subgraphs/it_subgraph.py` (已删除) | `[RESOLVED / DE-MOCKED in Issue-0075]` 清理 `it_subgraph.py` 内存 `PERM-2026-*` 假回执；升级为 `ToolRegistry` 标准工具 `grant_system_permission`，按权限等级（`read`/`write`/`admin`）分流至 `IT`/`SECURITY` 真实写入 `tickets` 与关联 `approvals`。 | 真实写入 MySQL，受 `state_uid` 与审批流约束。 |
| **合规风控 Subgraph (已移除)** | `compliance_subgraph.py` (`MOCK_SUPPLIERS`, `check_compliance_whitelist`) | `backend/graph/subgraphs/compliance_subgraph.py` (已删除) | `[REMOVED in Issue-0075]` 静态供应商字典模拟子图已随 `backend/graph/subgraphs/` 整体物理删除。 | 孤儿模块清理完成（0 残留引用）。 |
| **企微 & Webhook 队列** | `EVENT_HISTORY`, `MOCK_WECOM_MESSAGES` | `backend/api/v1/workflow.py` | 内存存储 Webhook 事件与企微 Markdown 审批通知卡片（`GET /api/v1/webhook/wecom/messages`）；配置 `target_url` 时执行真实 HTTP POST。 | 双模支持：未配外部群机器人时用于本地回显与测试核验。 |
| **Saga 补偿状态机 (已去 Mock 真实写库)** | `EnterpriseSystemState` (`mock_enterprise_systems`) 已移除；现为 `execute_procurement_saga()` / `compensate_rejected_approval()` | `backend/core/saga_orchestrator.py` | `[RESOLVED / REMOVED in Issue-0075]` 彻底移除内存状态字典 `EnterpriseSystemState`、`mock_enterprise_systems` 及 6 个内存模拟函数；改为真实在 MySQL 8.4 上执行库存原子扣减（`inventories`）、工单/采购单/审批外键联动写库与 LIFO 逆序补偿回滚。 | 真实 MySQL 事务与 LIFO 补偿已全量生效。 |

### 6.3 离线推理/向量降级引擎与前端静态知识数据集

| 模块分类 | 资产 / 组件名 | 代码物理位置 | 行为与边界说明 |
| :--- | :--- | :--- | :--- |
| **LLM 离线兜底引擎** | `LocalEnterpriseChatModel`, `ResilientChatModel` | `backend/core/llm.py` | 主模型（Ollama / DeepSeek / OpenAI / vLLM）未配置或调用失败时，自动降级为基于检索上下文与工具结果的确定性流式响应合成器；`Issue-0072` 起同时支持 `bind_tools()` 与离线 `[ReAct Agent]` `tool_calls`/`ToolMessage` 确定性合成。 |
| **槽位提取空库实体兜底** | `_FALLBACK_ITEMS`, `_load_db_entities()` | `backend/tools/slot_extractor.py` | `[Issue-0072 瘦身至 512 行]` 默认通过 `SessionLocal` 读取 MySQL `Inventory.item_name` 与 `User.name` 进行实体校验；仅当数据库离线或库存表为空时降级使用最小化 `_FALLBACK_ITEMS` 名称集合（严禁目录参考价自动回填，严守策略 5.2A）。 |
| **已核销网关与冗余缓存模块** | `LLMGateway`, `llm_infra.py` (`SemanticPromptCache` 前身) | `backend/core/llm_gateway.py` (已删除), `backend/core/llm_infra.py` (已删除), `backend/core/llm.py` (现行统一载体) | `[RESOLVED / REMOVED in Issue-0074]` 原 `llm_infra.py` Redis 缓存与命中/未命中遥测已并入 `backend/core/llm.py` (`SemanticPromptCache` + `backend/core/redis.py`)；冗余未接入主链路的 `backend/core/llm_gateway.py` 与过时测试 `backend/tests/unit/test_ab_testing.py` 及 `backend/core/llm_infra.py` 已物理删除，全仓残留引用为 `0`。 |
| **本地语义向量兜底（仅测试/显式配置）** | `LocalSemanticEngine` (`local-semantic-ngram-v1`) | `backend/rag/embeddings.py` | `[Issue-0069 已收紧]` 彻底消除非测试模式下静默 SHA-256 哈希伪向量默认降级与 `_adapt_dimension()` 伪填充；生产/开发默认使用真实 `FastEmbedEngine` (`BAAI/bge-small-zh-v1.5`, 512-d ONNX) 或 `OpenAIEmbeddingEngine`，仅当 `is_testing_mode()` 或显式 `EMBEDDING_PROVIDER=local_semantic` 时允许启用并输出显著告警（非测试 `auto` 不可用时显式抛出 `RuntimeError`）。 |
| **重排词面兜底（仅测试/显式配置）** | `Reranker` (`lexical_fallback`) | `backend/rag/retriever.py` | `[Issue-0069 已收紧]` 默认采用双模 `BAAI/bge-reranker-v2-m3`（SiliconFlow `POST /v1/rerank` 与本地 CUDA FP16/ONNX 互为 Failover）；`lexical_fallback` 仅限显式指定或 `is_testing_mode()` 无模型单测兜底，并在日志及文档元数据中显式标注 `rerank_mode="lexical_fallback"`。 |
| **已核销假引用/假拒答历史 Mock** | `SOP-2026-0{idx}` 伪引用、`len > 20` 拒答绕过、SHA-256 默认伪向量 | `backend/api/v1/chat_ws.py`, `backend/graph/nodes/generate_node.py`, `backend/rag/embeddings.py` | `[RESOLVED in Issue-0069]` ① `chat_ws.py` 已移除 `SOP-2026-0{idx}` 伪造编号，改用 `build_traceable_sources()` 构造 `{source_file}::{section_path}::{chunk_id}` 真引用并受置信度门禁控制；② `generate_node.py` 已移除 `len > 20` 绕过与 `bm25_score > 0` 覆盖低 `rerank_score` 漏洞，落实工程层硬拒答；③ `embeddings.py` 已消除默认静默 SHA-256 伪向量降级并联动 `ensure_collection_aligned()` 动态对齐重建 Qdrant 集合。 |
| **已核销内存状态机检查点** | `MemorySaver()` 易失内存检查点 | `backend/graph/workflow.py`, `backend/graph/checkpointer.py`, `backend/models/checkpoint.py` | `[RESOLVED in Issue-0073]` 已由 `SQLAlchemyCheckpointSaver`（动态 `SessionLocal()` + `lg_checkpoints`/`lg_checkpoint_blobs`/`lg_checkpoint_writes` + 可选 Redis L1 缓存）替换 `MemorySaver()`，支持进程重启与图重建后按 `thread_id` 恢复 HITL `interrupt()` 与多轮状态。 |
| **认知超时与融合单次调用离线兜底** | `QueryRewriter` (`arewrite`), `HyDEGenerator` (`generate_fallback`), `router_node` Tier 3, `KBCatalogManager` | `backend/rag/query_rewriter.py`, `backend/rag/hyde.py`, `backend/graph/nodes/router_node.py`, `backend/rag/kb_catalog.py` | `5.0s` 默认认知超时或本地 Ollama/远程 LLM 离线时，自动无缝回退至确定性改写与 6 域离线 HyDE 合成（`unified_pass=False`、0 次额外 LLM 调用）；`KBCatalogManager` 仅动态读取已入库文档标题与章节摘要，不内置任何静态业务 Q&A 模拟映射。 |
| **前端静态制度展示集** | `enterpriseKnowledgeDocs` | `frontend/src/data/knowledgeBase.js` | 同步自 `docs/sample_kb/` 的 6 份企业规章制度静态副本，供 `KnowledgeView.vue` 前端快速浏览与检索预览（其中文本内的 `confidentiality` 元数据仅作制度归档属性展示，**Issue-0056 不含 4 级安全密级切换功能**）。 |

