# 全局资产清单审计、真实化割接与个人可及落地规范
# Global Asset Inventory & Feasible Realization Specification

> **文档性质**：面向用户视角的真实化落地、可及性边界与 Mock 割接规范  
> **版本定义**：V2.18 (V2.0 真实化割接规范 + Sprint R-05 ~ P-03 / Issue-0056~0078 全仓 Mock、多部门演示数据、MySQL 8.4/Alembic、持久化 Checkpointer、真 Embedding/Reranker、全链路异步韧性、Context Engineering、工单/认证/Saga 去 Mock、OTel/Langfuse 白盒 Trace、Locust 并发压测、Issue-0091 16 工具与非采购审批同步台账、Issue-0095 Checkpointer 回滚、Issue-0098 遥测/追踪/知识任务 MySQL 持久化核销及 Issue-0100~0101 语义路由/蒸馏分类头与零新增 Mock 核验)  
> **最后维护**：2026-12-24  

---

## 1. 现实边界与设计哲学纠偏 (Pragmatic Philosophy)

在前期开发阶段，项目规划了大量大型企业专有系统（如飞书人事、SAP ERP、泛微 OA、企业微信 Bot 等），并在核心链路（对话持久化、向量化 Embedding、LLM 生成）上采用过内存 Mock 与伪算法。

面向个人独立开发者与生产级高保真交付视角，已确立并落地如下**可及性边界 (Feasibility Boundaries)**：
1. **不可及/非核心企业系统（保留标准化 Mock Stub）**：
   - 飞书开放平台、SAP ERP、泛微 e-cology、企业微信企业内审批网关等，由于个人开发者无企业组织认证与商业授权，保留基于本地 MySQL 8.4 的**标准化 OpenAPI 协议模拟桩（Mock Stub）**，并通过 `USE_MOCK_SYSTEMS` 与 `Production*Adapter` 解耦隔离。
2. **核心主链路已真实化闭环的核心资产（`[COMPLETED]`）**：
   - **大模型推理引擎与缓存**：统一 `backend/core/llm.py` (`ResilientChatModel` + `SemanticPromptCache`)，接入 OpenAI 兼容格式接口（DeepSeek、通义千问 Qwen、SiliconFlow、OpenAI）及本地推理引擎（vLLM、Ollama），离线时降级为确定性 `LocalEnterpriseChatModel`。
   - **真实向量数据库与知识库**：已淘汰哈希正弦波伪向量，接入 `FastEmbedEngine`（本地 `BAAI/bge-small-zh-v1.5`）与 `OpenAIEmbeddingEngine`（如 `siliconflow:BAAI/bge-m3`），采用 `parent_child_v1` 分层切片（256-token Child / 1024-token Parent）、Qdrant 物理持久化（`QDRANT_STORAGE_PATH`）、离线入库脚本 `backend/scripts/ingest_knowledge.py` 与可视化健康探针。
   - **端到端 RAG 真实闭环**：认知意图与多轮 Query 解析（`QueryRewriter` / 可选 `HyDEGenerator`） -> Dense + BM25 混合检索 -> 双模 `BAAI/bge-reranker-v2-m3`（SiliconFlow API / 本地模型）重排 -> 严格分值置信度门禁与硬拒答 -> 真实 LLM 流式生成与 `{source_file}::{section_path}::{chunk_id}` 真引用溯源（`Issue-0076` 已物理清理静态 `graph_rag.py` 兼容旁路）。
   - **MySQL 8.4 会话、审批工单与状态机持久化**：已落地 Alembic 迁移（`alembic upgrade head`）与 MySQL 8.4 核心表（`chat_sessions`、`chat_messages`、`tickets`、`approvals`、`purchases`、`inventories`、`users`、`lg_checkpoints` 等），并以 `SQLAlchemyCheckpointSaver`（可选 Redis L1 缓存）替换易失 `MemorySaver`。
3. **外部扩展暂缓联动资产（`[DEFERRED — DF-02]`）**：
   - **Dify / n8n / 企微外部工作流编排**：依据 [docs/DEFERRED_MODULES.md](file:///g:/LLM_Learning/product/docs/DEFERRED_MODULES.md) (`DF-02`)，外部工作流平台深度事件联动在 `Sprint P-01 ~ P-03` 暂缓接入；`backend/api/v1/workflow.py`（双模队列与可选 HTTP POST）及 `DIFY_API_BASE`、`N8N_WEBHOOK_URL`、`WECOM_WEBHOOK_URL` 配置项保持完整可用，内部工单与审批闭环优先在 MySQL 8.4 与 `/tickets`、`/approvals` 内真实落库完成。

---

## 2. 全景资产状态与割接规划矩阵 (Master Realization Matrix)

```text
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│                         面向个人可运行交付的 5 大维度资产真实化分级图 (V2.13 收敛基线)                  │
├────────────────────┬────────────────────┬────────────────────┬────────────────────┬──────────────────────┤
│ 1. 核心大模型与生成│ 2. 知识库与向量库  │ 3. MySQL 8.4 持久化│ 4. 外部工作流联动  │ 5. 企业业务系统      │
│    (LLM / Ollama)  │    (Vector & RAG)  │    (ORM & Checkpt) │    (Dify/n8n/WeCom)│    (HR / ERP / OA)   │
├────────────────────┼────────────────────┼────────────────────┼────────────────────┼──────────────────────┤
│ [COMPLETED] 现状:  │ [COMPLETED] 现状:  │ [COMPLETED] 现状:  │ [DEFERRED] 现状:   │ [MOCK STUB] 定位:    │
│   ResilientChat    │   FastEmbed/OpenAI │   Alembic + MySQL  │   DF-02 暂缓联调;  │   标准化轻量模拟桩   │
│   + SemanticCache  │   + bge-reranker   │   + SQLAlchemyCkpt │   保留 workflow.py │   (local MySQL 8.4)  │
│   + 离线确定性降级 │   + parent_child_v1│   + 工单审批真闭环 │   与环境变量配置项 │   (USE_MOCK_SYSTEMS) │
└────────────────────┴────────────────────┴────────────────────┴────────────────────┴──────────────────────┘
```

| 序号 | 资产模块 | 当前现状排查 (Current State) | 纠偏后的真实化方案 (Realization Plan) | 可行性等级与配置项 |
| :---: | :--- | :--- | :--- | :--- |
| **01** | **LLM 网关与降级 (大模型生成引擎)** | `[COMPLETED]` `backend/core/llm.py` (`ResilientChatModel` + `SemanticPromptCache`) 统一接入 OpenAI/DeepSeek/SiliconFlow/vLLM/Ollama 与离线 `LocalEnterpriseChatModel` 降级；冗余 `llm_gateway.py` 与 `llm_infra.py` 已在 `Issue-0074` 收敛移除 | 统一通过 `get_chat_llm()` / `get_agent_llm()` / 非思考轻量内部模型工厂返回 LangChain `BaseChatModel`，支持商业 API 与本地自建引擎及主备 Failover | **P0 (`[COMPLETED]`)**<br/>`LLM_PROVIDER=auto/openai/deepseek/vllm/ollama/local_fallback`<br/>`LLM_API_BASE=...`<br/>`LLM_API_KEY=...`<br/>`LLM_MODEL=...` |
| **02** | **冷启动知识库文档 (Embedding 与向量底座)** | `[COMPLETED]` `backend/rag/embeddings.py` 默认使用 `FastEmbedEngine` (`BAAI/bge-small-zh-v1.5`, 512-d ONNX) 或 `OpenAIEmbeddingEngine` (如 `siliconflow:BAAI/bge-m3`, 1024-d)，配合 `backend/rag/vector_store.py` (`ensure_collection_aligned()`) 物理持久化至 Qdrant；非测试模式下已彻底移除静默 SHA-256 哈希伪向量与 `_adapt_dimension()` 假填充 | 采用 `parent_child_v1` 分层切片（`backend/rag/splitter.py`，256-token Child / 1024-token Parent）+ 真实 Embedding 向量写入 Qdrant 物理持久化目录并支持集合维度自动对齐重建 | **P0 (`[COMPLETED]`)**<br/>`EMBEDDING_PROVIDER=auto/fastembed/openai/openai_compatible/siliconflow/local_semantic`<br/>`QDRANT_HOST=localhost`<br/>`QDRANT_PORT=6333`<br/>`QDRANT_STORAGE_PATH=backend/data/qdrant_storage` |
| **03** | **端到端 RAG 闭环与自校验** | `[COMPLETED]` `HybridRetriever` (`backend/rag/retriever.py`) 实现 Dense + BM25 + RRF + 可选 `HyDEGenerator` 混合召回，默认采用双模 `BAAI/bge-reranker-v2-m3`（SiliconFlow API / 本地模型互为 Failover）重排与 `coalesce_parent_chunks()` 回填；`generate_node.py` 严格执行分值门禁硬拒答，`chat_ws.py` 输出真引用；`Issue-0076` 已物理删除静态 21 三元组 `backend/core/graph_rag.py` (`DF-05`) | 认知路由与多轮改写 (`QueryRewriter`) -> 双路混合召回 + Parent 回填 -> 双模 Rerank 得分过滤 -> 严控阈值的硬拒答与 `{source_file}::{section_path}::{chunk_id}` 溯源标注（零静态图谱旁路） | **P0 (`[COMPLETED]`)**<br/>`RERANK_PROVIDER=auto/siliconflow/local/lexical_fallback`<br/>`RERANK_MODEL=BAAI/bge-reranker-v2-m3`<br/>`RERANK_MIN_SCORE=0.16`<br/>`RERANK_TOP_K=5` |
| **04** | **对话会话与历史消息存储 (E2E 演示数据库与持久化)** | `[COMPLETED]` `chat_sessions`/`chat_messages` 已入 MySQL 8.4（Alembic `alembic upgrade head`）；`Issue-0073` 已以 `SQLAlchemyCheckpointSaver`（`lg_checkpoints`/`lg_checkpoint_blobs`/`lg_checkpoint_writes` + 可选 Redis L1 缓存）替换内存 `MemorySaver` | 通过 `backend/models/chat.py`、`backend/models/checkpoint.py` 与 MySQL 8.4 持久化会话历史与 LangGraph 检查点，支持多会话隔离、分页回显与跨重启 HITL 状态恢复 | **P0 (`[COMPLETED]`)**<br/>`CHECKPOINTER_BACKEND=auto/sqlalchemy/memory`<br/>`MYSQL_SERVER=localhost` / `MYSQL_DB=enterprise_ai` |
| **05** | **知识库批量构建与探针** | `[COMPLETED]` 已落地离线入库脚本 `backend/scripts/ingest_knowledge.py`（支持 `parent_child_v1` 全量重建与语义自检），并上线 `GET /api/v1/knowledge/status`、`GET /api/v1/knowledge/documents`、`POST /api/v1/knowledge/sync` 与 `POST /api/v1/knowledge/upload`（支持 Celery 队列与 `async_fallback` 后台任务 + `backend/core/knowledge_ledger.py` 台账 + `backend/rag/kb_catalog.py` 动态目录热更新） | 维持离线一键入库脚本、PDF/DOCX/XLSX/MD/TXT 结构化解析、管理员知识库状态探针与异步任务台账全链路闭环 | **P1 (`[COMPLETED]`)**<br/>`GET /api/v1/knowledge/status`<br/>`POST /api/v1/knowledge/upload`<br/>`python -m backend.scripts.ingest_knowledge` |
| **06** | **n8n / Dify 事件联动 (开源工作流平台接入)** | `[DEFERRED - DF-02]` `backend/api/v1/workflow.py`（`POST /api/v1/webhook/event`、`GET /api/v1/webhook/history`）保留接口桩、内存队列 `EVENT_HISTORY` 与可选真实 HTTP POST 转发，`backend/core/config.py` 保留 `DIFY_API_BASE`、`DIFY_API_KEY`、`N8N_WEBHOOK_URL` 配置项；依据 `DF-02`，外部编排深度联调在 `Sprint P-01 ~ P-03` 暂缓，优先保障 MySQL 8.4 内部工单审批闭环 | `Sprint P-01 ~ P-03` 完成后作为独立增量 Issue，按真实 n8n Webhook 与 Dify Workflow REST API 接入外部自动化编排（当前接口桩与配置项完整保留） | **P1 (`[DEFERRED]` 见 `DF-02`)**<br/>`DIFY_API_BASE=...`<br/>`DIFY_API_KEY=...`<br/>`N8N_WEBHOOK_URL=...` |
| **07** | **工单流转与人机协同审批** | `[COMPLETED]` `Issue-0072`~`Issue-0075` 已全面打通 MySQL 8.4 `tickets`/`approvals`/`purchases`/`inventories` 持久化与 `ToolRegistry` 真实域工具（`submit_reimbursement`、`grant_system_permission`、采购 Saga `execute_procurement_saga()`/`compensate_rejected_approval()`），支持 HITL `interrupt()` 与跨重启恢复；`Issue-0075` 已移除硬编码 `swarm_router.py` 与 `subgraphs/*` (`DF-06`) | 维持 `/api/v1/tickets`、`/api/v1/approvals` 与 `POST /api/v1/approval/action` 真库落库、状态机唤醒与 LIFO 逆序补偿闭环 | **P1 (`[COMPLETED]`)**<br/>`POST /api/v1/approval/action`<br/>`GET/POST /api/v1/tickets`<br/>`GET /api/v1/approvals` |
| **08** | **HR 员工信息查询** | `backend/api/v1/mock/hr_mock.py` 与 `MockHRAdapter` 查本地 MySQL `users` 表 | **保留本地标准化模拟桩**（与 `ProductionHRAdapter` 由 `backend/adapters/factory.py` 按 `USE_MOCK_SYSTEMS` 切换） | **P3 (`[MOCK STUB]`)**<br/>`USE_MOCK_SYSTEMS=True` |
| **09** | **ERP 物料库存查询** | `backend/api/v1/mock/erp_mock.py` 与 `MockERPAdapter` 读取本地 MySQL `inventories` 表 | **保留本地标准化模拟桩**（与 `ProductionERPAdapter` 由 `USE_MOCK_SYSTEMS` 切换，支撑库存查询与演示） | **P3 (`[MOCK STUB]`)**<br/>`USE_MOCK_SYSTEMS=True` |
| **10** | **ERP 采购订单创建** | `backend/api/v1/mock/erp_mock.py` 与 `MockERPAdapter` 向本地 MySQL `purchases` 表插入记录 | **保留本地标准化模拟桩**（具备完整的单据生成、库存联动与 Saga 采购流程流转） | **P3 (`[MOCK STUB]`)**<br/>`USE_MOCK_SYSTEMS=True` |
| **11** | **OA 故障工单流转** | `backend/api/v1/mock/oa_mock.py` 与 `MockOAAdapter` 读写本地 MySQL `tickets` 表 | **保留本地标准化模拟桩**（支持六大规范部门、8 类工单 SLA 与状态流转逻辑） | **P3 (`[MOCK STUB]`)**<br/>`USE_MOCK_SYSTEMS=True` |
| **12** | **企业微信 Bot 通知** | `[DEFERRED - DF-02 / 双模保留]` `backend/api/v1/workflow.py` (`build_wecom_markdown_card`、`GET /api/v1/webhook/wecom/messages`) 维护内存卡片队列 `MOCK_WECOM_MESSAGES`，配置 `WECOM_WEBHOOK_URL` 时执行真实 HTTP POST；外部群机器人深度联动纳入 `DF-02` 暂缓排期 | **双模保留**：未配 Webhook 时用于本地回显与测试核验；配置 `WECOM_WEBHOOK_URL` 后支持真实群 Markdown 卡片推送 | **P2 (`[DEFERRED / DUAL-MODE]` 见 `DF-02`)**<br/>`WECOM_WEBHOOK_URL=...` |

---

## 3. 核心真实化改造与收敛架构详述

### 3.1 统一 LLM 调用层、`ResilientChatModel` 与 `SemanticPromptCache` (`[COMPLETED]`)
- **现行实现 (`backend/core/llm.py`)**：
  1. 封装 `ResilientChatModel`（集成 `EnterpriseChatOpenAI`、`NativeOllamaChatModel`、主备模型 Failover 与信号量并发控制，并在 `Issue-0089` 为 OpenAI 兼容非思考通道透传 `extra_body={"enable_thinking": False}`）及 `SemanticPromptCache`（基于 `backend/core/redis.py` `127.0.0.1` + `0.5s/0.8s` 超时 + 30s 熔断冷却，`_astream` 通过 `schedule_aset()` 托管后台非阻塞写入并由 `main.py` `lifespan` 回收），离线或未配置外部密钥时确定性降级至 `LocalEnterpriseChatModel`（支持 `bind_tools()` 与 ReAct 工具调用模拟）。
  2. 提供主生成工厂 `get_chat_llm()`、`get_agent_llm()` 及轻量非思考（`thinking=False`、`streaming=False`、`callbacks=[]`）内部节点工厂 `get_router_llm()`、`get_rewriter_llm()`、`get_slot_extractor_llm()`、`get_hyde_llm()`、`get_summarizer_llm()`。
  3. 统一由环境变量驱动：
     ```bash
     # 方案 A: 商业兼容 API (DeepSeek / 通义千问 / SiliconFlow / OpenAI)
     LLM_PROVIDER=deepseek
     LLM_API_BASE=https://api.deepseek.com/v1
     LLM_API_KEY=<your-llm-api-key>
     LLM_MODEL=deepseek-chat
     LLM_THINKING=false

     # 方案 B: 本地推理引擎 (Ollama 或 vLLM)
     LLM_PROVIDER=ollama
     LLM_API_BASE=http://localhost:11434/v1
     LLM_API_KEY=EMPTY
     LLM_MODEL=qwen2.5:7b
     ```

### 3.2 真实 Embedding、`parent_child_v1` 分层切片与 Qdrant 离线/在线管理 (`[COMPLETED]`)
- **现行实现 (`backend/rag/embeddings.py`, `backend/rag/splitter.py`, `backend/rag/vector_store.py`)**：
  1. 向量引擎默认支持本地 `FastEmbedEngine`（`BAAI/bge-small-zh-v1.5`, 512-d ONNX）与远程 `OpenAIEmbeddingEngine`（支持 `siliconflow` / `openai_compatible` 如 1024-d `BAAI/bge-m3`），并联动 `ensure_collection_aligned()` 动态检测与对齐 Qdrant 集合维度；非测试环境下已彻底废除静默 SHA-256 伪向量降级（`LocalSemanticEngine` 仅限 `TESTING=1` 或显式 `EMBEDDING_PROVIDER=local_semantic`）。
  2. 分层切片采用 `CHUNKING_VERSION = "parent_child_v1"`（~256-token Child 建索引 / ~1024-token Parent 绑定 payload 上下文），支持 `backend/scripts/ingest_knowledge.py` 命令行全库重建与语义自检：
     ```bash
     PYTHONUTF8=1 backend/.venv/Scripts/python.exe -m backend.scripts.ingest_knowledge --recreate
     ```
  3. 管理接口 (`backend/api/v1/knowledge.py`) 已全面上线：`GET /api/v1/knowledge/status`、`GET /api/v1/knowledge/documents`、`POST /api/v1/knowledge/sync` 与 `POST /api/v1/knowledge/upload`（支持 Celery 队列与 `async_fallback` 后台任务及 `backend/rag/kb_catalog.py` 动态目录热更新）。

### 3.3 端到端 RAG 闭环、双模重排与孤儿 GraphRAG 清理 (`[COMPLETED]`)
- **现行实现 (`backend/rag/retriever.py`, `backend/graph/nodes/retrieve_node.py`, `generate_node.py`, `chat_ws.py`)**：
  1. **认知前置与双路召回**：`QueryRewriter` + 可选 `HyDEGenerator` 解析多轮指代并生成独立查询后，经 `HybridRetriever.aretrieve()` 执行 Dense + BM25 + RRF 融合召回。
  2. **双模 Rerank 与 Parent 回填**：默认采用 `BAAI/bge-reranker-v2-m3`（SiliconFlow `/v1/rerank` 与本地 CUDA FP16/ONNX 互为 Failover；`lexical_fallback` 仅限测试或显式指定）对 Child 切片重排，再由 `coalesce_parent_chunks()` 聚合并回填 Parent 上下文。
  3. **置信度硬拒答与真引用溯源**：`generate_node.py` (`_is_low_confidence_context()`) 严格依据真实 `rerank_score` / `score` / 纯 BM25 阈值拦截低分上下文并触发拒答；`chat_ws.py` (`build_traceable_sources()`) 构造确定性引用 `{source_file}::{section_path}::{chunk_id}`。
  4. **静态 GraphRAG 剥离 (`Issue-0076`)**：已物理删除内存写死 21 条静态三元组的 `backend/core/graph_rag.py` 与 `backend/tests/unit/test_graph_rag.py` (`DF-05`)，并彻底移除 `retrieve_node.py`、 `generate_node.py` 与 `chat_ws.py` 中的 `default_enterprise_kg` / `graph_rag_topological_reasoning` 特殊分支。

### 3.4 MySQL 8.4 会话持久化与 `SQLAlchemyCheckpointSaver` (`[COMPLETED]`)
- **现行实现 (`backend/models/chat.py`, `backend/models/checkpoint.py`, `backend/graph/checkpointer.py`, `backend/migrations/`)**：
  1. 全库 DDL 由 Alembic 管理（`alembic upgrade head`）落库 MySQL 8.4（`utf8mb4`），包含 `chat_sessions`、`chat_messages`、`lg_checkpoints`、`lg_checkpoint_blobs`、`lg_checkpoint_writes`、`users`、`inventories`、`purchases`、`tickets`、`approvals` 等 11 张 ORM 核心表；已移除 `backend/core/database.py` 与非测试静默 SQLite 回退（pytest 通过 `TESTING=1` 显式隔离）。
  2. `SQLAlchemyCheckpointSaver`（动态 `SessionLocal()` + 可选 Redis L1 缓存）全面替代易失 `MemorySaver`，保障服务重启后 HITL `interrupt()` 与多轮对话状态可完整恢复。
  3. REST API (`backend/api/v1/chat.py`) 已打通：`GET /api/v1/chat/sessions`、`GET /api/v1/chat/sessions/{session_id}/messages`、`PUT /api/v1/chat/sessions/{session_id}/title`、`DELETE /api/v1/chat/sessions/{session_id}`。

### 3.5 外部工作流平台 (`DF-02`) 与运维模拟壳剥离 (`Issue-0076`)
- **外部工作流暂缓 (`[DEFERRED - DF-02]`)**：`backend/api/v1/workflow.py`（`POST /api/v1/webhook/event`、`GET /api/v1/webhook/history`、`GET /api/v1/webhook/wecom/messages`）与配置项 `DIFY_API_BASE`、`DIFY_API_KEY`、`N8N_WEBHOOK_URL`、`WECOM_WEBHOOK_URL` 完整保留，传入 `target_url` 时执行真实 HTTP POST，未配置外部平台时回落至本地双模队列；Dify / n8n / 企微深度事件联动依据 `DF-02` 暂缓至 `Sprint P-01 ~ P-03` 之后接入。
- **运维模拟器清理 (`[REMOVED in Issue-0076]`)**：已物理删除未对接真实 K8s / Velero / NGINX 的内存模拟包 `backend/ops/`（`__init__.py`、`canary_controller.py`、`disaster_recovery.py`）、耦合脚本 `benchmark/canary_rollout_inspector.py`、`benchmark/disaster_recovery_drill.py` 及孤儿单测 `test_canary_rollout.py`、`test_disaster_recovery_ops.py`（`DF-07`），并**完整保留 `deployments/helm/`** 标准 Kubernetes Helm 部署模板。

---

## 4. 生产/个人开发配置参考 (`.env` / `backend/core/config.py`)

以下环境变量名称与默认值严格对齐 `backend/core/config.py` (`Settings`)：

```bash
# ==============================================================================
# Enterprise AI Digital Assistant - 核心运行环境配置参考 (.env)
# ==============================================================================

# 1. 核心运行模式
ENVIRONMENT=development
USE_MOCK_SYSTEMS=true   # HR/ERP/OA 保留基于本地 MySQL 的标准化模拟桩

# 2. MySQL 8.4 持久化关系数据库（Settings 自动派生 SQLALCHEMY_DATABASE_URI；严禁非测试默认回退 SQLite）
MYSQL_SERVER=localhost
MYSQL_PORT=3306
MYSQL_USER=root
MYSQL_PASSWORD=<your-mysql-password>
MYSQL_DB=enterprise_ai
MYSQL_POOL_SIZE=10
MYSQL_MAX_OVERFLOW=20
MYSQL_POOL_TIMEOUT=30
HEALTH_PROBE_TIMEOUT=2.0
# 可选显式覆盖连接串:
# DATABASE_URL=mysql+pymysql://root:<password>@localhost:3306/enterprise_ai?charset=utf8mb4
# 仅 pytest 隔离使用（生产/开发勿开启）:
# TESTING=1
# TEST_DATABASE_URL=sqlite:///./test_isolated.db

# 3. Redis 与持久化 LangGraph Checkpointer
REDIS_HOST=localhost
REDIS_PORT=6379
REDIS_DB=0
CHECKPOINTER_BACKEND=auto   # 'auto', 'sqlalchemy', 'memory'
CHECKPOINT_REDIS_CACHE_ENABLED=true

# 4. 真实大模型与语义缓存 (OpenAI 兼容: DeepSeek / Qwen / SiliconFlow / vLLM / Ollama)
LLM_PROVIDER=auto           # 'auto', 'openai', 'deepseek', 'vllm', 'ollama', 'local_fallback'
LLM_MODEL=deepseek-chat
LLM_API_BASE=https://api.deepseek.com/v1
LLM_API_KEY=<your-llm-api-key>
LLM_THINKING=false
LLM_CACHE_ENABLED=true

# 若使用本地 Ollama 或 vLLM:
# LLM_PROVIDER=ollama
# LLM_API_BASE=http://localhost:11434/v1
# LLM_API_KEY=EMPTY
# LLM_MODEL=qwen2.5:7b

# 5. 真实 Embedding 与双模 Reranker 配置
EMBEDDING_PROVIDER=auto     # 'auto', 'fastembed', 'openai', 'openai_compatible', 'siliconflow', 'local_semantic'
EMBEDDING_MODEL=BAAI/bge-small-zh-v1.5
# EMBEDDING_API_BASE=https://api.siliconflow.cn/v1
# EMBEDDING_API_KEY=<your-embedding-api-key>

RERANK_PROVIDER=auto        # 'auto', 'siliconflow', 'local', 'lexical_fallback'
RERANK_MODEL=BAAI/bge-reranker-v2-m3
# RERANK_API_BASE=https://api.siliconflow.cn/v1
# RERANK_API_KEY=<your-rerank-api-key>

# 6. 向量数据库 Qdrant 配置 (本地服务或物理持久化目录)
QDRANT_HOST=localhost
QDRANT_PORT=6333
QDRANT_COLLECTION=enterprise_knowledge
QDRANT_STORAGE_PATH=backend/data/qdrant_storage

# 7. 外部工作流平台与企微通知 ([DEFERRED - DF-02] 暂缓外部联调，保留配置项与 workflow.py 接口桩)
DIFY_API_BASE=
DIFY_API_KEY=
N8N_WEBHOOK_URL=
WECOM_WEBHOOK_URL=
```

---

## 5. 总结

通过 `Issue-0056` ~ `Issue-0078` 的持续收敛与去 Mock 核销：
1. **核心主链路全面真实化**：MySQL 8.4 + Alembic、`SQLAlchemyCheckpointSaver`、`ResilientChatModel` + `SemanticPromptCache`、`FastEmbed`/`OpenAI` Embedding + `BAAI/bge-reranker-v2-m3` + `parent_child_v1` 分层 RAG、工单/审批/Saga 补偿、OTel/Langfuse 白盒 Trace 与流后无参考 Faithfulness 抽样/点踩回归，以及真实健康探针与 Locust 并发压测基准已全量闭环；
2. **孤儿空壳与假模拟零残留**：`llm_gateway.py`、`llm_infra.py`、`swarm_router.py`、`subgraphs/*`、`graph_rag.py`、`ops/{canary_controller,disaster_recovery}.py` 及配套钻探/单测文件均已物理清除；`health.py` / `factory.py` / `mock_impl.py` 硬编码假探针及 `benchmark/` `asyncio.sleep` 假压测已全面淘汰；
3. **可及性边界清晰可控**：不可及外部企业系统保持本地 MySQL 标准化 Mock Stub（真实 `SELECT 1` 探活），Dify/n8n/WeCom 按 `DF-02` 保留配置与接口桩（未配时如实返回 `NOT_CONFIGURED`）待后续增量联调，前后端 `Dockerfile`、`docker-compose.yml` 8 服务编排与 `deployments/helm/` 基础设施模板完整就绪。

---

## 6. Sprint R-05 / Issue-0056 全仓 Mock 与演示数据登记台账 (Complete Mock & Demo Registry)

为确保项目内所有内存模拟数据、演示身份、离线降级桩及静态展示数据集**100% 登记在案、可审计、可按环境开关隔离**，特建立本全仓台账（最后审计基线：`2026-12-07` / `Issue-0078`）。

### 6.1 认证与角色切换演示资产（Issue-0056 ~ Issue-0075）

| 资产名称 / 标识符 | 代码物理位置 | 数据内容与用途说明 | 生产隔离开关与安全约束 |
| :--- | :--- | :--- | :--- |
| **`MOCK_USERS_DB` (已移除 -> 迁入 MySQL `users` 表)** | `backend/models/user.py`, `backend/db/seed.py`, `backend/core/rbac.py`, `backend/api/v1/auth.py` | `[RESOLVED / REMOVED in Issue-0075]` 运行时内存字典 `MOCK_USERS_DB` 已从 `rbac.py`/`auth.py`/`tickets.py`/`mock_impl.py` 彻底清除，9 个多部门演示账号与目录专属 `EMP-1003`（共 10 行）已迁移至 MySQL 8.4 `users` 表（Alembic `20261206_0003` + 幂等 `seed_demo_users(db)` 预计算 Bcrypt 缓存哈希）。 | `serialize_demo_identity()` 与 `/api/v1/auth/*` 严格禁止返回 `hashed_password` / 明文密码，并拒绝 `username IS NULL`（如 `EMP-1003`）登录或切换。 |
| **`/identities` & `/switch-role`** | `backend/api/v1/auth.py`, `backend/core/rbac.py` | 开发/演示态免密快捷角色上下文切换接口（`GET /api/v1/auth/identities`、`POST /api/v1/auth/switch-role`），`Issue-0087` 起严格按 `User.username.in_(DEMO_ACCOUNT_ORDER)` 过滤为 9 个预设演示账号并透传 `department_code`；自助注册接口 `POST /api/v1/auth/register` 真实写入 MySQL `users` 表（锁定 `role="employee"`），不会暴露于 `/identities` 或被 `/switch-role` 切换（返回 `404`）。 | 由 `_ensure_demo_switching_enabled()` 强门禁守卫：当 `ENVIRONMENT not in ("development", "test")` 且 `USE_MOCK_SYSTEMS=False` 时强制返回 HTTP `403`；`switch_demo_role()` 拒绝非 `DEMO_ACCOUNT_ORDER` 用户名并返回 `404`。 |
| **`FALLBACK_DEMO_IDENTITIES`** | `frontend/src/stores/authStore.js` | 前端首屏在后端 `/auth/identities` 未响应时的兜底展示名单（9 个角色姓名、部门、`department_code` 与角色标签，按普通员工/部门主管/系统管理员分组展示，**无密码、无 Token**）。 | 真实 JWT Token 与认证状态完全以服务端 `/auth/login` 或 `/auth/switch-role` 签发结果为准，兜底数组不可绕过鉴权。 |
| **`AdminSlotPlaceholderView` (已退役卸除)** | `frontend/src/views/AdminSlotPlaceholderView.vue` | 原 `Issue-0056` 预留的管理员静态插槽占位组件；`/admin/settings`（`Issue-0057` `AdminSettingsView.vue`）、`/admin/tasks`（`Issue-0058` `AdminTasksView.vue`）与 `/admin/monitoring`（`Issue-0059` `AdminMonitoringView.vue`）三大管理路由现已全部接通真实后端控制面，`router/index.js` 中不再挂载该占位视图。 | 全部 `/admin/*` 路由受 `router.beforeEach` (`meta.roles: ['admin']`) 拦截保护。 |
| **`get_available_providers()` & `FALLBACK_READY` 探针** | `backend/core/runtime_config.py`, `backend/api/v1/admin_config.py` | 为管理员配置台提供 6 大引擎推荐模型与默认端口预设，并在本地 Ollama / 远程网关未启动时于 `/admin/config/probe` 返回诚实的 `FALLBACK_READY` 状态（不伪造在线连通）。 | 强制 `Depends(require_role([RoleEnum.ADMIN]))` 拦截；`runtime_config.json` 仅持久化非密钥白名单参数，严禁落盘或回传 `LLM_API_KEY` / `SECRET_KEY`。 |
| **`knowledge_tasks_ledger` & `async_fallback` (已升级 MySQL 主存储)** | `backend/core/knowledge_ledger.py`, `backend/models/telemetry.py`, `backend/api/v1/knowledge.py`, `backend/api/v1/tasks.py` | `[RESOLVED in Issue-0098]` 文档上传与同步解析任务台账已迁入 MySQL 8.4 `knowledge_task_records` 表（Alembic `20261223_0004`）为主存储，支持从旧版 `logs/knowledge_tasks_ledger.json` 按 `task_id` 幂等导入，并在 `TESTING=1`、monkeypatch 或数据库离线时保留 JSON 回退兼容；Redis/Celery Worker 离线时异步上传自动降级 FastAPI `BackgroundTasks` 并如实标注 `execution_mode="async_fallback"`。 | 所有上传、同步、文档台账与任务接口强制 `Depends(require_role([RoleEnum.ADMIN]))` 鉴权；单文件严格限制白名单后缀与 <= 20 MB。 |
| **`GET /admin/monitoring/overview` MySQL 持久化遥测与 SLA 聚合** | `backend/api/v1/monitoring.py`, `backend/core/telemetry_store.py`, `backend/core/metrics.py`, `backend/core/telemetry.py`, `backend/models/telemetry.py` | `[RESOLVED in Issue-0098]` 遥测审计、Token/Cache/TTFT、认知路由/改写/抽槽/HyDE、Trace 与忠实度样本已由纯内存态升级为经 `telemetry_store.py` 非阻塞有界队列异步批量落库 MySQL 8.4 `telemetry_events` 与 `trace_records`（支持启动基于 `chat_messages` 真实事实的幂等零假数据回溯），按域 DB 优先聚合（仅 DB 为 `0` 行且 `window == "all"` 时回退内存快照，严防重复累加）并支持 `window=all\|24h\|7d\|30d` 切片；`active_websocket_connections` 与 `celery_queue_depth` 保留进程实时 Gauge；`business.sla` 对齐 `departments.py`（转单重置锚点、`resolved_at`/`closed_at` 履约判定、单列 `cancelled_tickets` / `"已取消"`）；`LocalEnterpriseChatModel` 兜底态如实输出 `llm_engine.status="FALLBACK"`。 | 强制 `Depends(require_role([RoleEnum.ADMIN]))` 拦截（401/403）；严禁回传明文 `LLM_API_KEY` / `SECRET_KEY` / `LANGFUSE_SECRET_KEY`，入库与展示前均递归脱敏 `sk-*` / `sk-lf-*` / `pk-lf-*` / `Bearer *` 及 PII 片段。 |

### 6.2 业务系统模拟桩、种子数据与工作流/工具 Stub

| 模块分类 | 资产 / 函数名 | 代码物理位置 | 模拟行为说明 | 控制开关 / 真实化状态 |
| :--- | :--- | :--- | :--- | :--- |
| **数据库种子与迁移基座** | `DEFAULT_USERS`, `DEFAULT_INVENTORY`, `init_db.py` | `backend/db/seed.py`, `backend/db/session.py`, `backend/scripts/init_db.py`, `alembic.ini`, `backend/migrations/` | 10 名预设员工（`EMP-1001`~`EMP-1010` 与 9 账号体系对齐）与 5 类 IT 资产库存（`DEV-001`~`DEV-005`）；DDL 升级已由 `ensure_schema_columns()` 迁移至标准 Alembic（`alembic upgrade head`），并移除 `backend/core/database.py` 与非测试静默回退 `enterprise_ai_demo.db`。 | 由 `backend/scripts/init_db.py` 与 `seed_initial_data(db)` 在 MySQL 8.4 (`utf8mb4`) 中幂等初始化；pytest 通过 `TESTING=1` (`backend/tests/conftest.py`) 隔离。 |
| **系统适配器模拟桩** | `MockHRAdapter`, `MockERPAdapter`, `MockOAAdapter`, `MOCK_EMPLOYEES_DATA`, `MOCK_INVENTORY_DATA`, `SLA_METRICS` | `backend/adapters/mock_impl.py`, `backend/adapters/production_impl.py`, `backend/adapters/factory.py`, `backend/core/departments.py` | 读写本地数据库（经 `session_scope` 保护 SQLite 测试线程安全，异常时回退内存样例）；`Issue-0078` 将 `MockHR/ERP/OAAdapter` `ping()`/`ping_sync()` 改造为真实 MySQL `SELECT 1` 探活（经 `asyncio.to_thread` 非阻塞执行并实测 `latency_ms`，库不可达时返回 `"DOWN"`），同时消除 `factory.py` 对 `wecom`/`dify` 硬编码 `0.1ms` `"UP"` 假探针（未配置返回 `"NOT_CONFIGURED"` `0.0ms`，已配置发起真实 HTTP 探针并动态聚合 `overall_status`）；`Issue-0073` 补齐异步接口 (`aget_*`/`acreate_*`/`asend_email`)，`Production*Adapter` 使用 `http_pool` + `ADAPTER_MAX_CONCURRENCY` + 抖动退避异步执行（无 `time.sleep`）；`MockOAAdapter.create_ticket()` 支持六大规范部门、10 类 `ticket_type`（含 `Issue-0091` 新增 `LEAVE_REQUEST` 与 `ATTENDANCE_CORRECTION`）、自动审批判定、申请人绑定与 `workflow_logs` 落库。 | 由 `backend/adapters/factory.py` 根据 `settings.USE_MOCK_SYSTEMS` 切换 Mock / `Production*Adapter`，与 `/api/v1/tickets` 闭环工作台持久化打通。 |
| **Mock REST 路由** | `hr_mock`, `erp_mock`, `oa_mock` | `backend/api/v1/mock/{hr,erp,oa}_mock.py` | 暴露 `/api/v1/mock/{hr,erp,oa}/*` 供本地测试与独立演示调用；`POST /api/v1/mock/oa/tickets` 对齐六大部门、10 类工单、`requires_approval`、`applicant_*` 与 `workflow_logs` 落库（与真实 `/api/v1/tickets` 共用 `resolve_ticket_creation_fields`）。 | 个人/本地演练保留标准化模拟桩（对应表 2 #08~#11）。 |
| **邮件发送工具** | `send_email()` | `backend/tools/impl/email_tools.py` | 校验邮箱格式后本地模拟生成 `MSG-EML-*` 发送回执，不连接外部 SMTP 服务器。 | 仅用于工具链调用演示与单测。 |
| **HR 领域 Subgraph (已移除)** | `hr_subgraph.py` (`query_attendance`, `query_salary_slip`) | `backend/graph/subgraphs/hr_subgraph.py` (已删除), `backend/graph/swarm_router.py` (已删除) | `[REMOVED in Issue-0075]` 未接入主流程的硬编码考勤/薪资模拟子图与 `swarm_router.py` 已物理删除。 | 孤儿模块清理完成（0 残留引用）。 |
| **费用报销能力 (已去 Mock 真实落库)** | `submit_reimbursement()` (原 `finance_subgraph.py` 已移除) | `backend/tools/impl/reimbursement_tools.py` (现行真实工具), `backend/graph/subgraphs/finance_subgraph.py` (已删除) | `[RESOLVED / DE-MOCKED in Issue-0075; Issue-0091 增强]` 清理 `finance_subgraph.py` 假预算/假发票桩；升级为 `ToolRegistry` 标准工具 `submit_reimbursement`，遵循策略 5.2A（禁止虚构金额）并在 MySQL 真实写入 `tickets` (`FINANCE` / `FINANCE_REQUEST`) 与关联 `approvals` (`PENDING`, `thread_id="reimb_..."`)；`Issue-0091` 补充 `city_tier`/差旅封顶与超期政策提示、直写 WS `ticket_created` 实时推送及 `/api/v1/approval/action` 审批通过/驳回后同步更新关联 `Ticket.status`。 | 真实写入 MySQL，受 `state_uid` 与审批流约束。 |
| **系统权限申请能力 (已去 Mock 真实落库)** | `grant_system_permission()` (原 `it_subgraph.py` 已移除) | `backend/tools/impl/permission_tools.py` (现行真实工具), `backend/graph/subgraphs/it_subgraph.py` (已删除) | `[RESOLVED / DE-MOCKED in Issue-0075; Issue-0091 增强]` 清理 `it_subgraph.py` 内存 `PERM-2026-*` 假回执；升级为 `ToolRegistry` 标准工具 `grant_system_permission`，按权限等级（`read`/`write`/`admin`）分流至 `IT`/`SECURITY` 真实写入 `tickets` 与关联 `approvals` (`thread_id="perm_..."`)；`Issue-0091` 新增 `ZTNA`/`零信任` 12h 会话策略提示、直写 WS `ticket_created` 实时推送及 `/api/v1/approval/action` 联动同步 `Ticket.status`。 | 真实写入 MySQL，受 `state_uid` 与审批流约束。 |
| **合规风控 Subgraph (已移除)** | `compliance_subgraph.py` (`MOCK_SUPPLIERS`, `check_compliance_whitelist`) | `backend/graph/subgraphs/compliance_subgraph.py` (已删除) | `[REMOVED in Issue-0075]` 静态供应商字典模拟子图已随 `backend/graph/subgraphs/` 整体物理删除。 | 孤儿模块清理完成（0 残留引用）。 |
| **企微 & Webhook 队列** | `EVENT_HISTORY`, `MOCK_WECOM_MESSAGES` | `backend/api/v1/workflow.py` | `[DEFERRED - DF-02 / 双模保留]` 内存存储 Webhook 事件与企微 Markdown 审批通知卡片（`GET /api/v1/webhook/wecom/messages`）；配置 `target_url` 时执行真实 HTTP POST，外部编排深度联调按 `DF-02` 暂缓。 | 双模支持：未配外部群机器人时用于本地回显与测试核验。 |
| **Saga 补偿状态机 (已去 Mock 真实写库)** | `EnterpriseSystemState` (`mock_enterprise_systems`) 已移除；现为 `execute_procurement_saga()` / `compensate_rejected_approval()` | `backend/core/saga_orchestrator.py` | `[RESOLVED / REMOVED in Issue-0075]` 彻底移除内存状态字典 `EnterpriseSystemState`、`mock_enterprise_systems` 及 6 个内存模拟函数；改为真实在 MySQL 8.4 上执行库存原子扣减（`inventories`）、工单/采购单/审批外键联动写库与 LIFO 逆序补偿回滚。 | 真实 MySQL 事务与 LIFO 补偿已全量生效。 |
| **K8s 金丝雀发布控制器 (已移除)** | `CanaryController`, `PodTrack`, `CanaryConfig`, `CanaryResponse`, `run_canary_inspection` | `backend/ops/canary_controller.py` (已删除), `backend/ops/__init__.py` (已删除), `benchmark/canary_rollout_inspector.py` (已删除), `backend/tests/unit/test_canary_rollout.py` (已删除) | `[REMOVED in Issue-0076]` 未对接真实 K8s API / Argo Rollouts / NGINX 的纯内存金丝雀模拟器、配套 CLI 检查脚本与孤儿单测已物理删除；标准 Kubernetes Helm 模板目录 `deployments/helm/` 完整保留。 | 已纳入 `DF-07` 远期演进台账（0 残留引用）。 |
| **灾备混沌演练模拟器 (已移除)** | `ChaosFaultType`, `ExternalSystemChaosSimulator`, `CircuitBreakerAuditor`, `SagaDisasterDrill`, `SimulatedRedisSentinelCluster`, `run_disaster_recovery_drill` | `backend/ops/disaster_recovery.py` (已删除), `backend/ops/__init__.py` (空包目录已移除), `benchmark/disaster_recovery_drill.py` (已删除), `backend/tests/unit/test_disaster_recovery_ops.py` (已删除) | `[REMOVED in Issue-0076]` 未对接真实基础设施的纯内存混沌/哨兵模拟器、配套演练脚本与孤儿单测已物理删除；其中 `CircuitBreaker` `OPEN -> HALF_OPEN -> CLOSED` 恢复断言已迁移至 `backend/tests/unit/test_production_hardening.py`。 | 已纳入 `DF-07` 远期演进台账（0 残留引用）。 |

### 6.3 离线推理/向量降级引擎与前端静态知识数据集

| 模块分类 | 资产 / 组件名 | 代码物理位置 | 行为与边界说明 |
| :--- | :--- | :--- | :--- |
| **LLM 离线兜底引擎** | `LocalEnterpriseChatModel`, `ResilientChatModel` | `backend/core/llm.py` | 主模型（Ollama / DeepSeek / OpenAI / vLLM）未配置或调用失败时，自动降级为基于检索上下文与工具结果的确定性流式响应合成器；`Issue-0072` 起同时支持 `bind_tools()` 与离线 `[ReAct Agent]` `tool_calls`/`ToolMessage` 确定性合成。 |
| **槽位提取空库实体兜底与 16 工具契约** | `_FALLBACK_ITEMS`, `_load_db_entities()`, `TICKET_DRAFT_TOOLS` | `backend/tools/slot_extractor.py`, `backend/tools/domain_extractors.py` | `[Issue-0072 瘦身至 512 行；Issue-0091 维持 536 <= 550 行]` 默认通过 `SessionLocal` 读取 MySQL `Inventory.item_name` 与 `User.name` 进行实体校验；仅当数据库离线或库存表为空时降级使用最小化 `_FALLBACK_ITEMS` 名称集合（严禁目录参考价自动回填，严守策略 5.2A）。`Issue-0091` 新增 `domain_extractors.py` 承载 8 个制度领域工具（总计 16 个已注册工具，覆盖 `docs/sample_kb` 34 项可操作流程）的结构化抽槽与纯草稿构造，对话内统一经 `ticket_confirm_node` (`TicketDraftCard.vue`) 确认后才写入 MySQL。 |
| **已核销网关与冗余缓存模块** | `LLMGateway`, `llm_infra.py` (`SemanticPromptCache` 前身) | `backend/core/llm_gateway.py` (已删除), `backend/core/llm_infra.py` (已删除), `backend/core/llm.py` (现行统一载体) | `[RESOLVED / REMOVED in Issue-0074]` 原 `llm_infra.py` Redis 缓存与命中/未命中遥测已并入 `backend/core/llm.py` (`SemanticPromptCache` + `backend/core/redis.py`)；冗余未接入主链路的 `backend/core/llm_gateway.py` 与过时测试 `backend/tests/unit/test_ab_testing.py` 及 `backend/core/llm_infra.py` 已物理删除，全仓残留引用为 `0`。 |
| **本地语义向量兜底（仅测试/显式配置）** | `LocalSemanticEngine` (`local-semantic-ngram-v1`) | `backend/rag/embeddings.py` | `[Issue-0069 已收紧]` 彻底消除非测试模式下静默 SHA-256 哈希伪向量默认降级与 `_adapt_dimension()` 伪填充；生产/开发默认使用真实 `FastEmbedEngine` (`BAAI/bge-small-zh-v1.5`, 512-d ONNX) 或 `OpenAIEmbeddingEngine`，仅当 `is_testing_mode()` 或显式 `EMBEDDING_PROVIDER=local_semantic` 时允许启用并输出显著告警（非测试 `auto` 不可用时显式抛出 `RuntimeError`）。 |
| **重排词面兜底（仅测试/显式配置）** | `Reranker` (`lexical_fallback`) | `backend/rag/retriever.py` | `[Issue-0069 已收紧]` 默认采用双模 `BAAI/bge-reranker-v2-m3`（SiliconFlow `POST /v1/rerank` 与本地 CUDA FP16/ONNX 互为 Failover）；`lexical_fallback` 仅限显式指定或 `is_testing_mode()` 无模型单测兜底，并在日志及文档元数据中显式标注 `rerank_mode="lexical_fallback"`。 |
| **已核销假引用/假拒答历史 Mock** | `SOP-2026-0{idx}` 伪引用、`len > 20` 拒答绕过、SHA-256 默认伪向量 | `backend/api/v1/chat_ws.py`, `backend/graph/nodes/generate_node.py`, `backend/rag/embeddings.py` | `[RESOLVED in Issue-0069]` ① `chat_ws.py` 已移除 `SOP-2026-0{idx}` 伪造编号，改用 `build_traceable_sources()` 构造 `{source_file}::{section_path}::{chunk_id}` 真引用并受置信度门禁控制；② `generate_node.py` 已移除 `len > 20` 绕过与 `bm25_score > 0` 覆盖低 `rerank_score` 漏洞，落实工程层硬拒答；③ `embeddings.py` 已消除默认静默 SHA-256 伪向量降级并联动 `ensure_collection_aligned()` 动态对齐重建 Qdrant 集合。 |
| **已核销内存状态机检查点** | `MemorySaver()` 易失内存检查点 | `backend/graph/workflow.py`, `backend/graph/checkpointer.py`, `backend/models/checkpoint.py`, `backend/core/redis.py` | `[RESOLVED in Issue-0073 / Issue-0089 / Issue-0095]` 已由 `SQLAlchemyCheckpointSaver`（动态 `SessionLocal()` + `lg_checkpoints`/`lg_checkpoint_blobs`/`lg_checkpoint_writes` + 可选 Redis L1 缓存）替换 `MemorySaver()`，支持进程重启与图重建后按 `thread_id` 恢复 HITL `interrupt()` 与多轮状态；`Issue-0089` 进一步接入 `redis.py` 30s 快速失败熔断与 `_scope_gen` 防竞态后台 Redis L1 异步卸载，消除无 Redis 时首屏阻塞与尾帧卡顿（`check_redis_health()` 仍如实反映 `DOWN`）；`Issue-0095` 加固 `adelete_thread` / `_delete_redis_thread` 全命名空间 Redis + 3 表持久化回滚与 `_scope_gen` 代际失效（未新增任何 Mock）。 |
| **认知超时与融合单次调用离线兜底** | `QueryRewriter` (`arewrite`), `HyDEGenerator` (`generate_fallback`), `router_node` Tier 3, `KBCatalogManager` | `backend/rag/query_rewriter.py`, `backend/rag/hyde.py`, `backend/graph/nodes/router_node.py`, `backend/rag/kb_catalog.py` | `5.0s` 默认认知超时或本地 Ollama/远程 LLM 离线时，自动无缝回退至确定性改写与 6 域离线 HyDE 合成（`unified_pass=False`、0 次额外 LLM 调用）；`KBCatalogManager` 仅动态读取已入库文档标题与章节摘要，不内置任何静态业务 Q&A 模拟映射。 |
| **已核销静态 GraphRAG 知识图谱外壳** | `EnterpriseKnowledgeGraph`, `GraphTriple`, `build_default_enterprise_graph`, `default_enterprise_kg`, `_attach_graph_rag_context` | `backend/core/graph_rag.py` (已删除), `backend/tests/unit/test_graph_rag.py` (已删除); 已解耦 `retrieve_node.py`, `generate_node.py`, `chat_ws.py` 与耦合单测 | `[REMOVED in Issue-0076]` 内存写死 21 条静态三元组且无图库持久化的 `graph_rag.py` 与孤儿单测已物理删除；同步移除 `retrieve_node.py` 图谱注入、`generate_node.py` `graph_rag_topological_reasoning` 置信度旁路与 `chat_ws.py` 伪来源分支，并重塑关联单测验证 `retriever.aretrieve` 多轮改写与硬拒答门禁（已纳入 `DF-05` 台账，全仓 0 残留引用）。 |
| **已核销孤儿内存 SpanRecord 假链路 & 在线质检/点踩离线降级** | `TelemetryTracer`, `EnterpriseTraceCallbackHandler`, `evaluate_reference_free_faithfulness`, `submit_feedback`, `MessageItem.vue` | `backend/core/telemetry.py`, `backend/api/v1/feedback.py`, `frontend/src/components/chat/MessageItem.vue`, `benchmark/export_badcases.py` | `[RESOLVED in Issue-0077]` 废除孤立未接入的内存 `SpanRecord` 列表，升级为真实 OpenTelemetry + 自托管 Langfuse 双栈 `EnterpriseTraceCallbackHandler`（`deque(maxlen=500)`/`deque(maxlen=300)` 有界缓冲 + PII/密钥递归脱敏）；流后异步无参考 Faithfulness 抽样在外部 Judge LLM 离线/超时时确定性回退至 `_score_reference_free_lexical()`（显式标注 `lexical_entailment_fallback`）；`MessageItem.vue` 已接通 `POST /api/v1/chat/feedback` 真实落库与 `export_badcases.py` 回归闭环（`DF-04` `/eval`/`/feedback` DPO 前端标注台仍维持搁置）。 | `OTEL_ENABLED` / `LANGFUSE_ENABLED` / `FAITHFULNESS_SAMPLING_ENABLED` 控制；未配置外部 Langfuse/OTLP 或 `TESTING=1` 时零网络阻塞离线降级。 |
| **已核销假压测延迟与硬编码健康探针** | `ProductionLoadTestRunner`, `run_stress_test`, `EnterpriseEmployeeUser`, `check_all_adapters_health`, `health_check` | `benchmark/production_load_test.py`, `benchmark/stress_test.py`, `benchmark/locustfile.py`, `backend/adapters/mock_impl.py`, `backend/adapters/factory.py`, `backend/api/v1/health.py` | `[RESOLVED in Issue-0078]` 彻底移除 `production_load_test.py` 与 `stress_test.py` 中的 `asyncio.sleep` 假延迟、`simulate_network_delay`、`mock_system_state` 及硬编码 `PASS`，全面改由 `httpx.AsyncClient`（`base_url` / `ASGITransport(app)`）执行真实并发压测，并新增 `benchmark/locustfile.py` 对 `/api/v1/auth/login`、REST 业务端点及 `/api/v1/ws/chat` 开展真实 20/50 VU 并发基准测试；同步消除 `mock_impl.py`（`0.5ms`/`0.6ms`/`0.4ms`）与 `factory.py`（`wecom`/`dify` `0.1ms` 假 `"UP"`）硬编码延迟，改为真实 MySQL `SELECT 1` 与真实 HTTP 探针及 `"NOT_CONFIGURED"` 语义，并在 `/api/v1/health` 与 `/api/v1/health/integrations` 补充 `celery_worker` 与 `langfuse` 实测状态。 | 由 `backend/tests/unit/test_health_probes.py` 与 `test_production_hardening.py`（含 AST 零 `asyncio.sleep` 断言）持续守卫。 |
| **前端静态制度展示集** | `enterpriseKnowledgeDocs` | `frontend/src/data/knowledgeBase.js` | 同步自 `docs/sample_kb/` 的 6 份企业规章制度静态副本，供 `KnowledgeView.vue` 前端快速浏览与检索预览（其中文本内的 `confidentiality` 元数据仅作制度归档属性展示，**Issue-0056 不含 4 级安全密级切换功能**）。 |

### 6.4 离线 Agent 行为评测隔离桩（Issue-0099）

> 严格限定于离线评测与单元测试进程内部执行，**对生产运行时代码零侵入、零 MySQL 写入、零 Qdrant 锁/外部 HTTP 副作用**。

| 资产 / 桩组件 | 代码物理位置 | 隔离机制与行为说明 | 适用边界与退出清理 |
| :--- | :--- | :--- | :--- |
| **`_StubHybridRetriever` 与轨迹评测隔离环境** | `benchmark/eval_agent_trajectory.py` | 导入 `backend.*` 前强制设置 `TESTING=1`、`TEST_DATABASE_URL="sqlite:///:memory:"`、`USE_MOCK_SYSTEMS="true"`（含非 SQLite 失败即阻断校验）；每个任务/trial 使用独立 `sqlite:///:memory:`（`StaticPool`）+ `MemorySaver()` +  fresh `MockHRAdapter` / `MockERPAdapter` / `MockOAAdapter`；`--llm off` 下注入确定性 `_StubHybridRetriever` 替代 Qdrant/SiliconFlow 调用。 | 仅限 `eval_agent_trajectory.py` 离线轨迹评测；`finally` 块自动 `trial_engine.dispose()` 并恢复 `settings`、`RUNTIME_CONFIG_PATH`、`SessionLocal` 与 `get_hybrid_retriever`。 |
| **路由评测离线隔离桩** | `benchmark/eval_agent_routing.py` | `--llm off` 下重定向 `runtime_config.RUNTIME_CONFIG_PATH` 至临时不存在路径，关闭内部 LLM/OTel/Langfuse 开关，并将 `router_node.get_router_llm` 与 `slot_escape.get_slot_extractor_llm` 替换为触发即报 `AssertionError` 的防调用桩；按样本 `today` 锚定日期解析实现确定性字节一致输出。 | 仅限 `eval_agent_routing.py` 离线评测进程，`finally` 块完整恢复全局配置与函数引用。 |
| **`UserSimulator` 离线确定性策略与校准集** | `benchmark/user_simulator.py` | `--llm on` 时复用 `backend/core/llm.py` `get_eval_judge_llm`（受单次 `max_llm_calls` 上限与 reveal-on-ask 掩码/防泄漏审计约束）；`--llm off` 时采用确定性规则回复器（仅在被追问对应槽位时披露 `hidden_slots`）；内置 50 条人工标注对话 `CALIBRATION_DIALOGUES` 供 `--calibrate` 一致性核验（实测一致率 `1.0`）。 | 仅用于 `benchmark/` 离线评测与 `backend/tests/unit/test_agent_eval_metrics.py` 单测，不进入 `backend/` 生产运行时。 |
| **路由蒸馏与难例回流（`Issue-0101` · 零新增运行时 Mock）** | `backend/graph/routing/classifier_head.py`, `backend/core/telemetry_store.py`, `scripts/route_distill/label_with_llm.py` | `Issue-0101` **未引入任何生产运行时 Mock**：`route_hard_cases` 真实落库 MySQL 8.4（`TESTING=1` 下由 `telemetry_store` 安全隔离）；`label_with_llm.py` 仅提供离线 CLI `--dry-run` / 可注入 `label_fn` 测试桩；`classifier_head.py` 为纯 `numpy` 真实推理加载器（`allow_pickle=False`）。 | `ROUTER_HEAD_VERSION=""`、`ROUTER_SEMANTIC_SCORER="knn"`、`ROUTER_RULES_DISABLED=""`、`ROUTER_HARD_CASE_CAPTURE_ENABLED=True`（Shadow-Safe 默认态）；评测脚本 `_routing_runtime_isolation()` 关闭难例写入。 |

