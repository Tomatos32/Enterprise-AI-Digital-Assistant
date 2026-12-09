# Enterprise AI Digital Assistant - 项目进展与生产级深度改造路线图

> **当前阶段**：Demo 闭环基座（`Issue-0001 ~ Issue-0067`）已归档；正式进入 **生产级深度改造阶段（`Sprint P-01 ~ P-03` / `Issue-0068 ~ Issue-0078`）**  
> **核心目标**：迁库至本机 **MySQL 8.4**，消除核心链路“伪真实/孤儿空壳/假评测”，建成具备真实 RAG 检索重排与消融数据、真循环 Agent、Context Engineering、白盒 Trace 与一键容器交付的生产级项目  
> **关联文档**：[AGENTS.md](file:///g:/LLM_Learning/product/AGENTS.md) · [docs/DEFERRED_MODULES.md](file:///g:/LLM_Learning/product/docs/DEFERRED_MODULES.md) · [docs/MOCK_INVENTORY.md](file:///g:/LLM_Learning/product/docs/MOCK_INVENTORY.md) · [docs/FRONTEND_PROGRESS.md](file:///g:/LLM_Learning/product/docs/FRONTEND_PROGRESS.md)  
> **最后更新**：2026-12-07

---

## 1. 已闭环历史里程碑浓缩归档 (`Issue-0001 ~ Issue-0067` · Demo 底座)

```text
【Demo 底座与交互闭环 (Issue-0001~0067)】████████████████████████████ 100% (已归档 · 466 tests pass)
【生产级深度改造 (Issue-0068~0078)】      ████████████████████████████ 100% (11/11 · Sprint P-01~P-03 全部完成 · 526 tests pass)
```

| 阶段 | Issue 范围 | 已交付并保留的核心能力（浓缩） |
| :--- | :---: | :--- |
| **工程底座与前端工作台** | `Issue-0001~0037`<br/>`Sprint F-01~F-09` | FastAPI + Vue3 双主题通栏对话画布、Vue Bits `<ThoughtLine />` 思考流、WebSocket 双向流式与三层 Abort、Prometheus `/metrics`、Helm 模板与监控配置。 |
| **基础持久化与认知链路** | `Sprint R-01~R-04`<br/>`Issue-0038~0055` | `chat_sessions`/`chat_messages` 对话与思考链持久化、Qdrant 本地存储 + Markdown 结构化切片、BM25+Dense RRF、Ollama/OpenAI 统一客户端、`LLM_THINKING` 开关。 |
| **RBAC 控制面与工单闭环** | `Sprint R-05~R-07`<br/>`Issue-0056~0067` | 9 账号多部门角色隔离（`employee`/`manager`/`admin`，不含安全密级）、三大管理员控制面（`/admin/settings` `/admin/tasks` `/admin/monitoring`）、LLM-First 混合路由与 HyDE/动态目录、六大制度域闭环工单中心（`/tickets`）与 LangGraph `interrupt()` 审批恢复。 |

> **实测基线与真实差距（2026-12-03 代码审计结论）**：Demo 交互与测试基线（`466 passed`、`vite build` 0 错）已稳固，但底层仍存在 **6 处生产级硬缺口**：① 默认回退 SQLite 且无 Alembic；② Embedding 默认静默退化 SHA-256 伪向量、Reranker 为词面重合启发式、无真 PDF 表格/DOCX 解析且存在拒答失效 Bug；③ `eval_ragas.py` 静态 JSON 自测未调主链路、压测为 `asyncio.sleep`；④ `workflow.py` 为无环 DAG + 未用 `bind_tools` + `MemorySaver` 重启丢状态 + 主链路存在同步阻塞 I/O；⑤ 缺少 Context Engineering（Prefix Cache / 原子窗口 / 语义缓存）与白盒 Trace；⑥ 仓库残留多处未接入主链路的硬编码孤儿模块。

---

## 2. 本轮范围边界与孤儿模块处置原则

1. **数据库底座**：正式迁移至本机运行中的 **MySQL 8.4**（`enterprise_ai` 库、`utf8mb4`）并纳入 Alembic 标准迁移；仅测试隔离允许内存/临时库。
2. **明确搁置（本轮不做）**：**MCP 协议独立 Server 解耦**与 **Dify / n8n / 企微外部工作流真实联动**暂缓实施，详见 [docs/DEFERRED_MODULES.md](file:///g:/LLM_Learning/product/docs/DEFERRED_MODULES.md)（`DF-01` / `DF-02`）。
3. **P2 孤儿模块分流**：
   * **与 Demo 工单/审批闭环有关**（`saga_orchestrator.py`、`it/finance_subgraph` 权限与报销能力、`rbac.py` 用户目录）→ **去 Mock 并真实写入 MySQL 8.4**（`Issue-0075`）；
   * **重复引擎/缓存/遥测**（`core/database.py`、`llm_infra.py`、`llm_gateway.py`、`telemetry.py`）→ **合并收敛进主模块或原地升级**（`Issue-0068`/`0074`/`0077`）；
   * **非闭环纯空壳玩具**（`graph_rag.py`、`swarm_router.py`、`canary_controller.py`、`disaster_recovery.py`）→ **清除代码并登记远期搁置**（`Issue-0075`/`0076` 已完成物理清理）。

---

## 3. 生产级深度改造实施方案 (`Sprint P-01 ~ P-03` / `Issue-0068 ~ Issue-0078`)

> 共拆分为 **11 个中等工作量 Issue**，按 **P0 数据与检索基座 → P0/P1 编排与上下文引擎 → P1/P2 业务真库化、Trace 与交付** 顺序推进，避免单次需求过大导致开发混乱。

```text
Sprint P-01 (存储与 RAG 真实化 · P0)
  Issue-0068 [MySQL 8.4 正式迁库 + Alembic + DB模块收敛]
      ├──► Issue-0069 [真 Embedding + Cross-Encoder Rerank + 维度对齐 + 硬拒答与真引用修复]
      │        └──► Issue-0070 [PDF表格/DOCX 真实解析 + Parent-Child 切片 + BM25 同步]
      │                 └──► Issue-0071 [端到端真实 RAG 评测流水线 + 0/1 Rubric + 4组消融基准]
      │
Sprint P-02 (真循环 Agent、持久化与上下文工程 · P0/P1)
      ├──► Issue-0072 [LangGraph 环状 ReAct(bind_tools) + 校验自愈/死循环熔断 + 检索限次重检]
      ├──► Issue-0073 [MySQL/Redis 持久化 Checkpointer + 全链路异步化 + 并发限流/退避 + 并行召回]
      └──► Issue-0074 [Context Engineering: Prefix Cache 布局 + 原子窗口/摘要 + 工具裁剪 + 语义缓存]

Sprint P-03 (工单真库联动、减负、白盒 Trace 与容器交付 · P1/P2)
      ├──► Issue-0075 [工单闭环孤儿去 Mock + MySQL 8.4 事务联动 (Saga/域工具/用户表真读库)]
      ├──► Issue-0076 [非闭环空壳孤儿模块及对应单测清理 + MOCK/DEFERRED 台账收敛]
      ├──► Issue-0077 [全链路白盒 Trace (Langfuse/OTel) + 线上无参考抽样评分 + 点踩回归闭环]
      └──► Issue-0078 [前后端 Dockerfile/Compose 一键交付 + 真实健康探针 + Locust 真实压测]
```

### 3.1 Sprint P-01：存储底座升级、真实 RAG 与量化评测（P0）

| Issue | 优先级 | 核心目标 | 具体改动位置 | 具体改动趋势与验收口径 | 状态 |
| :--- | :---: | :--- | :--- | :--- | :---: |
| **Issue-0068** | `P0` | **本机 MySQL 8.4 正式迁库与 Alembic 标准迁移基座** | `backend/core/config.py`, `backend/db/session.py`, `backend/db/seed.py`, `backend/models/{user,inventory,purchase,ticket,approval,chat,feedback}.py`, `alembic.ini`(新增), `backend/migrations/`(新增), `backend/scripts/init_db.py`(新增), `backend/core/database.py`(移除), `backend/tests/unit/{test_db_routing,test_ticket_closed_loop,test_mysql_schema_and_fk}.py` | ① 默认直连本机 MySQL 8.4（`enterprise_ai` 库、`utf8mb4`），取消静默回退 `enterprise_ai_demo.db`（仅 pytest `TESTING=1` 显式隔离）；② 用 Alembic 初始迁移（`20261203_0001`）替代 `session.py` 手写 `_SCHEMA_COLUMN_MIGRATIONS` 补丁，补齐 8 张 ORM 表 `SET NULL`/`CASCADE` 外键与高频复合索引；③ 收敛移除孤儿重复文件 `backend/core/database.py`；④ `init_db.py --verify` 在本机 MySQL 8.4 实测建库、迁移、种子写入与全表读写校验通过（`471 passed`、`95/100 APPROVED`）。 | `[DONE]` |
| **Issue-0069** | `P0` | **真 Embedding、双模 `bge-reranker-v2-m3`、硬拒答与真引用修复** | `backend/pyproject.toml`, `backend/core/{config,runtime_config}.py`, `backend/api/v1/{admin_config,chat_ws}.py`, `backend/rag/{embeddings,vector_store,retriever}.py`, `backend/scripts/ingest_knowledge.py`, `backend/graph/nodes/generate_node.py`, `backend/tests/unit/{test_retrieval,test_vector_store,test_knowledge_ingestion,test_hard_refusal_and_citations}.py` | ① 接入真实 `fastembed` (`BAAI/bge-small-zh-v1.5`, 512-d ONNX) 与 OpenAI/SiliconFlow API，消除非测试态静默 SHA-256 伪向量与 `_adapt_dimension()` 失真，落地 `ensure_collection_aligned()` + `_close_and_delete_collection()` 动态对齐重建（Qdrant `61` pts, `512`-d `dimension_aligned=True`）；② 实现双模 `BAAI/bge-reranker-v2-m3`（SiliconFlow `/v1/rerank` + `meta.tokens` 观测、本地 CUDA FP16/ONNX 显存共存、`auto` 互备、`lexical_fallback` 显式标注及 `rerank_*` 运行态白名单与密钥掩码）；③ 移除 `generate_node.py` `len > 20` 与低分绕过漏洞，落实工程层硬拒答；④ 替换 `chat_ws.py` `SOP-2026-0{idx}` 为 `{source_file}::{section_path}::{chunk_id}` 真引用并联动拒答门禁（`486 passed`、`100/100 APPROVED`）。 | `[DONE]` |
| **Issue-0070** | `P0` | **真实企业文档解析（PDF 表格/DOCX）与 Parent-Child 分层切片** | `backend/pyproject.toml`, `backend/core/{multimodal_parser,knowledge_ledger}.py`, `backend/rag/{loader,splitter,vector_store,retriever}.py`, `backend/tasks/ingestion_tasks.py`, `backend/scripts/ingest_knowledge.py`, `backend/api/v1/{knowledge,chat_ws}.py`, `frontend/src/views/AdminTasksView.vue`, `backend/tests/unit/{test_multimodal_parser,test_knowledge_ingestion,test_parent_child_retrieval}.py` | ① 引入 `pdfplumber`/`pymupdf` (`fitz`) + `python-docx` + `tiktoken`，重构 `multimodal_parser.py` 与 `loader.py`（PDF 合并/多行单元格表格转 Markdown、坐标多栏重排与跨页合并；DOCX 按文档流顺序解析标题层级与合并表格；对齐 `.docx` 上传白名单与 `AdminTasksView.vue` 格式图标/过滤）；② 落地 `splitter.py` `parent_child_v1` 分层切片（~256-token Child 建向量与 BM25 索引、~1024-token Parent 绑定 `parent_id`/`parent_content`、超大 Markdown/HTML 表格按行边界切分并保留表头）；③ 升级 `vector_store.py`（`expected_chunking_version` 自动对齐重建、按文件名删旧点及 `reconcile_collection_with_docs()`）与 `retriever.py`（Child 重排 + `coalesce_parent_chunks()` 同 Parent 去重与 `parent_content` 回填、跨进程上传同步），联动 `chat_ws.py` `matched_child_content` 摘要与 `generate_node.py` 硬拒答（`495 passed`、`100/100 APPROVED`、Qdrant `80` 内置/`82` 实测点位 `parent_child_v1`）。 | `[DONE]` |
| **Issue-0071** | `P0` | **端到端真实 RAG 评测流水线与 4 组消融实验基准** | `backend/rag/retriever.py`, `backend/core/llm.py`, `benchmark/{eval_ragas.py,test-dataset.json,evaluation_report.md,ablation_results.json}`, `backend/tests/unit/{test_eval_pipeline,test_eval_gate}.py` | ① 扩展 `HybridRetriever.retrieve()` 4 个 keyword-only 默认 `True` 消融开关并新增非思考裁判工厂 `get_eval_judge_llm()`；② 重写 `eval_ragas.py`：移除静态 JSON 自测与 `+0.66/+0.65/+0.5` 保底常数、`"bad_cases": []` 及 Emoji，打通真实 `QueryRewriter` + `HyDE` + `HybridRetriever` + `generate_node` 硬拒答生成链路与 Qdrant 只读锁守卫；③ 落地 100 题 Golden Dataset `v2.0.0`（80 可答 + 20 拒答、16 多轮、49 表格数值、0 Harness 题）；④ 实测 4 组消融（G1~G4 共 400 次评测），G4 达成 `Faithfulness=0.9567`、`Recall@5=0.9437`、`MRR@5=0.9437`、`Hits@5=0.9625`、`RefusalAcc=0.9400`、`Answer Relevancy=0.8053`（`499 passed, 0 failed`、`95/100 APPROVED`）。 | `[DONE]` |

### 3.2 Sprint P-02：真循环 Agent 编排、持久化 Checkpointer 与上下文工程（P0 / P1）

| Issue | 优先级 | 核心目标 | 具体改动位置 | 具体改动趋势与验收口径 | 状态 |
| :--- | :---: | :--- | :--- | :--- | :---: |
| **Issue-0072** | `P0` | **LangGraph 环状 ReAct 工具引擎、校验自愈与限次重检** | `backend/pyproject.toml`, `backend/core/{config,llm}.py`, `backend/tools/{registry,slot_extractor}.py`, `backend/graph/{state,workflow}.py`, `backend/graph/nodes/{__init__,agent_node,tool_node,retrieve_node,router_node,generate_node}.py`, `backend/api/v1/chat_ws.py`, `backend/tests/unit/{test_graph_topology,test_tools,test_slot_extractor}.py` | ① 保留高频简单意图快速通道，新建 `agent_node.py` 与 `agent <-> tool` 循环边，在 `LocalEnterpriseChatModel`/`NativeOllamaChatModel`/`ResilientChatModel` 实现 `bind_tools()` 与 `ToolMessage`/`tool_calls` 转换及非思考 `get_agent_llm()`，并在 `tool_node.py` 通过 `asyncio.gather` 并发执行多工具；② 引入 `json-repair` + 6 工具 Pydantic v2 `args_schema` 与 `Exception Grounding` 自愈（`TOOL_MAX_RETRIES=2`），落地规范化 `(tool_name, args)` MD5 重复调用熔断器与 `AGENT_MAX_STEPS=6`/`AGENT_MAX_TOKEN_BUDGET=12000` 硬上限；③ `retrieve_node.py` + `workflow.py` 实现低分最多 1 次扩写重检环（`RETRIEVAL_MAX_RETRIES=1`），仍低分走 `Issue-0069` 硬拒答，并在 `chat_ws.py` 隔离 `agent`/`internal_agent` 流式输出；④ `slot_extractor.py` 从 `2,097` 行瘦身至 `512` 行（`-75.58%`），基于 `departments.py` 与 `User`/`Inventory` DB 实体校验保留公共 API、策略 5.1A/5.2A 与 5,000 元审批门槛（`513 passed, 0 failed`、`ruff` 0 errors、`mypy` 0 new errors、`100/100 APPROVED`）。 | `[DONE]` |
| **Issue-0073** | `P0` | **持久化 Checkpointer、全链路异步化与并发限流退避** | `backend/core/{config,http_pool,resilience,llm}.py`, `backend/db/session.py`, `backend/main.py`, `backend/models/{__init__,checkpoint}.py`, `backend/migrations/versions/20261206_0002_add_langgraph_checkpointer_tables.py`, `backend/graph/{checkpointer,workflow}.py`, `backend/graph/nodes/{approval_node,generate_node,router_node,agent_node,retrieve_node}.py`, `backend/rag/{vector_store,embeddings,retriever,query_rewriter,hyde}.py`, `backend/tools/{registry,slot_extractor}.py`, `backend/tools/impl/*_tools.py`, `backend/adapters/{base,mock_impl,production_impl}.py`, `backend/api/v1/{approval,chat_ws,chat,health,knowledge,monitoring}.py`, `backend/tests/unit/{test_db_routing,test_checkpoint_persistence,test_async_resilience_and_rag}.py` | ① 新增 `SQLAlchemyCheckpointSaver`（动态 `SessionLocal()` + 3 张 MySQL `LONGBLOB` 表 `20261206_0002` + 可选 Redis L1 缓存 + `WRITES_IDX_MAP`），替换 `MemorySaver()` 实现重启/图重建后 `thread_id` 状态与 `Command(resume=...)` HITL 恢复；② 落地 Loop 级 `http_pool.py`（`trust_env=False`、`WeakKeyDictionary`、`close_if_not_pooled`）与 `resilience.py`（`LLM`/`EMBEDDING`/`RERANK`/`ADAPTER` 信号量 + 带抖动指数退避 + `Retry-After` + 多 Provider Failover/`local_fallback`）并在 `lifespan` 优雅清理；③ 全链路异步化：`vector_store.py` `_QDRANT_CLIENT_LOCK` `local_storage` `.lock` 协调移交与 `AsyncQdrantClient`、`aembed_batch`/`arerank`、`HybridRetriever.aretrieve()` (`Dense \|\| BM25 \|\| HyDE`)、安全短查询旁路（6 项护栏保多轮消解与自定义域）、非阻塞 `Production*Adapter` 与 `ToolRegistry` (`async_func` / `asyncio.to_thread`)；④ `526 passed, 0 failed`（+13 专项单测）、`ruff` 0 errors、`mypy` 42 修改文件 0 errors、Alembic `20261206_0002 (head)` / 11 ORM 表、`95/100 APPROVED`。 | `[DONE]` |
| **Issue-0074** | `P1` | **Context Engineering：Prefix Cache、原子窗口与语义缓存** | `backend/core/{config,metrics,context_window,llm,redis}.py`, `backend/tools/registry.py`, `backend/graph/{state.py,nodes/{generate_node,agent_node,router_node}.py}`, `backend/api/v1/{monitoring,chat_ws}.py`, `backend/main.py`, `backend/core/{llm_infra,llm_gateway}.py`(移除), `backend/tests/unit/{test_context_window,test_llm_infra,test_admin_monitoring_api,test_metrics,test_hard_refusal_and_citations}.py`, `backend/tests/unit/test_ab_testing.py`(移除) | ① 新建 `context_window.py` 落地 Static-First Prefix Cache 物理布局（静态 `SystemMessage[0]` 与字母序 `Tool Schemas` 严格前置，`[动态上下文]` 后置）并兼容 `extract_token_usage()` 跨引擎解析 `cached_tokens` 接入 `llm_cached_tokens_total{model}` 与 `/admin/monitoring/overview`；② 以 `tiktoken` (`cl100k_base`) `AtomicTurnFrame` 原子对话帧整帧淘汰替代硬切片（零孤立 `ToolMessage`）、结构化 `trim_tool_output()` 裁剪及非阻塞 `asummarize_overflow_frames()`（`thinking=False`/`streaming=False`/`callbacks=[]`/`internal_summarizer` 流隔离/`local_fallback`）；③ 将 `llm_infra.py` Redis 缓存与命中遥测并入 `llm.py` (`SemanticPromptCache`)，移除冗余 `llm_infra.py`、`llm_gateway.py` 与 `test_ab_testing.py`（全仓 `0` 残留引用、`529 passed, 0 failed`、`ruff` 0 errors、`mypy` 18 文件 0 errors、`100/100 APPROVED`）。 | `[DONE]` |

### 3.3 Sprint P-03：工单真库联动、孤儿减负、白盒 Trace 与容器交付（P1 / P2）

| Issue | 优先级 | 核心目标 | 具体改动位置 | 具体改动趋势与验收口径 | 状态 |
| :--- | :---: | :--- | :--- | :--- | :---: |
| **Issue-0075** | `P2→P1` | **工单闭环孤儿去 Mock 与 MySQL 8.4 真实事务联动** | `backend/models/user.py`, `backend/migrations/versions/20261206_0003_add_user_auth_columns.py`, `backend/db/seed.py`, `backend/core/{rbac,saga_orchestrator,context_window}.py`, `backend/api/v1/{auth,approval,tickets}.py`, `backend/adapters/mock_impl.py`, `backend/tools/{registry,slot_extractor}.py`, `backend/tools/impl/{__init__,permission_tools,reimbursement_tools}.py`, `backend/graph/nodes/{approval_node,tool_node,router_node}.py`, `backend/graph/{swarm_router,subgraphs/*}`(移除), `benchmark/production_load_test.py`, `backend/tests/unit/{test_saga_rollback,test_subgraphs,test_tools,test_auth_role_isolation,test_mysql_schema_and_fk,test_production_hardening}.py`, `test_swarm_collaboration.py`(移除) | ① 清除 `saga_orchestrator.py` `EnterpriseSystemState`/`mock_enterprise_systems` 及 6 个内存模拟函数，落地真实 MySQL Saga（审批通过原子扣减 `inventories.stock`、目录外物品平滑跳过、创建关联 `Ticket`+`workflow_logs` 与 `Purchase` 并回填 `Approval.purchase_id`/`ticket_id`；失败/驳回执行 LIFO 逆序补偿与幂等回滚，`<=5000` 元 `create_purchase` 原子扣减库存）；② 新增 `grant_system_permission` 与 `submit_reimbursement` 真实写 `tickets`/`approvals` 工具（`ToolRegistry` 6→8 工具），物理移除 `swarm_router.py`/`graph/subgraphs/*`/`test_swarm_collaboration.py` 并更新 `benchmark/production_load_test.py`；③ `users` 新增 5 个认证列（Alembic `20261206_0003`）与幂等 `seed_demo_users()`（10 用户：9 演示账号 + `EMP-1003` 禁用登录），`rbac.py`/`auth.py`/`tickets.py`/`mock_impl.py` 彻底清除 `MOCK_USERS_DB`（`537 passed, 0 failed`、`ruff` 0、`mypy` 68 文件 0 errors、Alembic `20261206_0003 (head)`、`100/100 APPROVED`）。 | `[DONE]` |
| **Issue-0076** | `P2` | **非闭环空壳孤儿模块清理与文档台账收敛** | `backend/core/graph_rag.py`(移除), `backend/ops/{__init__,canary_controller,disaster_recovery}.py`(移除), `benchmark/{canary_rollout_inspector,disaster_recovery_drill}.py`(移除), `backend/tests/unit/{test_graph_rag,test_canary_rollout,test_disaster_recovery_ops}.py`(移除), `backend/graph/nodes/{retrieve_node,generate_node}.py`, `backend/api/v1/chat_ws.py`, `backend/tests/unit/{test_admin_config_rbac,test_graph_topology,test_contextual_query_rewriter,test_hard_refusal_and_citations,test_production_hardening}.py`, `docs/{MOCK_INVENTORY,DEFERRED_MODULES}.md` | ① 物理清理 9 个孤儿/模拟器/脚本/单测文件及 `backend/ops/` 目录（`deployments/helm/` 完整保留），解耦 `retrieve_node.py` / `generate_node.py` / `chat_ws.py` 静态图谱旁路并重构/加固对应单测，全仓残留引用清零；② 收敛 `DEFERRED_MODULES.md`（`DF-05`~`DF-07` 标记已移除）与 `MOCK_INVENTORY.md` `V2.12` 台账；③ `512 passed, 0 failed`（定向 6 套件 `59 passed`）、`ruff` 0、`mypy` 8 文件/154 全仓 `0` 新增、`100/100 APPROVED`。 | `[DONE]` |
| **Issue-0077** | `P1` | **全链路白盒 Trace（Langfuse/OTel）与点踩回归闭环** | `backend/pyproject.toml`, `backend/core/{config,metrics,telemetry}.py`, `backend/main.py`, `backend/graph/{workflow,nodes/{retrieve_node,generate_node}}.py`, `backend/api/v1/{chat_ws,feedback,monitoring}.py`, `benchmark/export_badcases.py`(新增), `docker-compose.yml`, `frontend/src/{composables/useChatStream.js,components/{ChatContainer.vue,chat/MessageItem.vue},views/AdminMonitoringView.vue}`, `backend/tests/unit/test_telemetry.py` | ① 废除孤立内存 `SpanRecord` 列表，升级 `telemetry.py` 为真实 OpenTelemetry + Langfuse v2 双栈 `EnterpriseTraceCallbackHandler`（挂载 `TracingMiddleware`、`workflow.py`、`retrieve_node`/`generate_node` 与 `chat_ws.py`，追踪节点输入输出、耗时、`rerank_score`/`score`/`bm25_score`、`cached_tokens`/`cache_hit`、PII/密钥递归脱敏及离线/`TESTING=1` 零阻塞降级）并在 `docker-compose.yml` 补齐 `langfuse` + `langfuse-postgres` 服务；② 落地流后全异步无参考 `evaluate_reference_free_faithfulness()`（`thinking=False`/`streaming=False`/`callbacks=[]`/超时 + `_score_reference_free_lexical()` 兜底），`< 0.7` 触发 `faithfulness_low` 告警标签、Prometheus 指标及 `AdminMonitoringView.vue` Section 3.6 单色质检卡片；③ `chat_ws.py` `complete` 下发 `message_id` 联动 `MessageItem.vue`/`useChatStream.js` 真实点赞/点踩（严守 `DF-04` 与零黑话/零 Emoji），`feedback.py` 自动富化/脱敏快照并上报 Langfuse，新增 `export_badcases.py` 导出 `score == -1` 样本并内置黄金集 `80..120`/`0.15..0.25` 门禁与 `--run-eval` 闭环（`521 passed, 0 failed`、`ruff` 0、`mypy` 12 文件 0、`vite build` 7,925 模块 0 错、`verify_frontend_dejargon.py` 0 违规、`95/100 APPROVED`）。 | `[DONE]` |
| **Issue-0078** | `P1` | **可运行容器化一键交付与 Locust 真实并发压测基准** | `Dockerfile`(新增), `.dockerignore`(新增), `backend/scripts/docker_entrypoint.sh`(新增), `frontend/Dockerfile`(新增), `frontend/nginx.conf`(新增), `docker-compose.yml`, `backend/pyproject.toml`, `backend/core/config.py`, `backend/db/session.py`, `backend/api/v1/{auth,health}.py`, `backend/graph/checkpointer.py`, `backend/adapters/{mock_impl,factory}.py`, `benchmark/{locustfile.py,load_test_report.md,load_test_results.json}`(新增), `benchmark/{production_load_test,stress_test}.py`, `backend/tests/unit/{test_health_probes,test_production_hardening}.py` | ① 新增前后端 `Dockerfile`、`frontend/nginx.conf`（`/api/` + `/api/v1/ws/` Upgrade + SPA `try_files`）与 `docker_entrypoint.sh`，更新 `docker-compose.yml`（8 服务 `backend`/`frontend`/`celery-worker`/`mysql:8.4`/`redis`/`qdrant`/`langfuse-postgres`/`langfuse` + `service_healthy` 依赖、`docker compose config -q` EXIT=0）；② 改造 `mock_impl.py`（`SELECT 1` + `asyncio.to_thread` + 实测 `latency_ms`）、`factory.py`（`wecom`/`dify` 消除 `0.1ms` 假 `"UP"` 并支持 `"NOT_CONFIGURED"` 与真实 HTTP 探针及动态 `overall_status`）与 `health.py`（补充 `checks`、`celery_worker` 与 `langfuse` 实测），同步落地 `auth.py` 按需种子化与 `checkpointer.py` MySQL `QueuePool` 释放全局锁优化；③ 彻底淘汰 `production_load_test.py`/`stress_test.py` `asyncio.sleep` 假延迟与 Emoji，落地 `benchmark/locustfile.py` 实测 20 VU (`462` reqs, `0%` err, `23.30 RPS`, WS `TTFT P50=250 ms`) 与 50 VU (`890` reqs, `0%` err, `35.84 RPS`, WS `TTFT P50=1,100 ms`)，Auth 登录 MySQL 并发优化 `+186.1%` QPS（`526 passed, 0 failed`、`ruff` 0、`mypy` 12 文件 0、`vite build` 7,925 模块 0 错、`dejargon` 0 违规、`90/100 APPROVED`）。 | `[DONE]` |

---

## 4. 暂缓搁置与明确剔除摘要

> 完整搁置原因、代码锚点与重启触发条件见独立台账：[docs/DEFERRED_MODULES.md](file:///g:/LLM_Learning/product/docs/DEFERRED_MODULES.md)。

| 类别 | 模块项 | 处置状态 |
| :--- | :--- | :---: |
| **本轮搁置（原 P1 #6）** | MCP 协议独立 Server 解耦（`DF-01`）；Dify / n8n / 企微 Webhook 外部工作流真实联动（`DF-02`） | `⏸️ DEFERRED` |
| **历史前端搁置** | 外部工作流编排页 `/workflows`（`DF-03`）；DPO 标注工作台 `/eval` `/feedback`（`DF-04`） | `⏸️ DEFERRED` |
| **P2 剥离远期项** | 真 Neo4j GraphRAG（`DF-05`）；真 LLM Multi-Agent Swarm（`DF-06`）；K8s 金丝雀/容灾控制器（`DF-07`） | `⏸️ DEFERRED` |
| **永久剔除** | 4 级安全密级前端切换与密级演示（`EX-01`） | `❌ EXCLUDED` |
