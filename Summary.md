# Enterprise AI Digital Assistant - 项目全量开发交接摘要与下阶段演进蓝图 (Summary.md)

> **文档用途**：面向新对话窗口的一键式上下文承接与工程交接档案  
> **基准分支**：`feat/frontend-modernization-copilot`  
> **当前日期**：2026-12-15  
> **当前工程模式**：**PRODUCTION HARDENING & UX DEEPENING MODE**（`Sprint R-05 ~ R-07`、`Sprint P-01 ~ P-03 / Issue-0068 ~ Issue-0078`、`Issue-0079 ~ Issue-0080`、`Sprint U-01 ~ U-02 / Issue-0081 ~ Issue-0085` 已全量闭环；`Sprint U-03` 推进中，`Issue-0086 ~ Issue-0087` 已闭环）  
> **关联权威文档**：[AGENTS.md](file:///g:/LLM_Learning/product/AGENTS.md) · [docs/PROJECT_PROGRESS.md](file:///g:/LLM_Learning/product/docs/PROJECT_PROGRESS.md) · [docs/FRONTEND_PROGRESS.md](file:///g:/LLM_Learning/product/docs/FRONTEND_PROGRESS.md) · [docs/MOCK_INVENTORY.md](file:///g:/LLM_Learning/product/docs/MOCK_INVENTORY.md) · [docs/plans/sprint-active.md](file:///g:/LLM_Learning/product/docs/plans/sprint-active.md)

---

## 一、全局开发进度全景 (Milestone Snapshot)

| 阶段 / 战役代号 | 核心交付范围 | 物理闭环状态 |
| :--- | :--- | :---: |
| **Bootstrap / Dev / Staging (Sprint 1~30)** | `Issue-0001` ~ `Issue-0037` 全量闭环：FastAPI + LangGraph 状态机、Qdrant/BM25/RRF 混合检索、多模态解析、Celery 异步任务、三态熔断器、Saga 回滚、安全护栏、Helm 编排、压测与投产签发 (`docs/PRODUCTION_SIGNOFF.md`) | `[DONE] 100%` |
| **前端现代化重构 (Sprint F-01~F-09)** | Vue 3 + Tailwind CSS + Pinia + Vuebits 12 大旗舰动效组件（`PromptBar`, `ThoughtLine`, `CallChip`, `FolderFloat`, `LineSidebar`, `StatusMark`, `FuseButton` 等）+ Hugeicons/Lucide 双核矢量图标 + 象牙白/曜石灰双主题无闪烁拟合 | `[DONE] 100%` |
| **务实真实化攻坚 (Sprint R-01~R-04)** | `Issue-0038` ~ `Issue-0055` 全量闭环：MySQL/SQLite 会话与 CoT 持久化、FastEmbed/OpenAI/LocalSemantic 向量底座、NativeOllama 极速推理与 `LLM_THINKING` 开关、QueryRewriter v1 与 Rerank 截断、WS 心跳隔离与发送解锁 | `[DONE] 100%` |
| **RBAC 基座与管理员控制面 (Sprint R-05)** | `Issue-0056` ~ `Issue-0059` 全量闭环：JWT 三角色隔离 (`employee`/`manager`/`admin`)、`/admin/settings` 模型与 RAG 热配置台、`/admin/tasks` 知识库上传与异步解析中心、`/admin/monitoring` 遥测/工具审计/SLA 看板（`AdminSlotPlaceholderView` 已退役） | `[DONE] 100%` |
| **认知意图路由与语境改写 (Sprint R-06)** | `Issue-0060` ~ `Issue-0063` 全量闭环：三层混合认知路由、三段式多轮改写与跨领域软加权检索、双层混合语义槽位提取与全站中性单色重塑、黄金评测与对抗矩阵、认知策略热配置与 `telemetry.cognitive` 诊断联动、历史遗留测试清零 (`Issue-0063` Score: 95/100 `APPROVED`) | `[DONE] 100%` |
| **HyDE 检索增强、LLM-First 融合认知与六部门闭环工单 (Sprint R-07)** | `Issue-0064` `[DONE]` + `Issue-0065` `[DONE]` + `Issue-0066` `[DONE]` + `Issue-0067` `[DONE]`：`Issue-0064` 完成 `docs/HYDE_DESIGN.md`、`hyde.py` 瞬态 HyDE 向量/BM25/Rerank 融合与模糊报障加固；`Issue-0065` 新建 `kb_catalog.py` 动态目录摘要与单次融合通道及 `5.0s` 超时遥测联动；`Issue-0066` 重构 `ChatContainer.vue`/`ChatInput.vue`/`ChatView.vue` 为无边框通栏 `--bg-main` 画布并完成 `kb_catalog.py` H1-H3 可见性、口语 `FILLER_PREFIX_RE` 与 `retriever.py` 二元组/章节标题匹配；`Issue-0067` 新建 `departments.py`（6 大规范部门与 8 类工单）与 `/api/v1/tickets` 闭环工作流，扩展 `rbac.py`/`auth.py` 至 9 演示账号并透传 `department_code`，升级 `Ticket`/`Approval` 表列并接入 `/api/v1/approval/mine` 与前端 `/tickets` 工单协同中心（`ticketStore.js` + `TicketCenterView.vue` + 9 账号分组切换）并强化 6 部门路由抽槽与 `state.user_id` 防伪造护栏 (`Score: 100/100 APPROVED`) | `[DONE] 100%` |
| **生产级 MySQL 8.4 迁库与真实 RAG 基座 (Sprint P-01)** | `Issue-0068` `[DONE]` + `Issue-0069` `[DONE]` + `Issue-0070` `[DONE]` + `Issue-0071` `[DONE]`：`Issue-0068` 完成本机 MySQL 8.4 (`enterprise_ai` / `utf8mb4`) 迁库、Alembic (`20261203_0001`) 与 8 表外键索引 (`95/100 APPROVED`)；`Issue-0069` 落地真实 `fastembed` (`BAAI/bge-small-zh-v1.5`, 512-d ONNX) 与 OpenAI/SiliconFlow Embedding（消除非测试态 SHA-256 静默降级）、`ensure_collection_aligned()` Qdrant 动态维度重建、双模 `BAAI/bge-reranker-v2-m3`（SiliconFlow `/v1/rerank` + 本地 CUDA FP16/ONNX 共存与 Failover、`rerank_*` 热配置与密钥掩码）、`generate_node` 工程层硬拒答与 `chat_ws` 真实 `{source_file}::{section_path}::{chunk_id}` 引用追踪 (`100/100 APPROVED`)；`Issue-0070` 落地 `pdfplumber`/`pymupdf` PDF 真实表格与 `python-docx` DOCX 解析、`parent_child_v1` 分层切片（256-token Child / 1024-token Parent + 超大表格保留表头）、`coalesce_parent_chunks()` Child 重排与 Parent 回填、版本感知重建与跨进程 BM25/Qdrant 同步及 `AdminTasksView.vue` `.docx` 支持 (`100/100 APPROVED`)；`Issue-0071` 新增 `HybridRetriever.retrieve()` 4 项消融开关与 `get_eval_judge_llm()`，重写 `benchmark/eval_ragas.py`（移除静态自测与保底常数，接入真实检索+`generate_node`、0/1 原子声明 Rubric 与 Qdrant 锁守卫），落地 100 题 Golden Dataset `v2.0.0` 并实测 4 组消融（G4 `Faithfulness=0.9567`、`Recall@5=0.9437`、`RefusalAcc=0.9400`、`95/100 APPROVED`） | `[DONE] 100%` |
| **环状 ReAct、持久化 Checkpointer 与上下文工程 (Sprint P-02)** | `Issue-0072` `[DONE]` + `Issue-0073` `[DONE]` + `Issue-0074` `[DONE]`：`Issue-0072` 落地 `agent <-> tool` 环状 ReAct、`json-repair` + Pydantic 自愈、MD5 熔断、`retrieve -> retrieve` 限次重检及 `slot_extractor.py` 瘦身 (`100/100 APPROVED`)；`Issue-0073` 落地 `SQLAlchemyCheckpointSaver`（MySQL 8.4 三表 `20261206_0002` + 可选 Redis L1 缓存 + `aget_state`/`Command(resume=...)` 跨重启 HITL 恢复）、Loop 级 `http_pool` (`trust_env=False`) 与 `resilience` 信号量/抖动退避/多 Provider Failover、`vector_store` `_QDRANT_CLIENT_LOCK` 与 `AsyncQdrantClient`、`HybridRetriever.aretrieve()` (`Dense \|\| BM25 \|\| HyDE`)、6 项护栏短查询旁路及异步工具/适配器卸载 (`95/100 APPROVED`)；`Issue-0074` 落地 `context_window.py` Static-First Prefix Cache 物理布局、字母序 Tool Schemas、`tiktoken` `AtomicTurnFrame` 原子窗口与工具裁剪、非阻塞 `asummarize_overflow_frames` (`internal_summarizer` 流隔离)、`extract_token_usage` + `llm_cached_tokens_total` 与 `/admin/monitoring/overview` 观测，并将 Redis `SemanticPromptCache` 并入 `llm.py`，清理删除 `llm_infra.py`/`llm_gateway.py`/`test_ab_testing.py`（`529 passed, 0 failed`、`100/100 APPROVED`） | `[DONE] 100% (3/3)` |
| **工单真库联动、孤儿减负、白盒 Trace 与容器交付 (Sprint P-03)** | `Issue-0075` `[DONE]` + `Issue-0076` `[DONE]` + `Issue-0077` `[DONE]` + `Issue-0078` `[DONE]`：`Issue-0075` 扩展 `users` 5 个认证列（Alembic `20261206_0003` + 幂等 `seed_demo_users()` 10 用户）并清除 `MOCK_USERS_DB`、落地真实 MySQL Saga 与 `grant_system_permission`/`submit_reimbursement` 工具及清理 `swarm_router`/`subgraphs`（`537 passed, 0 failed`、`100/100 APPROVED`）；`Issue-0076` 物理清理 `graph_rag.py`、`backend/ops/*` 等 9 个孤儿/模拟器/脚本/单测文件（完整保留 `deployments/helm/`）并收敛 `MOCK_INVENTORY.md` 与 `DEFERRED_MODULES.md`（`512 passed, 0 failed`、`100/100 APPROVED`）；`Issue-0077` 升级 `telemetry.py` 为真实 OpenTelemetry + Langfuse v2 双栈 `EnterpriseTraceCallbackHandler`（PII/密钥脱敏与离线零阻塞降级）、补齐自托管 `langfuse`/`langfuse-postgres` 服务、落地流后异步无参考 Faithfulness 抽样与点踩快照自动补全/`benchmark/export_badcases.py` 回归闭环（`521 passed, 0 failed`、`95/100 APPROVED`）；`Issue-0078` 补齐根目录 `Dockerfile`、`.dockerignore`、`backend/scripts/docker_entrypoint.sh`、`frontend/Dockerfile`、`frontend/nginx.conf` 与 8 服务 `docker-compose.yml`（`mysql:8.4` + `service_healthy` 依赖，`docker compose config -q` EXIT=0）；改造 `mock_impl.py`（`SELECT 1` + `asyncio.to_thread`）、`factory.py`（`wecom`/`dify` 消除 `0.1ms` 假 `"UP"` 并支持 `"NOT_CONFIGURED"` 与真实 HTTP 探针及动态 `overall_status`）与 `health.py`（补充 `checks`/`celery_worker`/`langfuse` 实测），落地 `auth.py` 按需种子化（MySQL 并发 `+186.1%` QPS）与 `checkpointer.py` MySQL `QueuePool` 释放全局锁优化；新增 `benchmark/locustfile.py` 并彻底清除 `production_load_test.py`/`stress_test.py` `asyncio.sleep` 假延迟，实测 Locust 20 VU（`462` reqs, `0%` err, `23.30 RPS`, WS `TTFT P50=250 ms`）与 50 VU（`890` reqs, `0%` err, `35.84 RPS`, WS `TTFT P50=1,100 ms`）真并发基准（`526 passed, 0 failed`、`90/100 APPROVED`） | `[DONE] 100% (4/4)` |
| **Windows 端口探测与启停脚本加固 (Production Hardening)** | `Issue-0079` `[DONE]` + `Issue-0080` `[DONE]`：`Issue-0079` 新增零依赖 `scripts/resolve_port.py`（基于 `127.0.0.1` 真实 `socket.bind` 跳过 `WinError 10013` / `EACCES` / `EADDRINUSE`，支持 `BACKEND_PORT` 覆盖、候选顺延 `(8000, 18000, 18001, 28000, 38000, 8080)` 与动态临时端口兜底）并联动升级 `frontend/vite.config.js`（`loadEnv` + `resolveApiProxyTarget(mode)`）与 `test_port_resolver.py`（`16 passed`，全仓 `542 passed, 0 failed`，`100/100 APPROVED`）；`Issue-0080` 将 `start_app.bat`、`stop_app.bat` 与 `start_demo.bat` 重构为 100% 纯 ASCII (`0x00..0x7F`) + CRLF + `goto` 分支入口并委托 UTF-8 BOM + CRLF PowerShell 5.1 编排脚本（新增 `scripts/start_app.ps1`、`scripts/stop_app.ps1` 并对齐 `start_demo.ps1`），彻底根治 `chcp 936`/`65001` 下 `cmd.exe` 多字节错位解析（`'浸式' is not recognized...`），新增 `backend/tests/unit/test_launcher_encoding.py`（`13 passed`，跨代码页干跑 `6/6 PASS`，定向 `29 passed`，全仓 `554/555` + 独立复跑 `14/14` `7.76s` 零回归，`100/100 APPROVED`） | `[DONE] 100% (2/2)` |
| **体验自然化与工单交互深化 (Sprint U-01 ~ U-02)** | `Issue-0081` `[DONE]` + `Issue-0082` `[DONE]` + `Issue-0083` `[DONE]` + `Issue-0084` `[DONE]` + `Issue-0085` `[DONE]`：`Issue-0081` 重构 `context_window.py`、`llm.py`、`generate_node.py` 与 `chat_ws.py`，彻底移除 `[RAG/Tool/Chat Answer]:`、`【依据制度】`、`执行结果汇报` 与工单内部编号/P3/SLA 倾倒，落地 `strip_internal_answer_tags` / `strip_tool_receipt_noise` / `distill_tool_payload` / `distill_approval_outcome`、`StreamingAnswerTagFilter`、`metadata["answer_kind"]` 及 WS `complete.answer_kind`（`560 passed, 0 failed`，`100/100 APPROVED`）；`Issue-0082` 升级 `router_node.py`、`query_rewriter.py`、`retrieve_node.py`、`context_window.py`、`generate_node.py` 与 `agent_node.py`，落地症状型纯硬件故障 `chat` 分流（零误检索/零误查库存）、修复与省略借用 `create_ticket` 路由、同域/跨场景漂移检测与假设 framing 历史剪枝、每轮 `context=[]` 重置与 checkpointer 完成态防污染（保留 `override_intent="generate"`）、`format_requester_profile_section()` 登录身份不可变隔离及未调 `query_inventory` `[实时库存状态]` 反幻觉守卫，并新增 `test_topic_drift_regression.py` 覆盖 `Thinking process.txt` 3 轮偏移端到端与 WS 零泄露（`574 passed, 0 failed`，`100/100 APPROVED`）；`Issue-0083` 落地 `ticket_tools.py` 非思考多轮工单草稿提炼器与复合拆单引擎（`adistill_ticket_drafts` + 抗漂移过滤 + `local_fallback`，`slot_extractor.py` 保持 `530` 行 `<= 550`）、独立 `ticket_confirm_node` `interrupt()` HITL 暂停（确认前 0 写入 MySQL，支持 `confirm`/`edit`/`cancel` 且 >5,000 元采购审批零回归）、WS `ticket_draft_confirm` / `ticket_created` / `resume` 协议以及 `POST /api/v1/tickets/confirm`（`400/401/403/404` 校验、`Command(resume=...)`、`ChatMessage` 持久化与非致命 webhook，定向 `136 passed`，全仓 `581 passed, 0 failed`，`100/100 APPROVED`）；`Issue-0084` 从 `@vue-bits` 引入并纯 JS Vue 3.4 适配 `SpotlightCard.vue` 与 `Stepper.vue`，新建 `frontend/src/api/tickets.js` 与 `TicketDraftCard.vue` 并升级 `useChatStream.js`/`chatStore.js`/`MessageItem.vue`/`ChatContainer.vue`，落地单草稿行内/弹窗编辑、多草稿 `Stepper` 逐张核对移除批量提交、`ticket_draft_confirm` 防死锁解锁、`ticket_created` 跨会话隔离幂等去重与只读回执 `/tickets` 跳转（`vite build` `7,931 modules` / `0` errors、`verify_frontend_dejargon.py` `56` files `0` violations、`581 passed, 0 failed`，`100/100 APPROVED`）；`Issue-0085` 在 `departments.py`、`tickets.py` 与 `mock_impl.py` 落地 UTC `Z` SLA 截止时间与阶段契约（零 ORM 变更、无 8h 时区偏移），引入 5 个 `@vue-bits` 纯 JS Vue 3.4 组件（`Counter`、`CometDial` readonly、`BellToggle`、`SwipeToast`、`SwipeRow`），升级 `TicketCenterView.vue` SLA 实时倒计时/只读进度环/流转 `Stepper`/`?ticket_id=` 定位核销，打通 `preferencesStore`、`ticketStore`、`useChatStream`、`Sidebar`/`MobileDrawer` 与 `App.vue` 勿扰角标及公开态通知动效栈（`601 passed, 0 failed`、`vite build` `7,937` modules / `0` errors / `8.38s`、`61` files `0` violations / `0` emojis、`95/100 APPROVED`） | `[DONE] 100% (5/5)` |
| **工单去噪、WebGL 登录注册、转单与 TTFT / ThoughtLine 升级 (Sprint U-03)** | `Issue-0086` `[DONE]` + `Issue-0087` `[DONE]` + `Issue-0088~0090` `[TODO]`：`Issue-0086` 完成工单中心全面去黑话、信息降噪与撤回主体纠偏（`605 passed, 0 failed`、`100/100 APPROVED`）；`Issue-0087` 完成 WebGL 流体登录/注册一体化页面复现与 RBAC 安全注册闭环（引入 `ogl@^1.0.11` 与 `Poppins` 字体，落地纯 JS Vue 3.4 `DarkVeil.vue` 4 层 CPPN GLSL 着色器与 `DecryptedText.vue`、`LoginView.vue` `#06060f` 径向羽化玻璃拟态双栏卡片与 9 账号无密码快捷切换、`authStore.register()` 状态隔离；后端 `auth.py` 新增 `POST /api/v1/auth/register` 严格锁定 `role="employee"` 并零 JWT/密码回传，收紧 `rbac.py`/`switch-role` 仅限 `DEMO_ACCOUNT_ORDER` 9 演示账号；全仓 `608 passed, 0 failed`、`vite build` `8,005 modules` / `0 errors` / `10.17s`、`63 files` `0 violations / 0 emojis`、`95/100 APPROVED`） | `[IN PROGRESS] 40% (2/5)` |
| **Day-2 SRE 运维任务** | `Ops-0001`、`Ops-0002` 已归档；`Ops-0003` ~ `Ops-0005`（指标告警调优、影子流量切流、脱敏红蓝审计）保留待排期 | `[PENDING]` |
| **明确剔除与暂缓搁置范围** | `[EXCLUDED]` 4 级安全密级前端切换与密级权限过滤开发；`[DEFERRED]` `/workflows`（Dify/N8N 编排页）与 `/eval`（DPO 标注导出台），对应后端路由继续保留可用 | `[SCOPE LOCKED]` |

---

## 二、当前实测技术基线与工作区状态 (Verified Baseline)

### 2.1 运行环境与核心验收数据（2026-12-15 实测 · `Issue-0087` 闭环基线 / `Sprint P-01 ~ P-03` + Production Hardening + `Sprint U-01 ~ U-02` 全量闭环 + `Sprint U-03` 2/5 闭环）
- **Python 虚拟环境**：`backend/.venv/Scripts/python.exe`（严禁使用全局 Python）。
- **静态检查与类型**：
  - `backend/.venv/Scripts/python.exe -m ruff check backend/ benchmark/`：`All checks passed!`（`0` 错误）。
  - `mypy`：`Issue-0087` 修改的 3 个 `.py` 文件（`backend/api/v1/auth.py`, `backend/core/rbac.py`, `backend/tests/unit/test_auth_role_isolation.py`）`0` errors；全仓基线维持 `45 errors in 9 files` 既有基线（`0` new errors）。
- **前端生产构建与脱敏扫描**：`npm run build` (`8,005` modules transformed，`0` 错误，`dist/assets/index-ASM0QViM.js 541.14 kB`，`dist/assets/LoginView-4v-bYMGG.js 74.50 kB`，`built in 10.17s`)；`verify_frontend_dejargon.py` 扫描 `63` 个前端源文件 `0` Developer Jargon 违规、`0` Prohibited Emojis；`@vue/compiler-sfc` 编译 `DarkVeil.vue`、`DecryptedText.vue` 与 `LoginView.vue` 全部 `OK`（`0` TS/Vue 3.5/forbidden tokens）；`frontend/vite.config.js` 支持 `VITE_API_PROXY_TARGET` > `BACKEND_PORT` > `http://127.0.0.1:8000` `/api` 代理目标动态对齐，并与 `Issue-0080` 纯 ASCII `.bat` + UTF-8 BOM `.ps1` 启停套件（`chcp 936` / `chcp 65001` 干跑 `6/6 PASS`）完整对齐。
- **自动化测试、并发压测与审查基线**：
  - 定向 `pytest`（`backend/tests/unit/test_auth_role_isolation.py`）：**`11 passed, 0 failed`**（`1 warning in 8.02s`，`EXIT=0`）。
  - 全仓 `backend/.venv/Scripts/python.exe -m pytest backend/tests/ -q --tb=line --no-header`：**`608 passed, 0 failed`**（`25 warnings in 360.15s`，`EXIT=0`，`+3` 新增用例，零回归）。
  - 真实并发压测基准（`Issue-0078` · `benchmark/load_test_report.md` & `benchmark/load_test_results.json`，零 `asyncio.sleep` 假延迟）：Locust 20 VU (`462` reqs, `0%` err, `23.30 RPS`, `P50=210 ms`, WS `TTFT P50=250 ms` / `Complete P50=1,500 ms`)；Locust 50 VU (`890` reqs, `0%` err, `35.84 RPS`, `P50=270 ms`, WS `TTFT P50=1,100 ms` / `Complete P50=6,800 ms`)；`production_load_test.py` (`60/60`, `4.79 QPS`)；`stress_test.py` (`200/200`, `157.16 QPS`)；Auth 登录 MySQL 并发优化 (`17.30 -> 49.49 QPS`, `+186.1%`)。
  - 4 组消融实测基线（`Issue-0071` · `benchmark/test-dataset.json` `v2.0.0` 100 题 × 4 组）：G4 (`full_system`) `Faithfulness=0.9567`、`Recall@5=0.9437`、`MRR@5=0.9437`、`Hits@5=0.9625`、`Answer Relevancy=0.8053`、`Refusal Accuracy=0.9400`、`passed_gate=True`。
  - Wave 4 Reviewer 11 维审查：**`95/100 APPROVED`**（`0 Critical`、`1 Warning`、`3 Info`）；`PROTECTED_COUNT=0`；`TestClient(app)` 3x `GET /api/v1/health` `[200, 200, 200]`。
- **数据库与迁移基线**：
  - MySQL 8.4 (`MySQL84` 本地服务)：`MYSQL_HEALTH=True`、`alembic current = 20261206_0003 (head)`（`Issue-0087` 无需新增迁移，`Alembic Migration = false`）、`11` 张 ORM 表（8 业务表 + 3 Checkpointer 表，`InnoDB / utf8mb4_unicode_ci`）+ `alembic_version`（共 `12` 张物理表），`users` 表预设 `10` 行（`9` 演示账号 + `EMP-1003` 目录专属用户，支持 `POST /api/v1/auth/register` 动态写入普通员工账号）。
- **API 契约与向量库状态**：
  - `docs/generated/openapi-spec.json`：`45` 条路径（含 `POST /api/v1/auth/register`，`IN_SYNC=True`，SHA-256 前缀 `6660e337811cd153`）。
  - Qdrant (`get_qdrant_info()`)：`status="healthy"`（本地存储文件夹存在并发进程锁时探针降级为 `in_memory`），`collection_name="enterprise_knowledge"`，`vector_size=1024`，`embedding_engine="siliconflow:BAAI/bge-m3:1024"`（`Issue-0087` 零 KB/RAG 变更）。
- **RBAC 演示账号（MySQL `users` 表持久化 + `backend/db/seed.py` 幂等种子 + `backend/core/rbac.py`，9 账号六大制度域矩阵）**：
  - 普通员工：`employee` / `emp123`（林小晴 · 人力资源部 `HR`）、`emp_rd` / `emp123`（李娜 · 研发部 `RD`）-> `/`、`/tickets`、`/knowledge`、外观偏好弹窗。
  - 六大制度域部门主管（统一演示口令 `manager123`）：`mgr_it`（张伟 · IT运维部 `IT`）、`mgr_hr`（赵敏 · 行政人事部 `HR`）、`manager`（陈志远 · 采购管理部 `PROCUREMENT`）、`mgr_finance`（陈明 · 财务部 `FINANCE`）、`mgr_security`（陆沉 · 信息安全与合规部 `SECURITY`）、`mgr_cs`（苏晴 · 客户服务部 `CS`）-> 增加 `/tickets` 本部门闭环审批处理与 `/approvals` 审批工作台。
  - 系统管理员：`admin` / `admin123`（周明辉 · IT 系统管理部 `IT`）-> 全部门 `/tickets`、`/approvals` 及 `/admin/settings`、`/admin/tasks`、`/admin/monitoring`。

### 2.2 Git 工作区现状提醒（重要）
当前分支 `feat/frontend-modernization-copilot` 上，**Sprint R-05 后半程（含 `Issue-0058`、`Issue-0059`）的改动与证据包尚处于未提交状态（working tree dirty）**：
- 主要修改：`backend/api/v1/{chat_ws,knowledge,tasks}.py`、`backend/core/{llm_gateway,llm_infra,metrics}.py`、`backend/graph/nodes/generate_node.py`、`backend/main.py`、`backend/rag/loader.py`、`backend/tasks/ingestion_tasks.py`、`backend/tools/registry.py`、`frontend/src/router/index.js`、`frontend/src/components/layout/{Sidebar,MobileDrawer}.vue`、`docs/{API,FRONTEND_PROGRESS,MOCK_INVENTORY,PROJECT_PROGRESS}.md`、`docs/generated/openapi-spec.json`、`docs/plans/sprint-active.md`、`.gitignore`、`benchmark/evaluation_report.md`。
- 主要新增：`backend/api/v1/monitoring.py`、`backend/core/knowledge_ledger.py`、`backend/tests/unit/{test_admin_knowledge_tasks,test_admin_monitoring_api}.py`、`frontend/src/views/{AdminMonitoringView,AdminTasksView}.vue`、`.harness/runs/Issue-0058/`、`.harness/runs/Issue-0059/`，以及未跟踪草稿 `"Thinking process.txt"`。
- **承接建议**：新窗口开始 `Sprint R-06` 编码前，先运行 `git status -s` 确认是否需要先行提交 `Issue-0058~0059` 稳态基线，或清理无关草稿文件，再建立 `.harness/runs/Issue-0060/` 沙盒。

---

## 三、现存痛点代码级诊断：意图识别、Query 改写与槽位提取短板

基于对当前后端状态机与前端对话组件的源码实查，用户体感“意图识别和改写不够完善”的根因集中在以下 4 个层面：

### 3.1 意图路由 (`backend/graph/nodes/router_node.py`)
1. **单轮字面关键词路由，无多轮上下文感知**：`router_node()` 仅读取 `messages[-1]`（L78-L95），完全忽略历史对话 `messages[:-1]`。追问句（如 `"那帮我提交一个吧"`、`"再查一下他的邮箱"`、`"如果超过这个天数呢"`）无法承接上一轮意图。
2. **规则过窄导致高频误路由**：
   - `tool` 分支（L105-L116）查员工强制要求包含字面 `"员工"`/`"employee"`，查库存强制要求包含 `"库存"`，导致 `"张伟的电话是多少"`、`"还有几台 MacBook 可以领"` 误路由至 `retrieve`；自然语言报障/转发请求未命中 `"创建工单"`/`"发邮件"` 时同样误路由。
   - `approval` 分支（L129-L131）仅硬编码匹配 `["6000", "10000", "22999", "大额", "超额"]`，其余任意真实超阈值采购金额（如 `8000` 元、`2 台 3500 元`）均无法触发审批流。
3. **非问答对话被强制拖入 RAG 检索引擎**：L168-L169 对任何长度 `>= 4` 且未精确命中 `GREETING_WORDS`/`ACK_WORDS` 的输入一律兜底路由为 `retrieve`，导致常规交流、文本翻译或总结指令被强行检索制度库并触发低置信拒答。
4. **`@数据源` 与 `/` 快捷指令前后脱节**：`frontend/src/components/ui/PromptBar.vue`（L228-L238）提供的 `@MySQL 业务台账`、`@ERP 采购与供应链`、`/audit`、`/kb`、`/help` 在传给后端后，`router_node.py`（L71-L75）对所有 `data_source` 无差别强制返回 `retrieve`，且 `/audit`、`/help` 无对应路由解析逻辑。
5. **单分支图拓扑限制**：`backend/graph/workflow.py` 当前为 `router -> (retrieve | tool | approval | generate)` 单跳路由，跨“先查制度再创建工单/审批”的复合意图无法协同流转；`backend/graph/subgraphs/` 与 `swarm_router.py` 尚未接入主流程。

### 3.2 Query 改写与检索联动 (`backend/rag/query_rewriter.py`, `retrieve_node.py`, `retriever.py`)
1. **指代消解高度局限**：`QueryRewriter._resolve_coreference()`（L66-L93）仅匹配 10 个固定代词且仅回溯 13 个硬编码名词正则，面对无代词的隐式省略追问（如 `"那产假呢？"`、`"住宿标准是多少？"`、`"超了会怎样？"`）完全无法补全主语与约束条件。
2. **子查询拆解模板化**：`_split_sub_queries()`（L115-L171）仅对 `备用机`、`办公电脑`、`差旅报销`、`年假休假` 4 个实体和 4 个切面做了关键词扩展；其余制度领域（HR 社保/试用期、Procurement 招标/验收、Security 保密/开源协议、CS SLA 以及管理员通过 `/admin/tasks` 新上传文档）仅能退化为标点切句，缺乏同义词归一化与意图扩写。
3. **单域硬锁引发跨领域信息丢失**：`_detect_primary_domain()`（L101-L102）遇到 `"借用"`/`"电脑"` 直接硬锁返回 `"IT"`，配合 `retriever.py`（L304-L311）的 `cat_matched` 过滤，导致跨领域复合问题（如 `"出差借备用机并按一线城市标准报销"`）或采购类电脑询问丢失 `FINANCE`/`PROCUREMENT` 条款。
4. **上传文档持久化盲区与历史 Graph RAG 旁路（历史诊断，均已于后续 Issue 闭环清理）**：早期 `retrieve_node.py:L74` 曾将原始 `query` 而非 `rewritten.standalone_query` 传入 `default_enterprise_kg.query_graph_rag()`（该静态图谱模拟模块已于 `Issue-0076` 物理清理并完成主链路解耦）；`HybridRetriever.__init__` 早期仅加载 `docs/sample_kb`，重启服务后 `backend/data/` 中由管理员上传的新文档虽保留于 Qdrant 向量中，但不会自动重新灌入内存 BM25 索引（已于 `Issue-0061`/`Issue-0070` 解决）。

### 3.3 槽位提取与前端硬编码污染 (`ChatContainer.vue`, `tool_node.py`, `approval_node.py`)
1. **前端业务参数硬编码覆盖用户输入**：`frontend/src/components/ChatContainer.vue:L215-L224` 只要检测到消息包含 `"MacBook"` 或 `"采购"`，便强制注入固定 `purchase_args`（`MacBook Pro 16`、`quantity: 1`、`unit_price: 22999.0`），彻底掩盖用户实际输入的产品名、数量和单价。
2. **后端无语义抽槽与缺参澄清**：`backend/graph/nodes/tool_node.py:L45-L74` 与 `approval_node.py:L21-L29` 在缺失 LLM `tool_calls` 时直接使用写死的默认人名、固定邮箱、固定 `MacBook` 库存查询、固定 `P2` 优先级与 `6000.0` 默认采购价，缺少结构化实体/金额提取与缺失槽位追问能力。

### 3.4 可观测性与热调配缺失 (`runtime_config.py`, `chat_ws.py`)
- `runtime_config.py` 与 `/admin/settings` 尚不支持路由策略 / Query 改写模式及超时配置；`chat_ws.py` 亦未在实时思考步骤或监控看板中暴露路由命中分布与改写前后对照诊断（对普通员工视图仍需严守零技术黑话约束）。

---

## 四、下一阶段推理规划：`Sprint R-06`（认知意图路由、多轮语境改写与语义槽位提取专项升级）

建议下一阶段以 **4 个原子化 Issue (`Issue-0060` ~ `Issue-0063`)** 推进，严格遵守 `P0 -> P3` 依赖顺序：

| 优先级 | Issue 编号 | 任务名称 | 核心落地范围与验收标准 |
| :---: | :--- | :--- | :--- |
| **P0** | **Issue-0060** `[DONE]` | **混合认知意图识别引擎与数据源/指令路由重构** | **[已闭环 · Score: 95/100 APPROVED]** 重构 `router_node.py` 为三层混合认知路由引擎（Tier 1 确定性指令/`@数据源`/寒暄护栏 + Tier 2 轻量非思考 6 轮 LLM 分类器与严格超时/事件隔离 + Tier 3 增强多轮上下文/动态金额/政策与执行消歧兜底）；打通 `workflow.py` 无环复合链路 `retrieve -> tool/approval/generate`；对齐 `PromptBar.vue`/`ChatContainer.vue` 元数据与 `/audit` fail-closed RBAC；新增 `test_cognitive_router.py` (12/12 PASS) 并归档 `.harness/runs/Issue-0060/`。 |
| **P1** | **Issue-0061** `[DONE]` | **多轮指代消解、上下文补全与跨领域 Query 改写引擎升级** | **[已闭环 · Score: 95/100 APPROVED]** 升级 `query_rewriter.py`、`retrieve_node.py`、`retriever.py`、`loader.py`、`chat_ws.py` 与 `knowledge.py`：落地三段式混合改写（规则预处理 + 轻量非思考 LLM `arewrite` 严格超时/流式隔离 + 增强确定性回退），支持显式代词/无代词隐式省略/3 轮链式平行追问、自定义上传文档动态实体承接与全 6 域自适应子查询拆解；取消推断单域硬锁改为跨领域软加权 + 多样性保底；将 `standalone_query` 传入 Graph RAG；启动自动同步 `backend/data/` 上传文档到内存 BM25；新增 `test_contextual_query_rewriter.py` (10/10 PASS) 并归档 `.harness/runs/Issue-0061/`。 |
| **P2** | **Issue-0062** `[DONE]` | **工具/审批语义槽位提取器重构、前端硬编码剥离与全站中性极简界面重塑** | **[已闭环 · Score: 100/100 APPROVED]** 新建 `backend/tools/slot_extractor.py` 双层混合语义槽位提取引擎（共享中文/阿拉伯金额数量解析、策略 5.1A HR 自动反查邮箱、策略 5.2A 采购禁套目录参考价与 LLM 反幻觉护栏、缺参零写库零 `interrupt()` 多轮补槽闭环）；重构 `router_node`/`tool_node`/`approval_node`/`generate_node`/`workflow.py`（无环 `tool -> approval` 升级）与 `chat_ws.py` 流式隔离；彻底剥离 `ChatContainer.vue`/`ApprovalCard.vue` 硬编码并完成全站 36 文件中性单色重塑（引入 `DotGridBackdrop`/`HoldButton` 与 `emil-design-eng` 动效打磨）；新增 `test_slot_extractor.py` (29/29 PASS) 并归档 `.harness/runs/Issue-0062/`。 |
| **P3** | **Issue-0063** `[DONE]` | **意图与改写黄金评测集、对抗回归测试与基线清零** | **[已闭环 · Score: 95/100 APPROVED]** 新建 `test_intent_routing_matrix.py` 并扩充 `test_contextual_query_rewriter.py`、`test_admin_config_rbac.py`、`test_admin_monitoring_api.py`（覆盖多轮指代、关键词碰撞消歧、跨领域改写、5000 元合规门禁、Prompt 注入与 RBAC 拦截）；扩展 `runtime_config.py`/`admin_config.py` 6 项认知策略开关与 `[0.2, 15.0]` 超时校验，落地 `metrics.py`/`monitoring.py` `telemetry.cognitive` 聚合与 `AdminSettingsView.vue`/`AdminMonitoringView.vue` 管理员联动；修复 `test_mock_systems.py`、`test_thought_persistence.py` 与 `test_graph_unittest.py` 遗留隔离与断言问题，达成全仓 `pytest` `389 passed, 0 failed`（100% PASS），Sprint R-06 正式收官并归档 `.harness/runs/Issue-0063/`。 |

---

## 五、新对话窗口一键承接启动提示词

开启新窗口时，可直接发送以下指令使 Agent 立即完成对齐并启动开发：

```markdown
请先行阅读仓库根路径的 `Summary.md`、`AGENTS.md`、`docs/FRONTEND_PROGRESS.md`（第 9 节 Harness 规范与 Onboarding RULES）、`docs/PROJECT_PROGRESS.md` 与 `docs/plans/sprint-active.md`，完成 Repository Onboarding 状态核查（含 `git status -s` 检查）。
确认理解后，请严格遵循 Harness 10 阶段生命周期与 `.harness/runs/Issue-XXXX/` 沙盒证据规范，输出简要诊断结论，并准备接收 Sprint R-06（从 P0 `Issue-0060` 起）的研发指派。
```
