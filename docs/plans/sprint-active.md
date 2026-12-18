# Active Sprint Execution Plan (Pragmatic Realization & Reality Hardening Mode)
> Enterprise AI Digital Assistant - Active Task Checkpoint Board

---

## Active Status: PRAGMATIC REALIZATION & HARDENING MODE (务实真实化重构与交付攻坚模式)

### Mode Objective (模式目标与方向纠偏)
面向个人独立开发者真实可运行、可交付、可 Demo 体验视角，卸除不可及的企业专属假设（飞书/SAP/泛微降级为标准模拟桩），系统性补齐会话持久化、真实向量化 Embedding、端到端 RAG 自校验与流式大模型生成、开源工作流（Dify/N8N）真实打通。

### Active & Upcoming Pragmatic Hardening Sprints (真实化攻坚战役计划):
- [x] **Sprint R-01: 数据库与会话持久化真身落地 (Chat & Session Persistence) - [100% COMPLETED]**
  - [x] Checkpoint 1: 新建 `ChatSession` 与 `ChatMessage` SQLAlchemy ORM 模型（包含 session_id、role、content、sources、时间戳）
  - [x] Checkpoint 2: 编写会话管理 REST API（会话列表、历史记录加载、删除会话、修改标题）
  - [x] Checkpoint 3: 改造 WebSocket 流程，对话提问与回答真实写库
  - [x] Checkpoint 4: 编写全量单元测试与管道测试 `test_chat_persistence.py` (5/5 PASS, 241/241 PASS)

- [x] **Sprint R-02: 真实向量库底座与知识库离线构建全可观测 (Real Vector & Ingestion) - [100% COMPLETED]**
  - [x] Checkpoint 1: 替换伪哈希向量，构建多后端统一嵌入引擎（`FastEmbedEngine`、`OpenAIEmbeddingEngine` 与零依赖 `LocalSemanticEngine`，消灭 sha256 伪向量）
  - [x] Checkpoint 2: 编写一键离线切片入库脚本 `backend/scripts/ingest_knowledge.py`，支持递归扫描解析、切片、Embedding 入库与自检探针
  - [x] Checkpoint 3: 提供 `GET /api/v1/knowledge/status` 与 `POST /api/v1/knowledge/sync` 实时监控探针（返回集合点数、向量维度、入库文档清单）
  - [x] Checkpoint 4: 固化 Qdrant 物理持久化目录与连接自愈重试机制
  - [x] Checkpoint 5: 重构 Reranker 覆盖度打分算法，完成全仓 247 项自动化测试全通 (6/6 PASS, 247/247 PASS)

- [x] **Sprint R-03: 端到端真实 RAG 闭环与大模型流式生成 (Real RAG Pipeline & LLM) - [100% COMPLETED]**
  - [x] Checkpoint 1: 封装通用 OpenAI 兼容大模型客户端（`get_chat_llm`），支持一键配置 DeepSeek、通义千问、OpenAI 或本地 vLLM / Ollama，并配备 `ResilientChatModel` 自动自愈降级
  - [x] Checkpoint 2: 重构 `generate_node.py`，注入 System Prompt、多轮历史对话与结构化 Context，调用真实 ChatModel 生成真实规范回答
  - [x] Checkpoint 3: 打通 WebSocket 真正的逐字 Token 流式推送（`on_chat_model_stream`）与实时打字机动效（实测 99 个 token 逐字捕获）
  - [x] Checkpoint 4: 引入检索相关性阈值过滤与无相关内容时的优雅自校验反思（Self-Correction），附带精确来源溯源
  - [x] Checkpoint 5: 编写完整测试套件 `test_rag_pipeline_and_streaming.py`，全仓 253 项测试 100% 通过 (6/6 PASS, 253/253 PASS)

- [x] **Sprint F-09: ChatGPT / Claude 原生 Web 交互与 Vuebits 旗舰动效组件集成 - [100% COMPLETED]**
  - [x] Checkpoint 1: 依赖装配与注册表固化（`@hugeicons/vue`, `@hugeicons/core-free-icons`, `motion-v`, `lucide-vue-next`）
  - [x] Checkpoint 2: 日间温润白与夜间曜石灰双主题色彩令牌与背景无缝拟合（`src/index.css`, `tailwind.config.js`）
  - [x] Checkpoint 3: Vuebits 12 大旗舰原子组件套件落地（`PromptBar`, `ThoughtLine`, `CallChip`, `VoicePill`, `FolderFloat`, `LineSidebar` 等）
  - [x] Checkpoint 4: 输入交互区升维（`PromptBar` 充能发送、停止方块、`@` 数据源菜单、`/` 指令菜单与语音胶囊）
  - [x] Checkpoint 5: 思维链与工具调用重塑（`ThoughtLine` 呼吸秒表、模糊交叉收拢、`CallChip` 进度擦除与毫秒计时）
  - [x] Checkpoint 6: 侧栏光标邻近微动（`LineSidebar`）、知识库卡片云（`FolderFloat`）与金属流光徽章（`ShinyText`）
  - [x] Checkpoint 7: 全站 100% 消除系统 Emoji 符号，清空所有技术调试注释与占位符
  - [x] Checkpoint 8: 生产构建通过（`npm run build`），WCAG AA/AAA 对比度核验与 8 大证据包落盘 (ReviewScore: 98, APPROVED)

- [ ] **Sprint R-04: 个人可及的开源工作流平台集成与个人运行指南 (Workflows & Runbook)**
  - [ ] Checkpoint 1: 真实对接个人部署的 N8N Webhook（大额审批与工单创建事件真实推送）
  - [ ] Checkpoint 2: 真实对接 Dify Workflow API（支持复杂子任务委托执行）
  - [ ] Checkpoint 3: 固化 HR / ERP / OA 本地开箱即用模拟桩，确保无外部网络与商业账号下系统自闭环运行
  - [ ] Checkpoint 4: 编写个人高保真部署与运行指南 `docs/PERSONAL_RUNBOOK.md`

- [x] **Issue-0041: 前端多会话真实历史拉取、状态解绑与大模型 502 阻断自愈 (Session Persistence & Frontend Hardening) - [100% COMPLETED]**
  - [x] Checkpoint 1: 改造 `chatStore.js` 对接后端 `/api/v1/chat/sessions` 与历史消息拉取 API
  - [x] Checkpoint 2: 修复 `ChatContainer.vue` 会话切换消息丢失问题，实现历史消息真实回显
  - [x] Checkpoint 3: 优化 `useChatStream.js`，动态透传 activeSessionId，并在新建会话与异常时强制复位 `isStreaming` 发送锁
  - [x] Checkpoint 4: 修复 TaskManager 缺失 remove_task 导致的崩溃异常，完善未拉起本地 Ollama 时的交互引导提示

- [x] **Issue-0042: 跨平台 Windows 原生运维启停脚本套件治理、字符集修复与 Docker 守护进程自愈唤醒 (Ops-0003) - [100% COMPLETED]**
  - [x] Checkpoint 1: 将全部 4 个批处理脚本重构转换为 Windows 原生 ANSI/GBK 编码与标准 CRLF (`\r\n`) 换行符
  - [x] Checkpoint 2: 消除 `if-else` 中小括号提前截断语法错误，改用安全标签跳转 (`goto`) 并移除多字节 Emoji 干扰
  - [x] Checkpoint 3: 增加 Docker 守护进程连通性探活 (`docker info`)、Docker Desktop 自动唤醒与 45s 渐进式轮询重试机制
  - [x] Checkpoint 4: 完善安全释放脚本 `stop_app.bat` 与 `stop_ai_service.bat` 的防御性检测与资源清理

- [x] **Issue-0043: 本地大模型代理穿透直连修复与端到端真实推理闭环 (Real Model Connectivity) - [100% COMPLETED]**
  - [x] Checkpoint 1: 在 `backend/core/llm.py` 中禁用本地回环系统代理继承 (`trust_env=False`)，彻底根除 502 错误
  - [x] Checkpoint 2: 规范大模型端点地址，将 `localhost` 自动转为 `127.0.0.1` 规避 Windows IPv6 解析异常
  - [x] Checkpoint 3: 重构 `ResilientChatModel` 底层调用封装，修复 LangChain 私有 `_agenerate` 异常
  - [x] Checkpoint 4: 实测验证本地 Ollama `qwen3.5:2b` 端到端自然推理生成通过

- [x] **Issue-0044: 前端输入框交互净化与无套话纯净流式生成 (UI Cleanup & Clean Streaming) - [100% COMPLETED]**
  - [x] Checkpoint 1: 从 `PromptBar.vue` 彻底移除冗余的 `GlideSelect` 模型选择组件与多余依赖
  - [x] Checkpoint 2: 净化 `LocalEnterpriseChatModel`，彻底消除 `Hello! I have processed your message` 机械套话
  - [x] Checkpoint 3: 在 `StreamingSanitizer` 与 WebSocket `complete` 帧发送层自动过滤 `[Chat Answer]: ` 等技术代号
  - [x] Checkpoint 4: 增强 `generate_node.py` 防御机制，模型生成为空时自动触发高质量领域兜底合成

- [x] **Issue-0045: WebSocket 断开安全防御、会话 404 容错自愈与人设去客服套话 (WebSocket Resilience & Persona) - [100% COMPLETED]**
  - [x] Checkpoint 1: 在 `chat_ws.py` 实现 `safe_send_json` 防御机制，彻底消除 closed socket 后的 ASGI 发送崩溃
  - [x] Checkpoint 2: 前端 `chatStore.js` 增加对旧前端缓存 404 响应的自愈重注册处理，防止页面卡死
  - [x] Checkpoint 3: 重构普通对话分支提示词，消除“每次必须背诵三项业务范围”的机械客服限制，提供灵动自然问候
  - [x] Checkpoint 4: 完善全流程单元测试回归与生产构建验证

- [x] **Issue-0046: Ollama 思考链真实透传、ThoughtLine 动效规范化重塑与发送状态解闭锁 (ThoughtLine & Real CoT) - [100% COMPLETED]**
  - [x] Checkpoint 1: 基于 Vue Bits 官方规范（TypeScript + Tailwind + @hugeicons/core-free-icons）重塑 `<ThoughtLine />` 组件
  - [x] Checkpoint 2: 彻底清除 ThoughtBadge 中 1.8 秒硬编码计时，改为从提问到首字动态打表记录真实思考耗时
  - [x] Checkpoint 3: 彻底清除固定 4 步采购意图、42ms/18ms 假工具卡片与写死采购制度引用，实现 100% 真实数据驱动
  - [x] Checkpoint 4: 修复 useChatStream 中 complete 事件守卫，终态强制复位 isStreaming，彻底解决发送键卡在停止方块
  - [x] Checkpoint 5: 后端 chat_ws.py 支持透传 Ollama reasoning 思考流，ThoughtLine 展开支持查看真实推理过程

- [x] **Issue-0047: WebSocket 心跳提问混淆治理、协程独立任务化隔离与输入防重抖动抑制 (Task Isolation & Anti-Duplicate) - [100% COMPLETED]**
  - [x] Checkpoint 1: 在 `chat_ws.py` 中对心跳 `ping` 消息进行即时 `pong` 分流，拦截空消息幽灵循环提问
  - [x] Checkpoint 2: 将问答生成独立为 `active_stream_task` 协程并绑定 TaskManager，使 `/abort` 精准刹车且 WebSocket 主连接不断线
  - [x] Checkpoint 3: 前端 `useChatStream.js` 实现单例连接守卫与 `isStreaming` 强防重入保护
  - [x] Checkpoint 4: `PromptBar.vue` 增加输入法 `isComposing` 与 350ms 发送锁，彻底消灭单次输入重复多次回复

- [x] **Issue-0048: RAG 意图路由重构（RAG-First 策略与知识源联动）、知识库检索 Tool 工具注册与向量入库幂等性治理 (RAG Intent Routing & Knowledge Tooling) - [100% COMPLETED]**
  - [x] Checkpoint 1: 重构 `router_node.py` 为 RAG-First 意图分类引擎，大幅扩充企业规章实体与诉求词库，并打通前端 `@知识源` 数据源强绑定
  - [x] Checkpoint 2: 在 `backend/tools/impl/knowledge_tools.py` 新增并注册全局 `search_knowledge_base` 工具，向大模型开放标准 Function Calling 知识检索
  - [x] Checkpoint 3: 加固 `backend/rag/vector_store.py` 向量入库，基于文档源路径与切片哈希采用 UUID5 确定性点 ID，杜绝向量重复爆炸
  - [x] Checkpoint 4: 改造 `backend/rag/retriever.py` 为单例池化检索器 (`get_hybrid_retriever`)，避免每轮对话重复全量重读磁盘与重新构建 BM25
  - [x] Checkpoint 5: 全量自动化测试全通 (28/28 PASS)，实测 `我出差需要临时借用备用机，期限是多久` 100% 命中制度并精准回答 14 天门禁

- [x] **Issue-0049: ThoughtLine 结构化全链路推理重塑（意图/检索/Rerank/建议）、TTFT 首字延迟极速穿透与输入栏交互去枷锁 (ThoughtLine Trace & TTFT Acceleration) - [100% COMPLETED]**
  - [x] Checkpoint 1: 移除输入栏强制 `@知识源` 的多余视觉引导，更新占位符为全自动意图识别与规章检索说明
  - [x] Checkpoint 2: 实现 `EnterpriseChatOpenAI` 拦截与提取 Ollama/DeepSeek reasoning 思考流，彻底修复 LangChain 丢弃思考 Token 导致的前端静默假死
  - [x] Checkpoint 3: 优化 WebSocket 流式管道，结构化推送【意图理解】->【制度检索】->【Rerank 语义重排】->【组织建议】四大 ThoughtLine 步骤并展示匹配文件名与置信度
  - [x] Checkpoint 4: 修复 `chat_ws.py` 嵌套模型去重过滤器，杜绝 `EnterpriseChatOpenAI` 引入的 Duplicate Token 重叠现象
  - [x] Checkpoint 5: 后端集成 FastAPI lifespan 预热机制，实测 TTFT 首字流式响应从 20s+ 骤降至 0.5s~3s，且步骤卡片与来源凭证 100% 真实联动

- [x] **Issue-0050: 根除 RAG 思考循环死锁与兜底模型假制度倒流漏洞 (RAG Grounding & Thinking Loop Fix) - [100% COMPLETED]**
  - [x] Checkpoint 1: 修复 `backend/rag/retriever.py` 中 RRF 融合因相对路径与绝对路径差异导致同一切片重复注入的缺陷
  - [x] Checkpoint 2: 在 `backend/graph/nodes/generate_node.py` 增加切片内容指纹去重，并注入对未提及条款（如押金）的明确说明准则，彻底消灭 2B 模型的死循环死锁
  - [x] Checkpoint 3: 彻底清除 `LocalEnterpriseChatModel` 中硬编码假制度文件（`01_FINANCE_TRAVEL_POLICY.md`）的陈旧 Mock 分支，改为动态真切片提炼
  - [x] Checkpoint 4: 将 `LLM_MAX_TOKENS` 扩容至 4096，保证长思考链下正文生成的充足 Token 预算
  - [x] Checkpoint 5: 端到端实测通过，多意图复合提问（借用期限、押金、超期扣款）100% 产出真实准确回复并规范引用实际制度文档

- [x] **Issue-0051: RAG 查询重写 (Query Rewriting)、多意图子查询拆分与 Rerank 强阈值截断 (RAG Precision Hardening) - [100% COMPLETED]**
  - [x] Checkpoint 1: 新建 `backend/rag/query_rewriter.py`，支持多轮对话指代消解、实体提炼与复合问题原子子查询拆分，剔除场景噪声词
  - [x] Checkpoint 2: 改造 `HybridRetriever.retrieve` 支持多查询并行双路混合召回与多候选列表 RRF 融合
  - [x] Checkpoint 3: 重构 `Reranker` 增加绝对底线门限 (`min_score=0.16`)、相对高分截断 (`0.60 * top_score`) 与跨领域排他截断，物理杜绝无关制度（如《04_FINANCE》）误召回
  - [x] Checkpoint 4: 编写 `test_query_rewriter.py` 专项单元测试，验证复合提问下 100% 排除财务文档且高分召回 IT 指南

- [x] **Issue-0052: 对齐 shadcn Vuebits 官方规范重塑 ThoughtLine、消除 Emoji 并统一样式字体 (ThoughtLine Vuebits Spec & UI Polish) - [100% COMPLETED]**
  - [x] Checkpoint 1: 全面排查并彻底清除前后端 ThoughtLine 步骤中的所有 Emoji 符号（💡/🔍/⚖️/✍️/🛠️/📋），改用典雅严谨的工业级文本标签
  - [x] Checkpoint 2: 统一 ThoughtLine 内各步骤、打勾图标与思考预览区的字体族（统一采用 `font-sans`），消除字体参差不齐
  - [x] Checkpoint 3: 严格对齐 `@vue-bits/ThoughtLine` 官方 TSX/Tailwind 排版规范，确保呼吸光标、秒表打表与折叠收拢动效 100% 稳态运行
  - [x] Checkpoint 4: 全量测试回归通过，前端生产构建通过 (7.82s)

- [x] **Issue-0053: 思考延迟根因穿透与 NativeOllama 极速推理模式 (Latency Root Cause & Fast Native Adapter) - [100% COMPLETED]**
  - [x] Checkpoint 1: 定位 26s 耗时 100% 产生于 Ollama 模型内部 1400 Token 英文思考流，实现 `NativeOllamaChatModel` 原生驱动
  - [x] Checkpoint 2: 提供 `LLM_THINKING` 可配置思考开关，极速模式下响应时延降至 2.88s (0.47s TTFT)
  - [x] Checkpoint 3: 消除历史多轮对话中的遗留错误对小模型元推理循环的干扰

- [x] **Issue-0054: 会话切换后深度思考与 ThoughtLine 完整历史持久化 (Thought & CoT Persistence) - [100% COMPLETED]**
  - [x] Checkpoint 1: 升级 `chat_messages` 数据表，新增 `thought`、`duration_seconds` 与 `thought_steps` 字段
  - [x] Checkpoint 2: 改造 WebSocket 完成帧，将思考文本、耗时与步骤列表落库，并通过 REST 消息接口导出
  - [x] Checkpoint 3: 前端 `chatStore` 与 `MessageItem` 历史消息完全恢复 ThoughtLine 状态，切换历史会话不再丢失思考过程
  - [x] Checkpoint 4: 编写 `test_thought_persistence.py` 专项测试并通过验证

- [x] **Issue-0055: 边栏展开收起会话展示不对称与时间分组截断修复 (Sidebar Session Grouping Alignment) - [100% COMPLETED]**
  - [x] Checkpoint 1: 在 `Sidebar.vue` 中补充 `olderSessions`（更早历史）渲染区域，消灭展开时 7 天前记录被丢弃的缺陷
  - [x] Checkpoint 2: 补充全部会话无缝保底渲染列表，确保无论展开还是收起，历史会话条数与展示完全对称一致
  - [x] Checkpoint 3: 将 `chatStore.js` 中的时间基准改造为动态计算，消除静态常驻时间戳造成的日期归类偏移

- [x] **Sprint R-05 / Issue-0056: 用户身份认证、角色上下文切换基座与 RBAC 视图隔离（不含安全密级） - [100% COMPLETED]**
  - [x] Checkpoint 1: 对齐后端 `rbac.py` 与 `auth.py` 身份属性及开发态快捷角色切换接口（不暴露密码）
  - [x] Checkpoint 2: 实现 `chat.py`、`chat_ws.py` 与 `approval.py` 在携带 Token 时的会话归属隔离与审批权限/署名校验（向后兼容无头单测）
  - [x] Checkpoint 3: 构建前端 `authStore.js` 与 `LoginView.vue`，重构 `chatStore.js`、`useChatStream.js`、`approvalStore.js` 消除 `u_vue3_user` 与「张经理」硬编码
  - [x] Checkpoint 4: 改造 `Sidebar.vue`、`Header.vue`、`MobileDrawer.vue` 与 `router/index.js`，实现三角色菜单隔离、全局角色切换器、`/admin/*` 预留插槽及无权限中文提示守卫
  - [x] Checkpoint 5: 编写 `test_auth_role_isolation.py`、登记全仓 Mock 至 `docs/MOCK_INVENTORY.md`，并通过 `ruff`、`pytest`、`vite build` 与 Reviewer 11 维审查归档 `.harness/runs/Issue-0056/`

- [x] **Sprint R-05 / Issue-0057: 管理员专属·大模型参数与 LangGraph 节点配置中心 (`/admin/settings`) - [100% COMPLETED]**
  - [x] Checkpoint 1: 在 `.harness/runs/Issue-0057/` 初始化 `issue.md` 与 `plan.md` 并同步登记至 `docs/plans/sprint-active.md`
  - [x] Checkpoint 2: 新建 `backend/core/runtime_config.py`（安全白名单持久化覆盖与密钥脱敏）并改造 `llm.py`、`retriever.py`、`knowledge_tools.py`、`retrieve_node.py`、`generate_node.py` 实现参数热生效
  - [x] Checkpoint 3: 新建 `backend/api/v1/admin_config.py` 并挂载至 `backend/main.py`（`/api/v1/admin/config`，强制 `RoleEnum.ADMIN` 鉴权 + 探活/重置能力）
  - [x] Checkpoint 4: 新建 `frontend/src/views/AdminSettingsView.vue`、`UserPreferencesModal.vue`、`preferencesStore.js` 并修改 `router/index.js`、`Sidebar.vue`、`MobileDrawer.vue`、`Header.vue`、`App.vue` 盘活分层 `<Settings />` 入口
  - [x] Checkpoint 5: 编写 `test_admin_config_rbac.py` (7/7 PASS)，通过 `ruff` (0 errors)、`mypy` (改动文件 0 errors)、专项 `pytest` (48/48 PASS)、`vite build` (7,916 modules / 7.46s) 与 Reviewer 11 维审查并归档 `.harness/runs/Issue-0057/` 证据包

- [x] **Sprint R-05 / Issue-0058: 管理员专属·知识文档上传与异步解析任务中心 (`/admin/tasks`) - [100% COMPLETED]**
  - [x] Checkpoint 1: 在 `.harness/runs/Issue-0058/` 初始化 `issue.md` 与 `plan.md` 并同步登记至 `docs/plans/sprint-active.md`
  - [x] Checkpoint 2: 新建 `backend/core/knowledge_ledger.py` 并改造 `backend/api/v1/knowledge.py`、`backend/api/v1/tasks.py`、`backend/tasks/ingestion_tasks.py`、`backend/rag/loader.py`（收紧管理员 RBAC、单文件校验、上传历史台账与 Celery 离线异步降级兜底）
  - [x] Checkpoint 3: 新建 `frontend/src/views/AdminTasksView.vue`（向量底座概览与已索引文档清单、多格式拖拽上传与分类/模式切换、StatusMark 5 阶段任务进度轮询追踪、FuseButton 一键同步二次确认保护）
  - [x] Checkpoint 4: 更新 `frontend/src/router/index.js`、挂载 `Sidebar.vue` 与 `MobileDrawer.vue` 管理员「知识库运维与任务中心」入口
  - [x] Checkpoint 5: 编写 `backend/tests/unit/test_admin_knowledge_tasks.py` (6/6 PASS)，同步文档与 OpenAPI Schema，通过 `ruff` (0 errors)、`mypy` (改动文件 0 errors)、`pytest`、`vite build` 与 Reviewer 11 维审查并归档 `.harness/runs/Issue-0058/` 证据包

- [x] **Sprint R-05 / Issue-0059: 管理员专属·系统遥测、工具审计与 SLA 监控看板 (`/admin/monitoring`) - [100% COMPLETED]**
  - [x] Checkpoint 1 (Step 1): 在 `.harness/runs/Issue-0059/` 创建 `issue.md` 与 `plan.md`，同步更新 `docs/plans/sprint-active.md`
  - [x] Checkpoint 2 (Step 2): 完善 `backend/core/metrics.py`（修复 mypy 语法冲突并新增 Tool 审计与统计指标）、打通核心运行链路指标上报、新建 `backend/api/v1/monitoring.py` 并挂载 `/api/v1/admin/monitoring/overview`（严格 `RoleEnum.ADMIN` RBAC）
  - [x] Checkpoint 3 (Step 3): 新建 `frontend/src/views/AdminMonitoringView.vue` 并替换 `/admin/monitoring` 路由占位组件（KPI 卡片、TTFT/Tool 双主题响应式 SVG 图表、P0~P4 SLA 履约表、手动刷新与 15s/30s 静默轮询）
  - [x] Checkpoint 4 (Step 4): 更新 `Sidebar.vue` 与 `MobileDrawer.vue` 管理员「系统监控与 SLA 看板」入口，编写 `test_admin_monitoring_api.py` (4/4 PASS)，执行 `ruff`/`mypy`/`pytest`/`npm run build`，同步文档/Schema 并归档 `.harness/runs/Issue-0059/` 证据包

- [x] **Sprint R-06 / Issue-0060: 多轮上下文感知的混合认知意图识别引擎与数据源/指令路由重构 - [100% COMPLETED]**
  - [x] Checkpoint 1: 在 `.harness/runs/Issue-0060/` 初始化 `issue.md` 与 `plan.md`，同步更新 `docs/plans/sprint-active.md`
  - [x] Checkpoint 2: 升级 `config.py`、`llm.py`、`state.py` 与 `workflow.py`（新增路由轻量非思考模型工厂 `get_router_llm`、无环复合意图边 `retrieve -> tool/approval/generate` 与离线合成兼容）
  - [x] Checkpoint 3: 重构 `router_node.py` 为三层混合认知路由引擎（Tier 1 确定性指令/`@数据源`/寒暄护栏 + Tier 2 轻量 LLM 6 轮上下文分类与严格超时兜底 + Tier 3 增强多轮上下文/动态金额/政策与执行消歧引擎），同步升级 `generate_node.py`（含 `/audit` fail-closed RBAC）、`retrieve_node.py`、`tool_node.py` 与 `chat_ws.py` 事件隔离
  - [x] Checkpoint 4: 对齐 `PromptBar.vue` 与 `ChatContainer.vue` 的 `@数据源` (`kb_all`/`db_mysql`/`erp_sap`) 与 `/` 指令 (`/audit`/`/kb`/`/help`) 元数据透传契约
  - [x] Checkpoint 5: 编写 `test_cognitive_router.py` (12/12 PASS)，通过 `ruff` (0 errors)、10 文件 `mypy` (0 errors)、12 套件联测 (68/68 PASS)、全仓 `pytest` (291 passed, 2 pre-existing failed)、`vite build` (7,920 modules) 与 Reviewer 11 维审查 (Score: 95, `APPROVED`)，更新文档并归档 `.harness/runs/Issue-0060/` 9 份完整证据包

- [x] **Sprint R-06 / Issue-0061: 多轮指代消解、上下文补全与跨领域 Query 改写引擎升级 - [100% COMPLETED]**
  - [x] Checkpoint 1: 在 `.harness/runs/Issue-0061/` 初始化 `issue.md` 与 `plan.md`，同步登记至 `docs/plans/sprint-active.md`
  - [x] Checkpoint 2: 升级 `config.py`、`llm.py` 与 `loader.py`（新增 `QUERY_REWRITER_LLM_*` 配置、共享轻量非思考模型工厂 `get_rewriter_llm` 与 `load_uploaded_data_documents` 顶层容错加载器）
  - [x] Checkpoint 3: 升级 `backend/rag/query_rewriter.py`（规则预处理 + 轻量非思考 LLM 上下文改写 + 增强确定性回退，解决无代词隐式省略补全、3 轮链式平行追问、自定义文档主题承接、多领域权重打分、全 6 域自适应子查询拆解、未消解代词/单轮伪指代护栏）
  - [x] Checkpoint 4: 升级 `retriever.py`、`retrieve_node.py`、`chat_ws.py` 与 `knowledge.py`（取消推断单域硬锁改为跨领域软加权与多样性保底并兼容旧版 `Reranker` 签名、将 `standalone_query` 传入 Graph RAG、启动自动同步 `backend/data/` 上传文档到 BM25 并阻断改写 LLM 流式外泄）
  - [x] Checkpoint 5: 编写 `test_contextual_query_rewriter.py` (10/10 PASS)，通过 `ruff` (0 errors)、9 文件 `mypy` (0 errors)、15 套件核心联测 (87/87 PASS)、全仓 `pytest` (301 passed, 2 pre-existing failed)、Live Ollama 实测 (5/5 PASS)、`vite build` 与 Reviewer 11 维审查 (Score: 95, `APPROVED`)，同步仓库文档并归档 `.harness/runs/Issue-0061/` 9 份只读证据包

- [x] **Sprint R-06 / Issue-0062: 工具与审批语义槽位提取引擎重构、前端硬编码剥离与全站中性极简界面重塑 - [100% COMPLETED]**
  - [x] Checkpoint 1: 在 `.harness/runs/Issue-0062/` 初始化 `issue.md` 与 `plan.md`，完成全站 `design-review` 视觉审查并登记至 `docs/plans/sprint-active.md`
  - [x] Checkpoint 2: 新建 `backend/tools/slot_extractor.py` 并升级 `config.py` 与 `llm.py`（共享中文/阿拉伯金额数量解析、双层混合语义槽位提取、策略 5.1A HR 邮箱反查、策略 5.2A 采购单价显式合规门禁与跨轮缺参历史承接）
  - [x] Checkpoint 3: 升级 `router_node.py`、`tool_node.py`、`approval_node.py`、`generate_node.py`、`workflow.py` 与 `chat_ws.py`（清除全部假默认值、多轮补槽闭环与总额重判、无环 `tool -> approval` 升级、零落库缺参澄清、补全 `interrupt()` 载荷及阻断抽槽流式泄露）
  - [x] Checkpoint 4: 剥离 `ChatContainer.vue` 硬编码并净化 `ApprovalCard.vue`，结合 `awesome-design-md-main`、`shadcn`（`DotGridBackdrop` / `HoldButton`）与 `emil-design-eng` 完成全站 36 文件中性单色重塑、禁用渐变发光、去除感叹号徽章与动效打磨
  - [x] Checkpoint 5: 编写 `test_slot_extractor.py` (29/29 PASS)，通过 `ruff` (0 errors)、10 文件 `mypy` (0 errors)、8 套件核心联测 (73/73 PASS)、全仓 `pytest` (330 passed, 2 pre-existing failed)、Live Ollama 实测 (5/5 PASS)、`vite build` (7923 modules) 与去术语扫描 (0 violations)
  - [x] Checkpoint 6: 同步仓库文档与 OpenAPI Schema (38 paths IN_SYNC)，完成 Reviewer 11 维审查 (Score: 100, `APPROVED`) 并归档 `.harness/runs/Issue-0062/` 9 份只读证据包

- [x] **Sprint R-06 / Issue-0063: 意图与改写黄金评测集、对抗回归测试、路由/改写可观测联动与基线清零 - [100% COMPLETED]**
  - [x] Checkpoint 1 [Track A]: 扩展 `runtime_config.py`、`admin_config.py`、`metrics.py` 与 `monitoring.py`，构建路由/改写/抽槽运行态配置与 `telemetry.cognitive` 聚合基座
  - [x] Checkpoint 2 [Track A]: 在 `router_node.py`、`query_rewriter.py` 与 `slot_extractor.py` 接入非侵入式认知可观测埋点（避免 `arewrite` 双重计数）
  - [x] Checkpoint 3 [Track B]: 改造 `AdminSettingsView.vue` 与 `AdminMonitoringView.vue`，联动认知路由与查询改写配置及诊断看板
  - [x] Checkpoint 4 [Track A]: 新建 `test_intent_routing_matrix.py` 黄金评测与对抗矩阵，并扩充 `test_contextual_query_rewriter.py`、`test_admin_config_rbac.py`、`test_admin_monitoring_api.py`
  - [x] Checkpoint 5 [Track A]: 修复 `test_mock_systems.py`、`test_thought_persistence.py` 与 `test_graph_unittest.py` 历史 2 项遗留失败，实现全仓 `pytest` 100% PASS (389 passed, 0 failed; ruff 0 errors; mypy 14 modified files 0 errors; vite build 7923 modules; ReviewScore: 95/100 `APPROVED`; Sprint R-06 closed)

- [x] **Sprint R-07 / Issue-0064: HyDE 架构设计与工程落地、Markdown 切分结构修复、模糊报障意图路由加固及全知识库自动化回归评估 - [100% COMPLETED]**
  - [x] Checkpoint 1 [Track A]: 编写 `docs/HYDE_DESIGN.md` 架构规范，并在 `config.py`、`runtime_config.py`、`llm.py`、`metrics.py`、`admin_config.py`、`monitoring.py` 落地 `HYDE_ENABLED`、`HYDE_LLM_TIMEOUT`、`get_hyde_llm()` 与 `telemetry.cognitive.hyde` 指标聚合
  - [x] Checkpoint 2 [Track A]: 新建 `backend/rag/hyde.py`（LRU 缓存、非思考 LLM 隔离调用与 6 域离线兜底合成），修复 `splitter.py` Markdown 标题保留与表格面包屑传播及 `query_rewriter.py` IT 配备词库与条件句逗号切分守卫，打通 `vector_store.py` 向量融合、`retriever.py` RRF/Reranker、`retrieve_node.py` 零泄露检索与 `chat_ws.py` `internal_hyde` 流隔离
  - [x] Checkpoint 3 [Track A]: 加固 `router_node.py`、`tool_node.py` 与 `slot_extractor.py`，完善口语化 IT/网络卡顿与「报备」工单识别、非 `query_inventory` 安全默认回退及工单模板词剥离与优先级推断
  - [x] Checkpoint 4 [Track B]: 改造 `AdminSettingsView.vue` 与 `AdminMonitoringView.vue`，接入 `hyde_enabled` / `hyde_llm_timeout` 运行态控制与 `telemetry.cognitive.hyde` 中性单色诊断卡片
  - [x] Checkpoint 5 [Track A]: 新建 `test_hyde_and_policy_coverage.py`（覆盖全 6 域改写与 UX 配机/网络卡顿报备端到端场景）并扩充 `test_intent_routing_matrix.py`、`test_admin_config_rbac.py`、`test_admin_monitoring_api.py` 与 `benchmark/test-dataset.json`，通过 `ruff` (0 errors)、`mypy` (20 modified/new files 0 errors)、定向 `pytest` (183 passed, 0 failed)、全仓 `pytest` (431 passed, 0 failed)、`vite build` (7923 modules, 0 errors)、`verify_frontend_dejargon.py` (0 violations across 50 files)、`eval_ragas.py --strict-gate` (Faithfulness=0.9858, Context Recall=0.9953) 与 Reviewer 11 维审查 (`100/100 APPROVED`)

- [x] **Sprint R-07 / Issue-0065: LLM-First 认知改写、动态知识库目录摘要与融合单次 HyDE 架构升级 - [100% COMPLETED]**
  - [x] Checkpoint 1 [Track A]: 新建 `backend/rag/kb_catalog.py`（线程安全动态目录提取、上传文档优先与 `<= 400` token 预算压缩、懒加载与增量增删改同步），并接入 `HybridRetriever.__init__`（`sync_catalog=True`）、`execute_document_ingestion` 与 `_execute_full_sync`
  - [x] Checkpoint 2 [Track A]: 实现 `query_rewriter.py` + `hyde.py` 融合单次认知通道（`_UNIFIED_REWRITER_HYDE_SYSTEM_PROMPT`、`arewrite(..., include_hyde=...)`、`adopt_unified_result`、`generate_fallback`）、LLM-First `_should_use_llm()`、动态目录摘要注入与 `retrieve_node.py` / `router_node.py` 零泄露及 Tier 2 放行联动
  - [x] Checkpoint 3 [Track A]: 升级 `config.py`、`runtime_config.py`、`admin_config.py` 默认认知超时为 `5.0s` 并新增 `unified_cognitive_pass_enabled` 开关，扩展 `metrics.py` 与 `monitoring.py` 遥测快照（`unified_pass_count`/`unified_pass_rate_percent`、`llm_hit_rate_percent`/`fallback_rate_percent` 与 `catalog` 状态）
  - [x] Checkpoint 4 [Track B]: 改造 `frontend/src/views/AdminSettingsView.vue`（5.0s 默认基准与 `[2.5, 4.0, 5.0, 6.0]` 预设、`unified_cognitive_pass_enabled` 开关）与 `frontend/src/views/AdminMonitoringView.vue`（Section 3.5 展示融合命中率、LLM 命中/回退率及知识库目录状态卡片）
  - [x] Checkpoint 5 [Track A]: 更新 `test_admin_config_rbac.py`（5.0s 默认值与融合开关校验）及受影响历史断言，新建 `backend/tests/unit/test_llm_first_cognitive_rag.py` 验证动态目录泛化召回、单次融合 HyDE 零泄露及遥测闭环；通过 `ruff` (0 errors)、`mypy` (15 modified/new `.py` files 0 errors)、定向 `pytest` (`138 passed, 0 failed`)、全仓 `pytest` (`437 passed, 0 failed`)、`vite build` (`7,923` modules, 0 errors)、`verify_frontend_dejargon.py` (`0` violations across 50 files)、OpenAPI 38 paths (`86,286` bytes, `IN_SYNC=True`)、Qdrant (`points_count=7452`) 与 Reviewer 11 维审查 (`100/100 APPROVED`)

- [x] **Sprint R-07 / Issue-0066: 员工对话界面导航精简通栏重构与模糊口语跨词检索误召回根治 (`--eval`) - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Track A]: 移除 `Header.vue` 助手模式切换按钮及关联状态，并在 `chatStore.js` 保持 `selectedMode='general'` 干净默认值（忽略旧 `localStorage` 非 `'general'` 残留），保留会话 CRUD 与 WebSocket 通信
  - [x] CP-2 [Track A]: 重构 `ChatContainer.vue` 与 `ChatInput.vue`（及 `ChatView.vue` `min-h-0`）为无边框通栏一体化 `--bg-main` 画布，保留 `max-w-4xl` 消息列、居中空态与 `DotGridBackdrop` 铺底、底部悬浮 `ChatInput`、双主题 WCAG 对比度与 `visualViewport` 移动端适配
  - [x] CP-3 [Track B]: 升级 `kb_catalog.py`（`#{1,3}` H1-H3 标题提取、统一 `max_len=36` 消除 H1 重复占坑与英文括号预算压缩至 `<= 380` tokens）与 `query_rewriter.py`（扩展 `FILLER_PREFIX_RE`、泛化 `_split_clauses()` 前提+诉求单意图守卫、目录章节动态对齐 `_score_domains()` 与 Prompt 核心诉求优先级强化）
  - [x] CP-4 [Track B]: 强化 `router_node.py` 政策问句识别与 Tier 2 安全护栏、`retriever.py`（保留 `tokenize_text()` 兼容，增加 `_tokenize_for_matching()` 停用词过滤/CJK 二元组及 `_doc_indexable_text()` 章节标题元数据匹配）与 `hyde.py` 通用 IT 入职设备配置语义
  - [x] CP-5 [Track B]: 新增 `backend/tests/unit/test_colloquial_retrieval_recall.py`（`QdrantClient(":memory:")` + `tmp_path`），完成定向 `pytest` (`144 passed, 0 failed`)、全仓 `pytest` (`447 passed, 0 failed`)、`ruff` (0 errors)、6 文件 `mypy` (0 errors)、`vite build` (`7923` modules, 0 errors)、`verify_frontend_dejargon.py` (`50` files, 0 violations, 0 emojis) 与 Reviewer 11 维审查 (`APPROVED 100/100`)

- [x] **Sprint R-07 / Issue-0067: 多部门演示账号矩阵（9 身份）与六大制度域工单全闭环工作流 (`--eval`) - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Track A]: 新建 `backend/core/departments.py`（6 大规范部门与 8 类工单注册表），升级 `rbac.py` / `auth.py` 至 9 账号并透传 `department_code`，扩展 `Ticket`/`Approval` ORM 并通过 `session.py` `ensure_schema_columns()` 幂等升级 `enterprise_ai_demo.db` 及对齐 `seed.py`
  - [x] CP-2 [Track A]: 新建 `backend/api/v1/tickets.py` 并挂载至 `main.py`（全闭环状态机、部门+发起人严格 RBAC、`workflow_logs` 审计线及无头兼容），升级 `approval.py`（新增 `GET /api/v1/approval/mine`）与 `approval_node.py` 署名落库，更新 `monitoring.py` `CLOSED_TICKET_STATUSES` 与台账字段
  - [x] CP-3 [Track A]: 升级 `adapters/base.py`、`mock_impl.py`、`production_impl.py`、`oa_mock.py`、`ticket_tools.py`、`slot_extractor.py`、`tool_node.py` 与 `router_node.py`，实现六大部门及设备租借/报修智能识别、工单类型/审批标记自动推断及 `not _is_policy_inquiry` 防误触护栏
  - [x] CP-4 [Track B]: 升级 `authStore.js`、`LoginView.vue`、`RoleSwitcherPopover.vue`、`Sidebar.vue`、`MobileDrawer.vue`、`useChatStream.js`、`router/index.js`、`App.vue`，新建 `ticketStore.js` 与 `TicketCenterView.vue`（`/tickets` 多角色工单协同中心与我的采购审批追踪）
  - [x] CP-5 [Track A]: 更新 `test_auth_role_isolation.py`（9 身份与 `/approval/mine`），新建 `test_ticket_closed_loop.py` 验证幂等表升级、全闭环流转、跨部门 `403` 隔离、六部门路由抽槽及对话建单持久化一致性；通过 `ruff` (0 errors)、22 文件 `mypy` (`--follow-imports=skip` 0 errors, 全仓 0 新增错误)、定向 `pytest` (`188 passed, 0 failed`)、全仓 `pytest` (`466 passed, 0 failed`)、`vite build` (`7,925` modules, 0 errors)、`verify_frontend_dejargon.py` (`52` files, 0 violations, 0 emojis)、OpenAPI `43` paths (`103,450` bytes, `IN_SYNC=True`)、Qdrant (`7,452` points) 与 Reviewer 11 维审查 (`APPROVED 100/100`)

- [x] **Sprint P-01 / Issue-0068: 本机 MySQL 8.4 正式迁库与 Alembic 标准迁移基座 - [100% COMPLETED · APPROVED (95/100)]**
  - [x] CP-1 [Track A]: 升级 `backend/core/config.py`、`backend/db/session.py`、`backend/db/seed.py` 与 `backend/pyproject.toml`（取消静默回退 `enterprise_ai_demo.db`、移除 `ensure_schema_columns()`、新增显式测试隔离 `backend/tests/conftest.py` 并声明 `pymysql`/`cryptography`），收敛移除 `backend/core/database.py`
  - [x] CP-2 [Track A]: 完善 `backend/models/{user,inventory,purchase,ticket,approval,chat,feedback}.py` 外键约束（全部兼容现有调用与测试空值场景）及高频复合索引（适配 MySQL 8.4 `InnoDB` / `utf8mb4`）
  - [x] CP-3 [Track A]: 新建 `alembic.ini`、`backend/migrations/`（`env.py`、`script.py.mako`、初始基线迁移 `20261203_0001` 含安全逆序 `downgrade()`）与幂等建库迁移种子脚本 `backend/scripts/init_db.py`
  - [x] CP-4 [Track A]: 重构 `backend/tests/unit/test_db_routing.py` 与 `backend/tests/unit/test_ticket_closed_loop.py`，新建 `backend/tests/unit/test_mysql_schema_and_fk.py` 验证 Alembic 升降级幂等、外键/索引完整性及无静默回退隔离语义
  - [x] CP-5 [Track A]: 装配 `cryptography` 依赖并在本机 `MySQL84`（`enterprise_ai` `utf8mb4`）实测 `init_db.py --verify`、Alembic `downgrade`/`upgrade`/`check`（`20261203_0001 (head)`）、全 8 表读写校验及全量门禁（`ruff` 0 errors、`mypy` 17 修改/新增文件 0 errors、定向 `29 passed`、全仓 `471 passed, 0 failed`、`vite build` 0 errors、`APPROVED 95/100`）

- [x] **Sprint P-01 / Issue-0069: 真 Embedding、双模 `bge-reranker-v2-m3`、硬拒答与真引用修复 - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Track A]: 升级 `backend/pyproject.toml`、`backend/core/config.py`、`backend/core/runtime_config.py` 与 `backend/api/v1/admin_config.py`，新增并白名单化 `RERANK_*` 与 `EMBEDDING_*` 配置，严守密钥掩码 (`rerank_api_key_masked` / `embedding_api_key_masked`) 与零明文回传
  - [x] CP-2 [Track A]: 重构 `backend/rag/embeddings.py`、`backend/rag/vector_store.py` 与 `backend/scripts/ingest_knowledge.py`，落地真实 `fastembed` (`BAAI/bge-small-zh-v1.5`, 512-d ONNX) / OpenAI 兼容 Embedding（消除非测试态静默 SHA-256 兜底与维度伪填充）及 `ensure_collection_aligned()` + `_close_and_delete_collection()` Qdrant 集合维度/引擎指纹动态对齐与自动重建
  - [x] CP-3 [Track A]: 升级 `backend/rag/retriever.py` 实现双模 `BAAI/bge-reranker-v2-m3`（SiliconFlow `POST /v1/rerank` 协议及 `meta.tokens` 观测、本地 CUDA FP16/ONNX 显存共存加载、`auto` 互备与 `lexical_fallback` 显式标注）及 `min_score` 顶层截断与自动重建索引；扩展 `test_retrieval.py`、`test_vector_store.py` 与 `test_knowledge_ingestion.py`
  - [x] CP-4 [Track B]: 修复 `backend/graph/nodes/generate_node.py` `len > 20` 与低分绕过漏洞，落实工程层重排分阈值硬拒答（不调用外部 LLM 自由发挥且零内部调试泄露）；重构 `backend/api/v1/chat_ws.py` 引用构建为真实 `{source_file}::{section_path}::{chunk_id}` 并与低置信拒答门禁联动
  - [x] CP-5 [Track B]: 新建 `backend/tests/unit/test_hard_refusal_and_citations.py` 验证低置信度硬拒答、图谱拓扑兼容、真实可追溯引用及 WS 来源门禁隔离；通过 `ruff` (0 errors)、13 文件 `mypy` (0 errors, 全仓 0 新增错误)、定向 `pytest` (`120 passed, 0 failed`)、全仓 `pytest` (`486 passed, 0 failed`)、`vite build` (`7,925` modules, 0 errors, `7.93s`)、`verify_frontend_dejargon.py` (`52` files, `0` violations)、OpenAPI `43` paths (`107,479` bytes, `IN_SYNC=True`)、Qdrant (`61` points, `512`-d `fastembed:BAAI/bge-small-zh-v1.5:512`) 与 Reviewer 11 维审查 (`APPROVED 100/100`)

- [x] **Sprint P-01 / Issue-0070: 真实企业文档解析（PDF 表格/DOCX）与 Parent-Child 分层切片 - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Track A]: 在 `backend/pyproject.toml` 与 `backend/.venv` 引入 `pdfplumber`、`pymupdf` (`fitz`)、`python-docx`、`tiktoken`，重构 `backend/core/multimodal_parser.py`（PDF 真实表格/多栏块重排/跨页合并与 DOCX 段落/标题/合并表格解析）与 `backend/rag/loader.py`（新增 `.docx` 支持并接入统一解析器）
  - [x] CP-2 [Track A]: 升级 `backend/rag/splitter.py`（`CHUNKING_VERSION="parent_child_v1"`、1024-token Parent / 256-token Child 分层切片与 Markdown/HTML 超大表格断行保留表头切分，兼容既有显式 `chunk_size` 调用）
  - [x] CP-3 [Track A]: 升级 `backend/rag/vector_store.py`（`expected_chunking_version` 感知重建、按文件名删旧点及启动点集对齐）与 `backend/rag/retriever.py`（Child 向量与 BM25 索引、跨进程上传同步、Child 重排 + `coalesce_parent_chunks` 同 Parent 去重与 `parent_content` 回填），联动验证 `generate_node.py` 硬拒答与更新 `chat_ws.py` 引用摘要
  - [x] CP-4 [Track A]: 打通 `backend/core/knowledge_ledger.py`、`backend/tasks/ingestion_tasks.py`、`backend/scripts/ingest_knowledge.py`、`backend/api/v1/knowledge.py` 与 `frontend/src/views/AdminTasksView.vue` 的 `.docx` 校验过滤及统一 Parent-Child 入库同步
  - [x] CP-5 [Track A]: 扩充 `test_multimodal_parser.py` 与 `test_knowledge_ingestion.py` 并新建 `test_parent_child_retrieval.py`（真实 `reportlab` PDF / `python-docx` DOCX 生成、256/1024 分层切片、超大表格表头保留、Child 重排与 Parent 回填、版本对齐与 BM25/Qdrant 同步、硬拒答与 `{source_file}::{section_path}::{chunk_id}` 引用），完成 `ruff` (0 errors)、10 文件 `mypy` (0 errors, 全仓 0 新增错误)、定向 `pytest` (`121 passed, 0 failed`)、全仓 `pytest` (`495 passed, 0 failed`)、`vite build` (`7,925` modules, 0 errors, `7.77s`)、`verify_frontend_dejargon.py` (`52` files, `0` violations)、OpenAPI `43` paths (`107,479` bytes, `IN_SYNC=True`)、Qdrant (`80` 内置 / `82` 实测点位, `512`-d `parent_child_v1`) 与 Reviewer 11 维审查 (`APPROVED 100/100`)

- [x] **Sprint P-01 / Issue-0071: 端到端真实 RAG 评测流水线与 4 组消融实验基准 (`--eval`) - [100% COMPLETED · APPROVED (95/100)]**
  - [x] CP-1 [Track A]: 改造 `backend/rag/retriever.py` `HybridRetriever.retrieve()`（新增 keyword-only、默认全 `True` 保兼容消融开关 `use_bm25`/`use_rerank`/`use_parent_coalesce`/`use_hyde`）并在 `backend/core/llm.py` 新增非思考评测裁判工厂 `get_eval_judge_llm()`
  - [x] CP-2 [Track A]: 重写 `benchmark/eval_ragas.py`（彻底移除静态 JSON 自测、`+0.66/+0.65/+0.5` 保底常数、硬编码 `"bad_cases": []` 与 Emoji；打通真实检索 + `generate_node` 硬拒答生成链路；实现 `Recall@5`/`MRR@5`/`Hits@5`、0/1 原子声明 Rubric `Faithfulness`/`Answer Relevancy`（非思考 LLM 裁判 + 显式标注 `lexical_entailment_fallback`）、`Refusal Accuracy`、G1-G4 消融调度与 Qdrant 单进程锁/重排降级显式标注）
  - [x] CP-3 [Track B]: 扩充 `benchmark/test-dataset.json` 至 100 条真实业务题（`v2.0.0`，基于 `docs/sample_kb/` 6 域 `.md` 及 `excel/`、`pdf/` 落地 `id`/`category`/`question`/`history`/`ground_truth`/`expected_sources`/`answerable`/`tags`，覆盖 21 条口语化表达、16 条多轮指代、49 条表格数值及 20% 拒答题，剔除全部 Harness 规则题）
  - [x] CP-4 [Track A]: 重写 `backend/tests/unit/test_eval_pipeline.py`（8 项零网络确定性单测）并迁移 `backend/tests/unit/test_eval_gate.py` 至 `v2.0.0` Schema 与零网络 64-d stub（覆盖数据集校验、指标数学、0/1 Rubric 聚合与零保底验证、`bad_cases` 真实填充、消融开关与默认行为一致回归、Qdrant 锁冲突与严苛门禁拦截）
  - [x] CP-5 [Consolidation]: 基于最终 `benchmark/test-dataset.json` 与本地 Qdrant 索引（`82` pts, `1024`-d `BAAI/bge-m3`, `parent_child_v1`）实测运行 G1-G4 4 组消融并产出 `benchmark/evaluation_report.md` 与 `benchmark/ablation_results.json`（G4 `Faithfulness=0.9567`, `Recall@5=0.9437`, `RefusalAcc=0.9400`, `MRR@5=0.9437`, `Hits@5=0.9625`），完成 `ruff` (0 errors)、5 文件 `mypy` (0 errors)、定向 `pytest` (`33 passed`)、全仓 `pytest` (`499 passed, 0 failed`)、`vite build` (`7,925` modules, 0 errors)、`verify_frontend_dejargon.py` (`52` files, 0 violations) 与 Reviewer 11 维审查 (`APPROVED 95/100`)

- [x] **Sprint P-02 / Issue-0072: LangGraph 环状 ReAct 工具引擎、校验自愈与限次重检 - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Single-Track]: 在 `backend/pyproject.toml` 新增 `json-repair` 依赖（`0.64.10`），在 `backend/core/config.py` 新增 `AGENT_MAX_STEPS=6`、`AGENT_MAX_TOKEN_BUDGET=12000`、`AGENT_LLM_TIMEOUT=15.0`、`TOOL_MAX_RETRIES=2`、`RETRIEVAL_MAX_RETRIES=1` 配置，升级 `backend/core/llm.py`（`LocalEnterpriseChatModel`、`NativeOllamaChatModel`、`ResilientChatModel` 原生支持 `bind_tools()` 与 `ToolMessage`/`tool_calls` 转换及非思考 `get_agent_llm()`），并在 `backend/tools/registry.py` 落地 6 工具 Pydantic v2 `args_schema`、`json-repair` 解析与 `ToolArgumentError` 校验自愈基座
  - [x] CP-2 [Single-Track]: 精简重构 `backend/tools/slot_extractor.py`（从 `2,097` 行瘦身至 `512` 行，缩减 `-75.58%`），收敛重复数字解析与冗余正则，依托 `backend/core/departments.py` 及 `User`/`Inventory` DB 实体校验（兼顾空库离线降级），100% 保留既有公共 API、策略 5.1A/5.2A、5,000 元审批门槛及测试 Mock 钩子
  - [x] CP-3 [Single-Track]: 扩展 `backend/graph/state.py`，新建 `backend/graph/nodes/agent_node.py`（`callbacks=[]`、`tags=["internal_agent"]`、`MAX_STEPS`/`MAX_TOKEN_BUDGET` 硬上限）并在 `__init__.py` 导出，升级 `tool_node.py`（`asyncio.gather` 并发多工具、`invalid_tool_calls` + Exception Grounding 最多 2 次自愈、规范化 `(tool_name, args)` MD5 重复调用死循环熔断、强绑定登录态 `state_uid`、保留快速槽位与 >5,000 元审批升级）、`retrieve_node.py`（低分最多 1 次改写重检环，保底 `Issue-0069` 硬拒答与零 HyDE 泄露）、`router_node.py`（多工具复合任务路由 `agent` 并保留高频简单意图快速通道及每轮状态清零）、`generate_node.py` 与 `workflow.py`（打通 `agent <-> tool` 与 `retrieve -> retrieve` 环状边）
  - [x] CP-4 [Single-Track]: 升级 `backend/api/v1/chat_ws.py`，在 `step_mapping` 补充 `agent` 阶段展示，并在 `on_chat_model_stream` 阻断 `langgraph_node == "agent"` 与 `"internal_agent"` 规划/JSON 外泄（严格保留 `("router", "retrieve", "tool", "approval")` 原语断言契约）
  - [x] CP-5 [Single-Track]: 扩充 `backend/tests/unit/test_graph_topology.py`、`backend/tests/unit/test_tools.py` 与 `backend/tests/unit/test_slot_extractor.py`（新增 14 项测试覆盖 `bind_tools`、`asyncio.gather`、`json-repair` + Pydantic 自愈与超限终止、MD5 熔断、`MAX_STEPS`/`MAX_TOKEN_BUDGET`、限次重检转硬拒答及瘦身确定性校验），完成 `ruff` (`0` errors)、`mypy` (13 文件及全仓增量 `0` new errors)、全仓 `pytest` (`513 passed, 0 failed`)、`verify_frontend_dejargon.py` (`0` violations)、`3x /api/v1/health` (`[200, 200, 200]`)、OpenAPI `43` paths (`IN_SYNC=True`)、Qdrant (`82` pts, `1024`-d `parent_child_v1`) 与 Reviewer 11 维审查 (`100/100 APPROVED`)

- [x] **Sprint P-02 / Issue-0073: 持久化 Checkpointer、全链路异步化与并发限流退避 - [100% COMPLETED · APPROVED (95/100)]**
  - [x] CP-1 [Single-Track]: 新建 `backend/core/http_pool.py`（按 `WeakKeyDictionary[AbstractEventLoop, ...]` 隔离 `httpx.AsyncClient` 连接池、`trust_env=False`、`WeakSet` 追踪及 `close_if_not_pooled()` 兼顾 `_FakeAsyncClient` 闭环测试与无循环同步构造降级）与 `backend/core/resilience.py`（Loop 级 `asyncio.Semaphore` 注册表、带抖动指数退避与 `Retry-After` 遵循），扩展 `backend/core/config.py`，改造 `backend/core/llm.py`（`NativeOllamaChatModel`、`ResilientChatModel` 等异步路径、非思考 `thinking=False`、`callbacks=[]` 与多提供商 Failover/`local_fallback`）、`query_rewriter.py`、`hyde.py`、`slot_extractor.py`、`router_node.py`、`agent_node.py` 及 `backend/main.py` FastAPI `lifespan` 优雅停机释放资源
  - [x] CP-2 [Single-Track]: 新建 `backend/models/checkpoint.py`（`lg_checkpoints`、`lg_checkpoint_blobs`、`lg_checkpoint_writes` 三张 MySQL ORM 表，`LargeBinary().with_variant(LONGBLOB(), "mysql")` 与满足 3072 字节组合索引上限的 `String(128)`/`String(64)` 主键索引）并在 `models/__init__.py` 导出，生成 Alembic 迁移 `20261206_0002_add_langgraph_checkpointer_tables.py`（`down_revision="20261203_0001"`），实现 `backend/graph/checkpointer.py`（`SQLAlchemyCheckpointSaver` 动态解析 `db_session.SessionLocal()` 以隔离 `TESTING=1` 内存库，集成可选 Redis L1 热缓存、异步 `asyncio.to_thread` 与 `WRITES_IDX_MAP` 语义），更新 `workflow.py`（`build_graph()` 接入持久化 Checkpointer 并保留模块级 `graph`）、`approval.py`、`chat_ws.py`、`chat.py`、`approval_node.py`、`generate_node.py` 确保跨进程/重建后 `thread_id` 状态与审批恢复
  - [x] CP-3 [Single-Track]: 升级 `backend/rag/vector_store.py`（`get_async_qdrant_client()` 与 sync `get_qdrant_client()` 互斥锁协调 `local_storage` 单进程 `.lock`、自动 handoff 与 `aclose_qdrant_client()`/`reset_qdrant_client()`、Monkeypatch 感知测试兼容、异步检索与健康探针），升级 `backend/rag/embeddings.py`（`aembed_batch`/`aembed_query` 连接池+限流退避并保留同步 Mock 钩子）与 `backend/rag/retriever.py`（`Reranker.arerank`、`HybridRetriever.aretrieve()` 经 `asyncio.gather` 并行召回 `Dense || BM25 || HyDE` 并保留同步 `retrieve()`），优化 `query_rewriter.py` 与 `retrieve_node.py`（高置信单轮清晰短查询旁路、保留多轮指代消解与 `Issue-0071` 消融开关、防阻塞 `asyncio.to_thread(_attach_graph_rag_context)`）及 `health.py`/`knowledge.py`/`monitoring.py` 异步接口
  - [x] CP-4 [Single-Track]: 升级 `backend/adapters/base.py`、`backend/adapters/mock_impl.py` 与 `backend/adapters/production_impl.py`（基于连接池、`ADAPTER_MAX_CONCURRENCY` 限流与抖动指数退避的全异步 HTTP 请求及 `ping()`，移除异步路径中的阻塞 `time.sleep` 并保留同步调用与测试 Mock 契约），升级 `backend/tools/registry.py` 及 `backend/tools/impl/{employee,inventory,ticket,purchase,email,knowledge}_tools.py`（支持原生 `async_func` 优先执行或 `asyncio.to_thread` 卸载同步 DB/外部调用，保障 `tool_node.py` `asyncio.gather` 不阻塞事件循环）
  - [x] CP-5 [Single-Track]: 更新 `backend/tests/unit/test_db_routing.py`（ORM 表数量断言由 `8` 更新为 `11`）并校验 `test_mysql_schema_and_fk.py` 索引字节宽限，新建 `test_checkpoint_persistence.py`（5 tests）与 `test_async_resilience_and_rag.py`（7 tests）；完成 `ruff` (`0` errors)、`mypy` (`42` modified/created `.py` files `0` errors)、定向 `pytest` (`19 passed, 0 failed`)、全仓 `pytest` (`526 passed, 0 failed`)、`vite build` (`7,925` modules, `0` errors)、`verify_frontend_dejargon.py` (`52` files, `0` violations)、Alembic `20261206_0002 (head)` / `init_db.py --verify` (`11` ORM 表 / `12` MySQL 表)、OpenAPI `43` paths (`IN_SYNC=True`)、Qdrant (`82` pts, `1024`-d `siliconflow:BAAI/bge-m3:1024`, `parent_child_v1`) 与 Reviewer 11 维审查 (`95/100 APPROVED`)

- [x] **Sprint P-02 / Issue-0074: Context Engineering：Prefix Cache、原子窗口与语义缓存 - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Single-Track]: 扩展 `backend/core/config.py`（`CONTEXT_*` 窗口预算与 `LLM_CACHE_*` 语义缓存配置）、升级 `backend/core/metrics.py`（新增 `llm_cached_tokens_total{model}` 与 `record_llm_cached_tokens()` 并保留既有 Prometheus 契约）及 `backend/api/v1/monitoring.py`（暴露 `cached_tokens` 与 `prefix_cache_hit_rate_percent` 观测字段）
  - [x] CP-2 [Single-Track]: 新建 `backend/core/context_window.py`（`tiktoken` `cl100k_base` 计数、`AtomicTurnFrame` 原子帧分组与整帧淘汰、JSON/文本结构化工具裁剪、非阻塞异步历史摘要 `thinking=False`/`streaming=False`/`callbacks=[]`/超时/`local_fallback` 及 Prefix Cache 静态前缀/动态上下文构造器），升级 `backend/tools/registry.py`（Tool Schemas 按名称确定性排序）与 `backend/graph/state.py`（新增可选 `conversation_summary` 字段）
  - [x] CP-3 [Single-Track]: 升级 `backend/core/llm.py`（`_normalize_openai_tools` 确定性排序、兼容 OpenAI/LangChain/DeepSeek/Ollama 的 `extract_token_usage()` 与流式 `cached_tokens` 透传、`LocalEnterpriseChatModel` 动态上下文兼容、`get_summarizer_llm()`、并入 `SemanticPromptCache` 联动 `backend/core/redis.py` 与 `record_cache_hit()`/`record_cache_miss()`），新增 `backend/core/redis.py` `aclose_redis_pool()`，移除冗余 `backend/core/llm_infra.py` 与 `backend/core/llm_gateway.py`
  - [x] CP-4 [Single-Track]: 重构 `backend/graph/nodes/generate_node.py` 与 `backend/graph/nodes/agent_node.py` 接入 `context_window.py` 与 `cached_tokens` 指标上报（保留 `Issue-0069` 硬拒答与 `Issue-0072` ReAct 上限），升级 `router_node.py` 保留跨轮 `conversation_summary`、`chat_ws.py` 隔离 `internal_summarizer` 流事件及 `backend/main.py` `lifespan` 优雅停机清理
  - [x] CP-5 [Single-Track]: 移除过时 `backend/tests/unit/test_ab_testing.py`，重写 `backend/tests/unit/test_llm_infra.py`（覆盖 `SemanticPromptCache` 与 `ResilientChatModel`），新建 `backend/tests/unit/test_context_window.py` 并更新 `test_admin_monitoring_api.py`、`test_metrics.py` 与 `test_hard_refusal_and_citations.py`；通过 `ruff` (`0` errors)、`mypy` (18 修改/新增 `.py` 文件 `0` errors + 核心文件 `--follow-imports=silent` `0` errors)、定向 `pytest` (12 套件 `100 passed`)、全仓 `pytest` (`529 passed, 0 failed`)、`vite build` (`7,925` modules, `0` errors)、`verify_frontend_dejargon.py` (`52` files, `0` violations)、OpenAPI `43` paths (`IN_SYNC=True`)、Qdrant (`82` pts, `1024`-d `siliconflow:BAAI/bge-m3:1024`, `parent_child_v1`) 与 Reviewer 11 维审查 (`100/100 APPROVED`)

- [x] **Sprint P-03 / Issue-0075: 工单闭环孤儿去 Mock 与 MySQL 8.4 真实事务联动 - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Track A]: 扩展 `users` 认证列 + Alembic `20261206_0003` + 幂等 `seed_demo_users`（10 用户：9 auth + `EMP-1003`），`rbac.py`/`auth.py`/`tickets.py`/`mock_impl.py` 去除运行时 `MOCK_USERS_DB`
  - [x] CP-2 [Track A]: `saga_orchestrator.py` 去内存 `EnterpriseSystemState`/`mock_enterprise_systems`，落地真实 MySQL Saga（库存扣减/目录外物品兼容/LIFO 回滚、Ticket/Purchase/Approval 外键联动），接入 `approval_node.py` 与 `approval.py`（响应补充 `purchase_id`/`ticket_id`）
  - [x] CP-3 [Track A]: 重写 `test_saga_rollback.py` 并完成审批/认证/迁移回归（Track A 定向 12 套件 `91 passed`）
  - [x] CP-4 [Track B]: 真实 `grant_system_permission`/`submit_reimbursement` 工具 + `registry`/`slot_extractor`（541 行 `<= 550`）/`tool_node`/`router_node`/`context_window` 集成（6 -> 8 工具）
  - [x] CP-5 [Track B]: 删除 `swarm_router.py`/`subgraphs/*`/`test_swarm_collaboration.py`，替换 `test_subgraphs.py`，更新 `test_tools.py` 及 Fix Loop 1 修复 `benchmark/production_load_test.py`；通过 `ruff` (`0` errors)、`mypy` (`68` 修改/新增 `.py` 文件 `0` errors)、定向 `pytest` (20 套件 `246 passed`)、全仓 `pytest` (`537 passed, 0 failed`)、`vite build` (`7,925` modules, `0` errors, `8.49s`)、`verify_frontend_dejargon.py` (`52` files, `0` violations)、Alembic `20261206_0003 (head)` / `init_db.py --verify` (`11` ORM 表 / `10` users)、OpenAPI `43` paths、Qdrant (`82` pts, `1024`-d `parent_child_v1`) 与 Reviewer 11 维审查 (`100/100 APPROVED`)

- [x] **Sprint P-03 / Issue-0076: 非闭环空壳孤儿模块清理与文档台账收敛 - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Track A]: 物理移除空壳孤儿模块、内存运维模拟器与耦合脚本/单测（`backend/core/graph_rag.py`、`backend/ops/{__init__,canary_controller,disaster_recovery}.py`、`benchmark/{canary_rollout_inspector,disaster_recovery_drill}.py`、`backend/tests/unit/test_{graph_rag,canary_rollout,disaster_recovery_ops}.py` 共 9 个文件及 `backend/ops/` 目录），完整保留 `deployments/helm/`
  - [x] CP-2 [Track A]: 运行时解耦 `retrieve_node.py`（移除 `default_enterprise_kg`、`graph_rag` 文档注释与 `_attach_graph_rag_context` Pass 1/Pass 2 调用）、`generate_node.py`（移除 `_is_low_confidence_context` 中 `graph_rag_topological_reasoning` 特判）与 `chat_ws.py`（移除 `build_traceable_sources` 中 `enterprise_knowledge_graph` / `graph_rag_topological_reasoning` 特判）
  - [x] CP-3 [Track A]: 适配并加固关联单元测试（`test_admin_config_rbac.py`、`test_graph_topology.py` 新增孤儿移除断言、`test_contextual_query_rewriter.py` 改写为验证 `standalone_query` 传入 `retriever.aretrieve`、`test_hard_refusal_and_citations.py` 验证未评分图谱载荷拦截与 Prefix Cache 接地、`test_production_hardening.py` 补充 `CircuitBreaker` `HALF_OPEN -> CLOSED` 恢复验证），全仓残留引用清零；通过 `ruff` (`0` errors)、`mypy` (`8` 修改文件 `0` errors / `154` 全仓基线 `0` 新增)、定向 `pytest` (6 套件 `59 passed`)、全仓 `pytest` (`512 passed, 0 failed`)、`verify_frontend_dejargon.py` (`52` files, `0` violations)、OpenAPI `43` paths (`IN_SYNC=True`)、Qdrant (`82` pts, `1024`-d `parent_child_v1`) 与 Reviewer 11 维审查 (`100/100 APPROVED`)
  - [x] CP-4 [Track B]: 收敛 `docs/DEFERRED_MODULES.md`（更新 `最后更新` 为 `2026-12-07`，将 `DF-05`、`DF-06`、`DF-07` 标记为已物理移除并明确包含 `benchmark/` 脚本清单与保留 `deployments/helm/`）
  - [x] CP-5 [Track B]: 收敛 `docs/MOCK_INVENTORY.md` 至 `V2.12` 基线（对齐 Section 1/2/3/4 真实 MySQL 8.4 / RAG / LLM / `DF-02` 现状，并在 Section 6 核销 `Issue-0076` 移除条目，保持 `docs/PRODUCTION_SIGNOFF.md` 基线断言无损）

- [x] **Sprint P-03 / Issue-0077: 全链路白盒 Trace（Langfuse/OTel）与点踩回归闭环 - [100% COMPLETED · APPROVED (95/100)]**
  - [x] CP-1 [Track A]: 依赖装配与双栈底座（更新 `backend/pyproject.toml` 新增 `opentelemetry-*` 与 `langfuse`；扩展 `backend/core/config.py`；在 `backend/core/metrics.py` 新增线上 Faithfulness 抽样与低分告警 Prometheus 指标；升级 `backend/core/telemetry.py` 为真实 OTel + Langfuse 双栈引擎与 PII/密钥脱敏及离线零阻塞降级；在 `backend/main.py` 挂载 `TracingMiddleware` 与 `lifespan` 清理）
  - [x] CP-2 [Track A]: LangGraph 白盒回调与流后异步质检（实现 `EnterpriseTraceCallbackHandler` 捕获节点摘要、`rerank_score`/`score`/`bm25_score`、`cached_tokens`/`cache_hit` 与 Token 消耗；实现流后异步无参考 `evaluate_reference_free_faithfulness()` 与 `< 0.7` `faithfulness_low` 告警打标；集成 `workflow.py`、`retrieve_node.py`、`generate_node.py`、`chat_ws.py` 含 `complete.message_id` 与 `monitoring.py`）
  - [x] CP-3 [Track A]: 点踩上下文自动富化与回归闭环（升级 `backend/api/v1/feedback.py` 自动关联 `session_id` 并补全脱敏 `context_snapshot`/Trace 元数据；新建 `benchmark/export_badcases.py` 导出 `score == -1` 样本至 `benchmark/badcases-dataset.json` 并内置黄金集 `80..120` 与 `0.15..0.25` 拒答率合并守卫及 `--run-eval` 一键联动 `eval_ragas.py`；更新 `docker-compose.yml` 补齐自托管 `langfuse` 与 `langfuse-postgres` 服务）
  - [x] CP-4 [Track B]: 前端点踩交互连线与管理员追踪卡片（升级 `useChatStream.js`、`MessageItem.vue`、`ChatContainer.vue` 绑定真实点赞/点踩提交且严守 `DF-04` 与零黑话/零 Emoji 红线；在 `AdminMonitoringView.vue` 新增管理员专属「全链路追踪与在线忠实度质检」中性单色卡片）
  - [x] CP-5 [Track A]: 全面升级 `backend/tests/unit/test_telemetry.py`（`15 passed`：覆盖 OTel `InMemorySpanExporter`、Mocked Langfuse Client、离线降级、LangGraph 节点/重排/缓存回调、PII/密钥脱敏、流后异步 Faithfulness `< 0.7` 告警打标与监控接口、反馈自动补全脱敏与 `export_badcases.py` -> `eval_ragas.py` 回归闭环），通过全套物理门禁（`ruff` 0 errors、`mypy` 12 修改/新增 `.py` 文件 0 errors / 154 全仓基线 0 新增、定向 9 套件 `65 passed`、全仓 `pytest` `521 passed, 0 failed`、`vite build` `7,925` modules 0 errors / `8.20s`、`verify_frontend_dejargon.py` `52` files 0 violations / 0 emojis、`docker compose config -q` EXIT=0、`3x /api/v1/health` `[200, 200, 200]`、OpenAPI `43` paths `IN_SYNC=True`、Qdrant `82` pts `1024`-d `parent_child_v1`、Reviewer 11 维审查 `95/100 APPROVED`）

- [x] **Sprint P-03 / Issue-0078: 可运行容器化一键交付与 Locust 真实并发压测基准 - [100% COMPLETED · APPROVED (90/100)]**
  - [x] CP-1 [Single-Track]: 补齐 `backend/pyproject.toml` 缺失容器运行时依赖（`celery`/`langchain-openai`/`prometheus-client`/`rank-bm25`/`openpyxl`/`PyJWT`/`bcrypt`/`python-multipart`/`websockets`），引入 `locust>=2.31.0` 与 `websocket-client>=1.8.0` 并装配至 `backend/.venv`（`locust-2.48.0`, `websocket-client-1.9.2`）
  - [x] CP-2 [Single-Track]: 修复真实健康探针（`mock_impl.py` `MockHR/ERP/OA` `SELECT 1` 与实测 `latency_ms` + `asyncio.to_thread`、`factory.py` 消除 `wecom`/`dify` `0.1ms` 与假 `"UP"` 并支持 `"NOT_CONFIGURED"` 与真实 HTTP 探活及动态 `overall_status`、`health.py` 补充 `checks`/`celery_worker`/`langfuse` 实测状态），并落地高并发瓶颈优化（`config.py`、`session.py`、`auth.py` 按需冷种子化、`checkpointer.py` 释放 MySQL `QueuePool` 全局锁竞争）
  - [x] CP-3 [Single-Track]: 新建根目录 `Dockerfile`、`.dockerignore`、`backend/scripts/docker_entrypoint.sh`、`frontend/Dockerfile` 与 `frontend/nginx.conf`（`/api/` + `/api/v1/ws/` Upgrade + SPA `try_files`），重构 `docker-compose.yml` 一键编排 `backend`/`frontend`/`mysql:8.4`/`redis`/`qdrant`/`celery-worker`/`langfuse-postgres`/`langfuse` 全套服务、健康探针与 `service_healthy` 依赖，完成 `docker compose config -q` 校验（`EXIT=0`）
  - [x] CP-4 [Single-Track]: 新建 `benchmark/locustfile.py`（真实登录、REST + WebSocket TTFT/Complete 压测），重构 `benchmark/production_load_test.py` 与 `benchmark/stress_test.py` 彻底清除 `asyncio.sleep` 假延迟与 Emoji（改用 `httpx.AsyncClient` 真实 `base_url`/`ASGITransport` 并发压测），并在本机实测 `20` VU (`462` reqs, `0%` err, `23.30 RPS`) 与 `50` VU (`890` reqs, `0%` err, `35.84 RPS`) Locust 压测落盘真实 `benchmark/load_test_report.md` 与 `benchmark/load_test_results.json`
  - [x] CP-5 [Single-Track]: 新建 `backend/tests/unit/test_health_probes.py` 并更新 `backend/tests/unit/test_production_hardening.py`（含 AST 零 `asyncio.sleep` 断言并完整保留 `TestProductionSignoffDocument`），完成全量门禁（`ruff` 0 errors、`mypy` 12 修改/新增 `.py` 文件 0 errors / 155 全仓 0 新增、定向 `18 passed`、全仓 `pytest` `526 passed, 0 failed`、`vite build` `7,925` modules / `8.24s` / 0 errors、`verify_frontend_dejargon.py` `52` files / 0 violations / 0 emojis、`docker compose config -q` EXIT=0、3x `/api/v1/health` `[200, 200, 200]`、OpenAPI `43` paths / `111,996` bytes `IN_SYNC=True`、Qdrant `82` pts `1024`-d `parent_child_v1`、Reviewer 11 维审查 `90/100 APPROVED`）

- [x] **PRODUCTION HARDENING / Issue-0079: 修复 Windows `WinError 10013` 端口绑定失败与 `start_app.bat` 全仓重载范围过大问题 - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Single-Track]: 新建零依赖 Python 端口探测工具 `scripts/resolve_port.py`（基于 `127.0.0.1` 真实 `socket` bind 探测跳过 `WinError 10013` / `EACCES` / `EADDRINUSE`，支持 `BACKEND_PORT` 环境变量覆盖、候选顺延 `(8000, 18000, 18001, 28000, 38000, 8080)` 与动态临时端口兜底及 `--json`/`--strict-override`/`--no-ephemeral` CLI 选项）
  - [x] CP-2 [Single-Track]: 联动改造 `frontend/vite.config.js`、`start_app.bat`、`stop_app.bat` 与 `start_demo.ps1`（`vite.config.js` 按优先级解析 `VITE_API_PROXY_TARGET` / `BACKEND_PORT` 并保留 `http://127.0.0.1:8000` 兜底；`start_app.bat` 与 `start_demo.ps1` 调用 `resolve_port.py` 动态绑定后端端口、启用 `--reload-dir backend` 锁定重载范围、透传代理环境变量至前端并清除系统 Emoji；`stop_app.bat` 支持候选端口/动态记录端口/窗口进程树 `/T` 清理）
  - [x] CP-3 [Single-Track]: 新建 `backend/tests/unit/test_port_resolver.py` 定向单元测试（`16 passed`，覆盖真实监听 `EADDRINUSE`、模拟 `PermissionError` / `EACCES` / `WinError 10013` 顺延回退、OS 临时端口兜底、`BACKEND_PORT` 覆盖与严格模式、非法端口参数校验及 CLI 输出/退出码契约）
  - [x] CP-4 [Single-Track]: 完成 Windows 宿主机实测与全量门禁验收（跳过内核保留端口 `8000` 自动选定 `18000` 并由 Uvicorn 正常绑定提供 `GET /api/v1/health` 3x HTTP `[200, 200, 200]`；`ruff` `0` errors、`mypy` 2 新改 `.py` 文件 `0` errors / 156 全仓 `0` 新增、全仓 `pytest` `542 passed, 0 failed`、`vite build` `7,925` modules / `7.74s` / `0` errors、`verify_frontend_dejargon.py` `52` files / `0` violations / `0` emojis、OpenAPI `43` paths `IN_SYNC=True`、Qdrant `82` pts `1024-d` `parent_child_v1`、Reviewer 11 维审查 `100/100 APPROVED`）

- [x] **PRODUCTION HARDENING / Issue-0080: 修复 Windows `cmd.exe` UTF-8 批处理解析故障并建立纯 ASCII + UTF-8 BOM 启停体系 - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Single-Track]: 重构 `start_app.bat` 与 `stop_app.bat` 为 100% 纯 ASCII (`0x00..0x7F`) + CRLF 入口（并对齐 `start_demo.bat` CRLF 与 `-ExecutionPolicy Bypass`），委托调用 PowerShell 编排脚本，杜绝 `chcp 936`/`65001` 下 `cmd.exe` 字节错位解析
  - [x] CP-2 [Single-Track]: 新建 `scripts/start_app.ps1`（UTF-8 with BOM + CRLF，并对齐 `start_demo.ps1` UTF-8 BOM、CRLF 与 `[Console]::InputEncoding` UTF-8），保持 `[1]`/`[2]` 模式选择（含 `.Trim()` 防尾部空格）、`scripts/resolve_port.py` 探测、`logs/backend_port.txt` 持久化、纯 ASCII `cmd.exe /k` + `Start-Process -WorkingDirectory` 启动 `Backend-FastAPI`（`--reload-dir backend`）与 `Frontend-Vue3`（`VITE_API_PROXY_TARGET`）、`-Mode`/`-DryRun`/`-NoPause` 与零系统 Emoji
  - [x] CP-3 [Single-Track]: 新建 `scripts/stop_app.ps1`（UTF-8 with BOM + CRLF），支持释放后端/前端监听端口与 `$env:BACKEND_PORT`、读取并清理 `logs/backend_port.txt`、关闭 `Backend-FastAPI*` / `Frontend-Vue3*` 窗口进程树及 `-DryRun`/`-NoPause`，并在 `chcp 936` 与 `chcp 65001` 下输出无乱码中文日志
  - [x] CP-4 [Single-Track]: 新建 `backend/tests/unit/test_launcher_encoding.py`，校验 `.bat` 纯 ASCII + CRLF、`.ps1` UTF-8 BOM + CRLF + 零 Emoji + PowerShell 5.1 AST 零语法错误，以及 `chcp 936` 与 `chcp 65001` 下 `start_app.bat` / `stop_app.bat` 真实跨代码页干跑验证
  - [x] CP-5 [Single-Track]: 执行 `ruff`（`0` errors）、`mypy`（修改/新增文件 `0` errors，全仓 `0` 新增）、定向 `pytest`（`29 passed`：`13` `test_launcher_encoding.py` + `16` `test_port_resolver.py`）、全仓 `pytest`（`554 passed` / `555` total，其中 `test_production_hardening.py::TestProductionLoadTestRunner::test_load_test_runner_batch_execution` 并发时序抖动 `1` 例在独立复跑中 `14/14` `7.76s` 全过，`0` 回归）、`vite build`（`7,925` modules / `8.73s` / `0` errors）、`verify_frontend_dejargon.py`（`52` files / `0` violations / `0` emojis）、`chcp 936`/`65001` 跨代码页干跑实测（`6/6 PASS`）、OpenAPI `43` paths（`IN_SYNC=True`）、Qdrant `82` pts（`healthy`, `1024-d`, `dimension_aligned=True`）与 Reviewer 11 维审查（`100/100 APPROVED`），产出 `.harness/runs/Issue-0080/developer.md` 与全套证据链

- [x] **SPRINT U-01 / Issue-0081: 回复去机械化与自然对话体表达重构（去除 `[RAG/Tool/Chat Answer]`、`【依据制度】` 与技术工单回执冗余） - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Single-Track]: 重构 `backend/core/context_window.py` 中 5 个 `STATIC_GENERATE_*_SYSTEM_PROMPT`（移除 `[RAG Answer]:`、`[Tool Answer]:`、`【依据制度】` 与原样复读全部工单 ID/SLA 要求，保持 `Issue-0074` 分支隔离与静态前缀缓存零动态字段约束，同时确保 `STATIC_GENERATE_RAG_SYSTEM_PROMPT` 不引入 `工单`/`工具` 禁用词），扩展 `_INTERNAL_TAG_RE` 并新增共享 `strip_internal_answer_tags`、`strip_tool_receipt_noise`、`distill_tool_payload` 与 `distill_approval_outcome` 清洗蒸馏函数（涵盖行首/序号前缀如 `2. [RAG Answer]:` 与 `【依据制度】` 行）
  - [x] CP-2 [Single-Track]: 重构 `backend/core/llm.py` 中 `LocalEnterpriseChatModel`（`_summarize_turn_tool_messages`、`_synthesize_response`、`_astream`），彻底移除 `[RAG Answer]:` / `[Tool Answer]:` / `【依据制度】：...` / `系统已记录本次调用审计流水` / `执行结果汇报` 模板与正则泄漏片段，将工具回执压缩为 1-2 句自然业务口语确认并引导至「工单中心」，同时严格保留 `Issue-0069` 低置信度拒答句式（含 `暂未在知识库中检索到` 与 `HR`/`财务部`/`归口部门` 引导，零调试参数泄漏）
  - [x] CP-3 [Single-Track]: 重构 `backend/graph/nodes/generate_node.py`，移除 `generate_node` 强加 `[Tool Answer]: ` / `[RAG Answer]: ` / `[Chat Answer]: ` 的后处理逻辑，精简 `_format_turn_tool_outputs` 与审批结果注入为面向员工的自然语言摘要（剥离原始 `ticket_id`、`P3`、响应/解决 SLA 与内部审批前缀同时保留 `/audit` 管理员摘要 `APP-...` 与状态 `metadata["answer_kind"]`），并在返回前经 `strip_internal_answer_tags`、`strip_tool_receipt_noise` 与「工单中心」兜底守卫净化
  - [x] CP-4 [Single-Track]: 更新 `backend/api/v1/chat_ws.py`，从 `backend/core/context_window.py` 复用并重导出 `strip_internal_answer_tags`（保持 `benchmark/eval_ragas.py` 兼容），新增流式前缀/尾注标签状态机过滤器 `StreamingAnswerTagFilter` 串联于 `StreamingSanitizer(window_size=32)` 之前（正常非标签首字符零额外 TTFT 延迟，跨 chunk 拦截 `[RAG/Tool/Chat Answer]:`、`2. [RAG Answer]:` 与 `【依据制度】` 行），并在 `complete` 事件维持字段后向兼容（可选附带 `answer_kind`）
  - [x] CP-5 [Single-Track]: 同步更新受影响单元测试（9 个原计划单测 + `test_websocket.py` + `test_graph.py`）并补充回归用例（流式跨 chunk 标签剥离与零 TTFT 延迟、自然语言工具回执不含 `Ticket ID`/`P3`/`SLA`、live-LLM 转写噪声兜底、`metadata["answer_kind"]` 校验、`Issue-0069` 拒答与 `Issue-0074` Prefix Cache 字节一致性）；通过 `ruff` (`0` errors)、`mypy`（15 个修改 `.py` 文件 `0` errors，全仓 `0` 新增）、全仓 `pytest`（`560 passed, 0 failed`）、`vite build`（`7,925` modules, `0` errors, `8.22s`）、`verify_frontend_dejargon.py`（`52` files, `0` violations, `0` emojis）、`3x /api/v1/health` (`[200, 200, 200]`)、OpenAPI `43` paths (`IN_SYNC=True`)、Qdrant (`82` pts, `1024`-d `parent_child_v1`) 与 Reviewer 11 维审查（`APPROVED 100/100`）

- [x] **SPRINT U-01 / Issue-0082: 多轮意图偏移防混淆与角色/库存反幻觉加固 - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Single-Track]: 改造 `backend/graph/nodes/router_node.py`（症状型硬件故障路由至 `chat` 并标记 `symptom_only_fault=True`、隐式借用与工位网络修复路由至 `create_ticket`、写入 `topic_drift_detected`/`drift_reason`、`context=[]` 及陈旧元数据每轮重置并保留 `override_intent="generate"`）
  - [x] CP-2 [Single-Track]: 改造 `backend/rag/query_rewriter.py` 与 `backend/graph/nodes/retrieve_node.py`（同域子场景漂移与假设 framing 隔离、`RewrittenQuery.topic_drift_detected`、`arewrite(..., topic_drift=...)` 历史剪枝与锚点防污染、`retrieve_node` 尊重 `topic_drift_detected` 隔离前序历史，保留合法椭圆/同级追问）
  - [x] CP-3 [Single-Track]: 改造 `backend/core/context_window.py`（强化静态提示词角色不可变与制度型号不等同于实时库存规则并严守 `STATIC_GENERATE_RAG_SYSTEM_PROMPT` 禁用词约束，新增 `format_requester_profile_section()` 与 `filter_history_for_turn()` 并接入 `build_agent_prompt_messages()`）
  - [x] CP-4 [Single-Track]: 改造 `backend/graph/nodes/generate_node.py` 与 `backend/graph/nodes/agent_node.py`（禁止单意图 `tool`/`approval`/`agent` 拼接陈旧 `context` 并保留 `retrieve -> tool/approval/agent` 复合路径、尊重 `override_intent="generate"`、未执行 `query_inventory` 时注入 `[实时库存状态]` 禁幻觉约束、补充 `symptom_only_fault` 故障对话引导与离线兜底、调用 `filter_history_for_turn()` 阻断前序假设角色与制度上下文污染）
  - [x] CP-5 [Single-Track]: 新建 `backend/tests/unit/test_topic_drift_regression.py` 并更新 `test_cognitive_router.py`、`test_contextual_query_rewriter.py` 与 `test_intent_routing_matrix.py`（覆盖 `Thinking process.txt` 3 轮场景离线+Mock LLM 端到端、`override_intent="generate"`、单意图与复合流 `context` 隔离、登录身份不可变及无 `query_inventory` 零库存幻觉防线）；通过 `ruff` (`0` errors)、`mypy`（10 个修改/新增 `.py` 文件 `0` errors，全仓维持 `45` 既有基线 `0` 新增）、定向 `pytest`（`96 passed, 0 failed`）、全仓 `pytest`（`574 passed, 0 failed`）、`verify_frontend_dejargon.py`（`52` files, `0` violations, `0` emojis）、`3x /api/v1/health`（`[200, 200, 200]`）、OpenAPI `43` paths（`IN_SYNC=True`）、Qdrant（`82` pts, `1024`-d `siliconflow:BAAI/bge-m3:1024`）与 Reviewer 11 维审查（`APPROVED 100/100`）

- [x] **SPRINT U-01 / Issue-0083: 多轮工单草稿智能提炼、复合拆单与 HITL 确认协议 - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Single-Track]: 在 `backend/tools/impl/ticket_tools.py` 实现多轮工单草稿提炼器与复合拆单引擎（`adistill_ticket_drafts` / `distill_ticket_drafts_deterministic` / `normalize_ticket_draft` / `build_ticket_draft_confirm_payload`，接入 `filter_history_for_turn` 抗漂移隔离、非思考 LLM `thinking=False`/`streaming=False`/`callbacks=[]` 与超时 `local_fallback` 兜底、`departments.py` 规范校验与 SLA 元数据补充），并在 `backend/tools/slot_extractor.py` 对接且严守 `<= 550` 行预算（实测 `530` 行）及缺参追问语义
  - [x] CP-2 [Single-Track]: 扩展 `backend/graph/state.py` (`ticket_drafts`)，改造 `backend/graph/nodes/tool_node.py`（`tool_calls` Path 1 与语义抽槽 Path 2 拦截 `create_ticket` 零落库、强绑定登录态 `user_id` 并转入确认状态）、在 `backend/graph/nodes/approval_node.py` 新增 `ticket_confirm_node`（`interrupt(confirm_payload)` 暂停，唤醒执行 `confirm`/`edit`/`cancel` 并保持 >5,000 RMB 采购审批零回归），加固 `agent_node.py` 并在 `backend/graph/workflow.py` 接入 `ticket_confirm -> generate` 边
  - [x] CP-3 [Single-Track]: 改造 `backend/api/v1/chat_ws.py`（`ConnectionManager` thread/user 绑定与 `notify_ticket_created_realtime`、保留 `("router", "retrieve", "tool", "approval")` 字面量并隔离 `ticket_confirm` / `internal_ticket_draft` 流、推送 `type: "ticket_draft_confirm"` 与 `"ticket_created"`）及 `backend/api/v1/tickets.py`（新增 `POST /api/v1/tickets/confirm` 支持 `confirm`/`edit`/`cancel`、`departments.py` 严格枚举校验 `400`、thread/session 归属 RBAC `401`/`403`、`Command(resume=...)`、`ChatMessage` 持久化、简洁人话回执与实时通知下发）
  - [x] CP-4 [Single-Track]: 对齐更新既有用例（`test_ticket_closed_loop.py`、`test_tools.py`、`test_graph_topology.py`、`test_topic_drift_regression.py`、`test_hyde_and_policy_coverage.py`）并扩充 `test_slot_extractor.py`、`test_approval_flow.py` 及新建 `backend/tests/unit/test_ticket_draft_confirm.py`（7 个核心用例），覆盖单诉求/复合拆单/LLM 超时降级/确认前零落库/WS `ticket_draft_confirm` 与 `{type: "resume"}`/REST `confirm`/`edit`/`cancel`/RBAC 与 >5,000 RMB 无回归
  - [x] CP-5 [Single-Track]: 通过 `ruff` (`0` errors)、`mypy`（16 个修改/新增 `.py` 文件 `0` errors，全仓维持 `45` 既有基线 `0` 新增）、定向 `pytest`（9 套件 `136 passed, 0 failed`）、全仓 `pytest`（`581 passed, 0 failed`）、`verify_frontend_dejargon.py`（`52` files, `0` violations, `0` emojis）、`3x /api/v1/health`（`[200, 200, 200]`）、OpenAPI `44` paths（新增 `POST /api/v1/tickets/confirm`，`IN_SYNC=True`）、Qdrant（`82` pts, `1024`-d `siliconflow:BAAI/bge-m3:1024`）与 Reviewer 11 维审查（`APPROVED 100/100`），并生成 `.harness/runs/Issue-0083/developer.md` 与全套证据链

- [x] **SPRINT U-02 / Issue-0084: 对话内工单 HITL 确认卡片 (`@vue-bits/Stepper` + `SpotlightCard`) - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Single-Track]: 从 `@vue-bits` 注册表引入并适配 `frontend/src/components/ui/SpotlightCard.vue` 与 `frontend/src/components/ui/Stepper.vue`（纯 JS `<script>` / `<script setup>` 规范化、`useTemplateRef` 改为 Vue 3.4 兼容 `ref(null)`、保留 `export const Step`、暖白/曜黑双主题 CSS Token 适配与缩容步骤夹紧），并新建 `frontend/src/api/tickets.js`（`confirmTicketDrafts` 对接 `POST /api/v1/tickets/confirm`）
  - [x] CP-2 [Single-Track]: 升级 `frontend/src/composables/useChatStream.js` 与 `frontend/src/stores/chatStore.js`（`nodeNaturalMapping` 新增 `ticket_confirm`、`ticket_draft_confirm` 防死锁解锁与载荷绑定、`ticket_created` 跨会话隔离与按 `ticket_id` 幂等去重及 `ticketStore.fetchStats('auto')` 更新、导出 `submitTicketConfirmAction`，以及 `sessionTicketDrafts` 会话切换/历史回放恢复）
  - [x] CP-3 [Single-Track]: 新建对话内生成式 UI 确认卡片 `frontend/src/components/chat/TicketDraftCard.vue`（`SpotlightCard` 外框、单草稿行内编辑 + `<teleport>` 响应式核对弹窗、复合拆单 `@vue-bits/Stepper` 逐张核对/编辑/单条移除/批量提交、`confirm` vs `edit` vs `cancel` 语义、非空超长校验与内联错误提示、提交后收敛只读回执隐藏 `draft_id`/`thread_ws_*`/冗长 SLA 并提供“查看工单进度”直达 `/tickets`、零系统 Emoji 与零硬编码）
  - [x] CP-4 [Single-Track]: 集成 `TicketDraftCard.vue` 至 `frontend/src/components/chat/MessageItem.vue` 与 `frontend/src/components/ChatContainer.vue`（绑定 `ticketConfirmAction` 事件与 loading/error 响应式 props、待确认空正文引导语及会话切换前 `syncSessionRuntimeMessages` 运行时快照同步）
  - [x] CP-5 [Single-Track]: 通过前端生产构建（`vite build` `7,931` modules transformed / `401.26 kB` / `7.74s` / `0` errors）、`verify_frontend_dejargon.py`（`56` files / `0` violations / `0` emojis）、`@vue/compiler-sfc` 纯 JS SFC 编译（`5` SFCs OK）、`ruff` (`0` errors)、`mypy`（`0` new errors）、定向 `pytest` (`test_ticket_draft_confirm.py` `7 passed`)、全仓 `pytest` (`581 passed, 0 failed`)、`3x /api/v1/health` (`[200, 200, 200]`)、OpenAPI `44` paths (`IN_SYNC=True`)、Qdrant (`82` pts, `1024`-d `siliconflow:BAAI/bge-m3:1024`) 与 Reviewer 11 维审查（`APPROVED 100/100`）

- [x] **SPRINT U-02 / Issue-0085: 工单中心 SLA 倒计时、流转 Stepper 与侧栏 BellToggle 通知动效 - [100% COMPLETED · APPROVED (95/100)]**
  - [x] CP-1 [Track A]: 在 `backend/core/departments.py` 新增 `TICKET_SLA_DURATIONS`、`get_ticket_sla_durations()`、`format_utc_iso()` 与 `compute_ticket_sla_fields()`，并在 `backend/api/v1/tickets.py`（`_serialize_ticket`）与 `backend/adapters/mock_impl.py`（`MockOAAdapter.create_ticket`）统一输出 UTC `Z` `sla_response_deadline`、`sla_resolve_deadline`、`sla_server_now`、`sla_total_seconds`、`sla_response_total_seconds`、`sla_resolve_total_seconds`、`sla_stage` 与 `sla_is_overdue`（零 ORM 变更、无 8h UTC+8 偏移）
  - [x] CP-2 [Track A]: 在 `backend/tests/unit/test_ticket_closed_loop.py` 新增 6 项 SLA 契约单元测试与 API 集成校验（覆盖 `P0~P4` 时长、naive UTC 零 8 小时偏差、aware `+08:00` 归一化、响应/解决/完结/驳回/取消各阶段与超时边界），通过 `ruff`、`mypy` 与定向 `pytest`（`45 passed, 0 failed`）
  - [x] CP-3 [Track B]: 从 `@vue-bits` 规范化引入并适配 5 个纯 JS Vue 3.4 组件至 `frontend/src/components/ui/`（`Counter.vue`、`CometDial.vue`、`BellToggle.vue`、`SwipeToast.vue`、`SwipeRow.vue`），去除 TS 与 Vue 3.5 `useTemplateRef`/`useId`、修正 Tailwind 3.4 前置 `!` 修饰符、实现 `CometDial` 严格 `readonly` 非交互展示态、双主题语义 Token 适配、`prefers-reduced-motion` 降级与零系统 Emoji（`9/9` SFCs OK）
  - [x] CP-4 [Track B]: 升级 `frontend/src/views/TicketCenterView.vue`，接入共享 1s 定时器（`onUnmounted` 清理）与 `sla_server_now` 对齐的 `<Counter>` 倒计时 + `<CometDial :readonly="true">` SLA 进度环（区分响应/解决/已超时，终态/取消优雅收起），采用 `@vue-bits/Stepper`（`indicator` 不可点击切换态）覆盖全部工单流转状态与 `requires_approval: false` 免审批路径，并支持 `/tickets?ticket_id=...` 自动定位高亮与已读核销
  - [x] CP-5 [Track B]: 打通全局通知闭环：升级 `preferencesStore.js`（持久化 `ticketNotifyPublic` 至 `enterprise_ai_user_prefs_v1`）、`ticketStore.js`（增量快照比对、跨源幂等去重与通知队列）、`useChatStream.js`（WS `ticket_created` 与 confirm 同步入队）、`Sidebar.vue`（展开/折叠态）与 `MobileDrawer.vue`（独立防冒泡 `BellToggle` 与未读角标）、`App.vue`（20s 静默轮询 + `onUnmounted` 清理，公开态渲染 `SwipeToast` + `SwipeRow` 左滑标为已读并支持跳转 `/tickets?ticket_id=...`，勿扰态仅显示角标）；通过 `ruff` (`0` errors)、`mypy`（3 修改 `.py` 文件 `0` errors）、全仓 `pytest`（`601 passed, 0 failed`）、`vite build`（`7,937` modules / `0` errors / `8.38s`）、`verify_frontend_dejargon.py`（`61` files / `0` violations / `0` emojis）、OpenAPI `44` paths（`IN_SYNC=True`）、Qdrant（`82` pts, `healthy`）、`3x /api/v1/health`（`[200, 200, 200]`）与 Reviewer 11 维审查（`APPROVED 95/100`）

- [x] **SPRINT U-03 / Issue-0086: 工单中心全面去黑话、信息降噪与撤回主体纠偏 - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Track A]: 清理 `backend/core/departments.py`、`backend/api/v1/tickets.py` 与 `backend/tools/impl/ticket_tools.py` 黑话（`build_initial_workflow_logs()` 改用自然分配文案、移除权限提示与澄清文案 `归口`），并按实际操作主体角色生成 `cancel`/`reject`/`close` 默认备注，100% 保留既有 SLA 与序列化字段兼容
  - [x] CP-2 [Track A]: 扩充 `backend/tests/unit/test_ticket_closed_loop.py` 单元测试，覆盖无 `归口` 初始流转日志、去 `归口` 权限拒绝文案、员工自撤回 vs 主管/管理员取消与驳回主语及 `actor_name`/`actor_role` 准确性、SLA/API 字段向后兼容，并通过 `ruff` (`0` errors)、`mypy`（修改 5 个 `.py` 文件 `0` errors）与定向 `pytest` (`98 passed`)
  - [x] CP-3 [Track B]: 清理 `frontend/src/stores/ticketStore.js` (`售后SLA处置` -> `售后跟进处置`) 与 `frontend/src/components/chat/TicketDraftCard.vue` (`SLA` 注释并复核零用户态泄漏)，完成 `frontend/src/views/TicketCenterView.vue` 用户态去黑话（替换 `SLA`/`归口`/`全链路审计时间线`、移除 `ticket.action_taken` 渲染、英文角色名映射中文身份标签）与历史 `归口：` 日志平滑兼容
  - [x] CP-4 [Track B]: 完成 `frontend/src/views/TicketCenterView.vue` 卡片结构降噪（移除重复 `审核意见`/`处理结果` 双栏、终态 `SLA 计时已收起` 横幅与 `from_status -> to_status` 箭头）及基于 `workflow_logs` 最新 `cancel`/`reject` 条目的操作主体动态展示（`已由{actor}取消`/`已由{actor}驳回` 及无操作人兜底）
  - [x] CP-5 [Track B]: 扩展 `scripts/verify_frontend_dejargon.py` 拦截用户态工单黑话（独立 `SLA`、`归口`、`全链路审计时间线`、`发送 P1 紧急邮件`、`已由申请人撤回`、`ticket.action_taken` 等），精准豁免 `sla_stage`/`response_sla`/`resolution_sla`/`getTicketSlaView` 及管理员看板/静态制度库；通过 `npm run build` (`vite build` `7,937` modules / `0` errors / `9.02s`)、`verify_frontend_dejargon.py` (`61` files / `0` violations / `0` emojis)、`@vue/compiler-sfc` 纯 JS SFC 编译、全仓 `pytest` (`605 passed, 0 failed`)、`TestClient /api/v1/health` (`[200, 200, 200]`)、OpenAPI `44` paths (`IN_SYNC=True`) 与 Reviewer 11 维审查 (`APPROVED 100/100`)

- [x] **SPRINT U-03 / Issue-0087: 高保真复现 WebGL 流体登录/注册一体化页面与 RBAC 安全注册接口 - [100% COMPLETED · APPROVED (95/100)]**
  - [x] CP-1 [Track A]: 在 `backend/api/v1/auth.py` 新增 `RegisterRequest` 与 `POST /api/v1/auth/register`（校验用户名 `3..64` 位 `[A-Za-z0-9_.-]+` 与密码 `6..128` 位且 `<= 72` UTF-8 字节，前置 `seed_demo_users(db)` 占用保护、`IntegrityError` 409 冲突拦截、`get_password_hash()` bcrypt 加密入库、服务端强制锁定 `role="employee"` / `role_label="普通员工"` / `department="综合事务部"` / `department_code="IT"` / `title="企业员工"` / `rank="P5"` 且绝不返回 JWT 或密码字段），并收紧 `backend/core/rbac.py` `_query_demo_identities()` 与 `auth.py` `switch_demo_role()` 仅限 `DEMO_ACCOUNT_ORDER` 9 个演示账号
  - [x] CP-2 [Track A]: 扩充 `backend/tests/unit/test_auth_role_isolation.py` 单元测试，覆盖 `POST /api/v1/auth/register` 正常注册 + 立即登录/`/auth/me`/工单隔离闭环、409 重复用户名与保留演示账号拦截、400 非法用户名/短密码/超长字节校验、服务端 `role="employee"` 防提权锁（校验访问 `/admin` 接口返回 403）及注册后 `/identities` 保持 9 账号与 `/switch-role` 隔离防线（`11 passed, 0 failed`）
  - [x] CP-3 [Track B]: 在 `frontend/` 安装 `ogl` (`^1.0.11`) 并更新 `frontend/package.json` 与 `frontend/package-lock.json`；新建纯 JS Vue 3.4 组件 `frontend/src/components/ui/DarkVeil.vue`（完整保留 4 层 CPPN 神经网络 GLSL 着色器与 uniform 监听、WebGL 不可用降级、`prefers-reduced-motion` 单帧静态渲染及 `WEBGL_lose_context` 销毁释放）与 `frontend/src/components/ui/DecryptedText.vue`（以 `ref(null)` 替代 `useTemplateRef`、`IntersectionObserver` 视口触发、顺序/方向/循环重播、`sr-only` + `aria-hidden` 无障碍层、`prefers-reduced-motion` 保护与卸载清理）
  - [x] CP-4 [Track B]: 更新 `frontend/index.html` 加载 `Poppins` 字体（保留本地系统字体回退），在 `frontend/src/stores/authStore.js` 新增 `register(username, password)`（严守 Gotcha #2 契约不写 `token` 至 `localStorage` 且不改变登录态），并重构 `frontend/src/views/LoginView.vue` 为 Tailwind v3.4.1 高保真 WebGL 双栏登录/注册一体化页面（`#06060f` 兜底底色、`<DarkVeil>`、径向边缘羽化 `.login-card`、左栏企业 AI 矢量 Logo 与三语错峰 `<DecryptedText>`、右栏玻璃拟态表单 + `<transition name="fade-slide">` 确认密码 + `Loader2` 提交态 + 内联提示条替代 `ElMessage` + 底部可折叠 9 账号无密码快捷切换 + 右上角主题切换与安全 `redirect` 跳转，零系统 Emoji、零黑话、零 `MovieRec` 资产）
  - [x] CP-5 [Track B]: 完成前端生产构建 `npm run build` (`vite build` `8,005` modules / `0` errors / `10.17s`)、`@vue/compiler-sfc` 纯 JS SFC 编译校验（`DarkVeil.vue` / `DecryptedText.vue` / `LoginView.vue` 零 TS 与零 Vue 3.5 API）、`scripts/verify_frontend_dejargon.py`（`63` files / `0` 违规 / `0` 禁用 Emoji）、`ruff` (`0` errors)、`mypy`（修改 `3` 个 `.py` 文件 `0` errors）、全仓 `pytest`（`608 passed, 0 failed`）、`3x /api/v1/health`（`[200, 200, 200]`）、OpenAPI `45` paths（`IN_SYNC=True`）与 Reviewer 11 维审查（`APPROVED 95/100`），并在 Wave 5 文档同步阶段将 `docs/PROJECT_PROGRESS.md` 中原 `Issue-0087 ~ Issue-0089` 后推为 `Issue-0088 ~ Issue-0090`

- [x] **SPRINT U-03 / Issue-0088: 工单转移流转闭环（跨类型/跨部门无缝转单，如借用转报修） - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Track A]: 升级 `backend/core/departments.py`（新增严格部门/类型/优先级校验 `validate_*`、从 `workflow_logs` 提取最新转移 UTC 时间的 `extract_latest_transfer_at()`、`resolve_ticket_transfer_fields()` 及支持 `sla_anchor_at` 参数的 `compute_ticket_sla_fields()` 零迁移重置转单倒计时并严格保持 8 键与 UTC `Z` 契约）
  - [x] CP-2 [Track A]: 升级 `backend/api/v1/tickets.py`（`VALID_TICKET_ACTIONS` 与 `TRANSITION_TABLE` 5 个非终态接入 `transfer` 并阻断 4 个终态，`TicketActionPayload` 支持 `target_ticket_type`/`target_department`/`target_priority`，新增 `_is_assignee_for_ticket` 完善部门主管/管理员/当前处理人/本人申请人转单 RBAC 隔离与无头兼容，执行状态/审批标记重算、旧指派审批解决字段清理、结构化零黑话 `workflow_logs` 写入及 `_serialize_ticket` 传入 `sla_anchor_at` 与 `last_transferred_at`）
  - [x] CP-3 [Track A]: 更新 `backend/tests/unit/test_ticket_closed_loop.py`（适配 L181 `allowed_actions` 为 `["cancel", "transfer"]`，新增 4 组覆盖 5 非终态合法转单、4 终态/非法参数/空转单 `400`、跨类型审批流转与旧字段清理、零迁移 `sla_anchor_at` 重算与后续 `start` 衔接、`workflow_logs` 零黑话验证及完整 RBAC `200`/`403` 隔离测试；定向 `46 passed, 0 failed`）
  - [x] CP-4 [Track B]: 升级 `frontend/src/api/tickets.js`（新增 `resolveAuthHeaders`、`executeTicketAction` 与 `transferTicket`）与 `frontend/src/stores/ticketStore.js`（新增 `transferTicket` action、`extractTransferMeta`/`buildTransferDedupKey`/`applyTicketMutation` + `mutationSeq` 竞态保护与自触发去重、升级 `buildSnapshotEntry` 与 `pollTicketUpdates` 纳入 `department`/`ticket_type`/`transfer_count`/`latest_transfer_ts` 确保跨部门转入与同状态转单精准触发未读角标与 `SwipeToast`，严守零 `SLA`/黑话规范）
  - [x] CP-5 [Track B]: 升级 `frontend/src/views/TicketCenterView.vue`（基于 `allowed_actions.includes('transfer')` 展示「转移工单」入口与 `<teleport to="body">` 转单弹窗，支持类型/部门默认联动与手动跨部门覆写、可选优先级、必填转移原因、自然语言流转预览、提交后即时刷新列表/统计/`<Stepper>`/`<Counter>`/`<CometDial>`/时间线路由胶囊 `getTransferRouteMeta` 及跨部门移出提示，保持纯 JS Vue 3.4、零系统 Emoji 与双主题语义一致），并通过全量门禁（`ruff` `0` errors、`mypy` 修改 `3` `.py` 文件 `0` errors、全仓 `pytest` `612 passed, 0 failed`、`vite build` `8,005` modules / `0` errors / `8.94s`、`verify_frontend_dejargon.py` `63` files / `0` violations / `0` emojis、`@vue/compiler-sfc` `SFC_OK lang=js bindings=129`、`3x /api/v1/health` `[200, 200, 200]`、OpenAPI `45` paths `IN_SYNC=True`、Qdrant `82` pts `healthy` 与 Reviewer 11 维审查 `APPROVED 100/100`）

- [x] **SPRINT U-03 / Issue-0089: 全链路 TTFT 降耗与零卡顿流畅流式输出重构 - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Track A]: 升级 `backend/core/redis.py`（`localhost -> 127.0.0.1`、`socket_connect_timeout=0.5`、`socket_timeout=0.8` 与 30s 熔断冷却/自动探测恢复/显式重置，保留 `/api/v1/health` 与 `/admin/monitoring/overview` 降级观测与 `aclose_redis_pool()`）、`backend/graph/checkpointer.py`（接入共享 Redis 熔断、托管后台异步 Redis L1 写入/失效与作用域代数防竞态守卫，严守 MySQL 与 HITL `interrupt()`/`Command(resume=...)` 一致性）、`backend/core/llm.py`（`SemanticPromptCache` 接入熔断与 `schedule_aset()` 托管后台写入并在 `ResilientChatModel._astream` 移出流式尾帧阻塞路径，同时在 `_build_lightweight_non_thinking_llm()`/`get_chat_llm(thinking=False)`/`_build_secondary_chat_models(thinking=False)`/`get_agent_llm()` 为 OpenAI 兼容通道显式透传 `extra_body={"enable_thinking": False}` 且不破坏官方 OpenAI/DeepSeek/Ollama/单测 stub）及 `backend/main.py`（`lifespan` 停机清理后台任务）
  - [x] CP-2 [Track A]: 重构 `backend/core/guardrails/output_sanitizer.py` `StreamingSanitizer` 为按需前瞻模式（未命中敏感前缀 0 字符即时透传；仅命中数字/`sk-`/`Bearer`/邮箱候选片段时启用最长 32 字符前瞻与跨边界上下文连续性/超长密钥尾段拦截，确保 6 类 PII/密钥 100% 脱敏零泄露），升级 `backend/api/v1/chat_ws.py`（鉴权与输入/归属校验后第一时间下发 `start` 帧、消除 `astream_events` 前重复 `_get_graph_state()` 调用，并在 `on_chain_end(name="generate")` 即刻 `flush()` 剩余缓冲），并恢复 `backend/graph/nodes/router_node.py` 高置信制度问询 0ms 快速短路（完整守住 `Issue-0082` 多轮防偏移、每轮重置 `context=[]`、症状型故障路由 `chat` 与 `override_intent="generate"` 契约）
  - [x] CP-3 [Track A]: 补充并对齐后端定向及回归单元测试（`test_checkpoint_persistence.py`、`test_llm_infra.py`、`test_guardrails.py`、`test_websocket.py`、`test_rag_pipeline_and_streaming.py`、`test_cognitive_router.py`、`test_llm_first_cognitive_rag.py`、`test_colloquial_retrieval_recall.py`），覆盖 Redis 快速失败/30s 熔断恢复、非阻塞缓存/checkpointer 尾帧与 HITL 恢复、OpenAI 兼容 `enable_thinking=False`、按需 `StreamingSanitizer` 0 滞留与全 6 类跨 chunk 脱敏零泄露、WS 早 `start`/单次状态读/`generate` 结束即时 `flush()` 及 0ms 制度路由（`< 300ms`）与 `Issue-0082` 回归防线
  - [x] CP-4 [Track B]: 升级 `frontend/src/composables/useChatStream.js`（接入 `requestAnimationFrame` 帧节流 `token`/`thought` 增量队列，首字立即锁定 `durationSeconds`，并在 `complete`/`cancelled`/`error`/`interrupt`/`ticket_draft_confirm`/`abortChat`/`resetThread`/切会话/`onUnmounted` 时立即排空并取消挂起 rAF 句柄，确保零丢字与状态锁干净释放）与 `frontend/src/components/chat/MessageItem.vue`（首字 0ms 渲染、流式阶段 `64ms` 前后缘节流防饥饿 Markdown 渲染、`!isActivelyTyping` 终态立即同步完整渲染与 `onUnmounted` 定时器清理，保持纯 JS Vue 3.4 `<script setup>`、双主题对比度、零 Emoji 与零黑话，且不触碰 `Issue-0090` `ThoughtLine.vue`/`ThoughtBadge.vue`）
  - [x] CP-5 [Track B]: 完成前端生产构建（`npm run build` / `vite build` `8,005` modules / `0` errors / `8.82s`）、`@vue/compiler-sfc` 纯 JS SFC 编译校验（`MessageItem.vue` OK）与 `scripts/verify_frontend_dejargon.py` 脱敏/零 Emoji 扫描校验（`63` files / `0` violations / `0` emojis），并通过后端全量门禁（`ruff` `0` errors、`mypy` 修改 `7` 个 `.py` 文件 `0` errors、全仓 `pytest` `624 passed, 0 failed`、`3x /api/v1/health` `[200, 200, 200]`、OpenAPI `45` paths `IN_SYNC=True`、Qdrant `82` pts `healthy`、Evaluator 基准 `RECOMMEND_DEPLOY 96.58/100` 与 Reviewer 11 维审查 `APPROVED 100/100` Post-Fix-Cycle-2）

- [x] **SPRINT U-03 / Issue-0090: `ThoughtLine` 思考流组件纯 JS/动效/双主题重构与极简文案 - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Track A]: 精炼 `backend/api/v1/chat_ws.py` 思考步骤文案（`step_mapping` 4 字自然短语、`rerank_retry` 为 `补充查阅`、`rerank` 为 `参考《{doc_name}》`（兜底 `企业制度`）、未知节点兜底 `处理中`），彻底清除裸浮点置信度与检索/重排/路由技术术语，并保持 WS 帧结构与流隔离零改动
  - [x] CP-2 [Track A]: 扩充 `backend/tests/unit/test_websocket.py` 极简文案与零置信度外泄回归测试（`test_ws_thought_steps_concise_copy_and_no_confidence_leak`），对齐 `backend/tests/unit/test_thought_persistence.py` 步骤样例，并在 `scripts/verify_frontend_dejargon.py` 增补 10 条冗长步骤黑话与置信度正则拦截（`ruff` `0` errors、`mypy` 修改 4 `.py` 文件 `0` errors、Wave 3 定向 `41 passed`、Wave 4 定向 `8 passed`）
  - [x] CP-3 [Track B]: 将 `frontend/src/components/ui/ThoughtLine.vue` 全文重写为 `660` 行纯 JS Vue 3.4 组件，移除 TS/`motion-v`/`@hugeicons` 与 Tailwind v4 语法（`starting:*`、尾置 `!`、`opacity-55`），补齐 `--tl-done: 0.85`/`--tl-timer: 0.78` 定义，接入暖白/曜黑双主题语义令牌（Light >= 7:1 / Dark >= 4.5:1），以 `lucide-vue-next`（`sparkle`/`dot`）+ `<TransitionGroup>` + CSS `@keyframes` 实现脉冲点、流光、逐条上浮淡入、模糊收敛、手风琴展开/收起、`ResizeObserver` + `tabular-nums` 对齐及 `prefers-reduced-motion`（CSS + `matchMedia` 清理）完整适配
  - [x] CP-4 [Track B]: 升级 `frontend/src/components/chat/ThoughtBadge.vue`、`frontend/src/components/chat/MessageItem.vue`（`showThoughtBadge` 覆盖 `nodeSteps.length > 0` 保留收起态思考条、透传动态 `phaseTitle` 并完整保留 Issue-0089 `64ms` 节流）与 `frontend/src/composables/useChatStream.js`（精炼 `nodeNaturalMapping` 含 `agent`、默认 `正在思考`/`处理中`，完整保留 Issue-0089 `requestAnimationFrame` 批处理队列），并依 Scope Amendment §6 清理 `frontend/src/composables/useWebSocket.js` 中 5 处历史步骤文案（零逻辑改动）
  - [x] CP-5 [Track B]: 完成前端生产构建（`vite build` `8,004` modules / `0` errors / `8.92s` / `index-ZiV764nY.js 550.08 kB`）、`@vue/compiler-sfc` 纯 JS SFC 编译校验（`ThoughtLine.vue` / `ThoughtBadge.vue` / `MessageItem.vue` 全通，zero TS/Vue 3.5/TW4/ease-in/Emoji）、`verify_frontend_dejargon.py`（`63` files / `0` violations / `0` emojis），并通过全仓 `pytest`（`625 passed, 0 failed`）、`3x /api/v1/health`（`[200, 200, 200]`）、OpenAPI `45` paths（`IN_SYNC=True`）、Qdrant（`82` pts `healthy`）与 Reviewer 11 维审查（`APPROVED 100/100`）

- [x] **SPRINT U-04 / Issue-0091: 全量企业知识库可操作流程 16 工具闭环、请假工单交互修复与审批实时同步 - [100% COMPLETED · APPROVED (95/100)]**
  - [x] CP-1 [Track A]: 扩展 `backend/core/departments.py`（新增 `LEAVE_REQUEST` / `ATTENDANCE_CORRECTION` 与 `CS_SEVERITY_PRIORITY_MAP`，保持 `HR_SERVICE.requires_approval = False`）与 `backend/tools/registry.py`（8 -> 16 工具 Pydantic v2 `extra="forbid"` 参数模型 + `SubmitReimbursementArgs.city_tier`），新增 6 个领域工具模块（`hr_tools.py`、`it_asset_tools.py`、`finance_special_tools.py`、`procurement_service_tools.py`、`security_compliance_tools.py`、`cs_refund_tools.py`），并增强 `ticket_tools.py`、`permission_tools.py`、`reimbursement_tools.py`、`purchase_tools.py`、`mock_impl.py` 及 `backend/tools/impl/__init__.py`（Alembic 迁移需求：`false`）
  - [x] CP-2 [Track A]: 新增 `backend/tools/domain_extractors.py` 并修改 `backend/tools/slot_extractor.py`（严格 `<= 550` 行，实测 `536` 行），修复 `_SWITCH_KWS` 与澄清上下文检测避免请假追问误切换，保持非思考 `thinking=False`/`streaming=False` 策略；升级 `router_node.py`（16 工具 `VALID_TOOL_HINTS` 与制度问答 vs 动作请求消歧）、`tool_node.py`（统一拦截 9 个工单草稿工具，确认前零写库）、`approval_node.py`（保留原工具名与逐草稿 `requires_approval`）及 `backend/core/llm.py`（修复 `"请年假"` 本地规则误走检索问题）
  - [x] CP-3 [Track A]: 修复 `backend/api/v1/approval.py`（`perm_`/`reimb_` 非采购审批批准/驳回时同步更新关联 `Ticket.status` 为 `APPROVED`/`REJECTED`，不误触发采购 Saga 回滚取消）与 `backend/api/v1/chat_ws.py`（直写工单工具持久化后实时推送 WS `ticket_created`，并保持 `("router", "retrieve", "tool", "approval")` 过滤字面量与流隔离）
  - [x] CP-4 [Track A]: 更新 `backend/tests/unit/test_tools.py`（8 -> 16 工具）与 `backend/tests/unit/test_ticket_closed_loop.py`（3 条领域样例 `tool_hint` 对齐），扩展 `test_slot_extractor.py`、`test_intent_routing_matrix.py`、`test_approval_flow.py`、`test_websocket.py`，并新增 `backend/tests/unit/test_kb_actionable_tools.py` 覆盖全量 34 项制度流程、单/多轮请假澄清、制度/动作消歧、退款审批阈值及审批工单状态同步（定向 11 套件 PASS，全仓 `pytest` `715 passed, 0 failed` (`+90` tests)，`ruff` 0 errors，`mypy` 0 errors）
  - [x] CP-5 [Track B]: 同步前端 `frontend/src/stores/ticketStore.js`、`frontend/src/components/chat/TicketDraftCard.vue`、`frontend/src/views/TicketCenterView.vue` 对 `LEAVE_REQUEST` / `ATTENDANCE_CORRECTION` 类型与详情弹窗审批徽标的适配，并升级 `frontend/src/stores/approvalStore.js` 与 `frontend/src/components/chat/ApprovalCard.vue` 按审批类别动态展示权限/报销/采购标题与策略摘要（纯 JS Vue 3.4，零硬编码、零 Emoji、双主题 WCAG 达标，通过 `vite build` `8,004` modules / `10.12s`、`verify_frontend_dejargon.py` `63` files / `0` violations / `0` emojis、OpenAPI `45` paths `IN_SYNC=True`、Reviewer 11 维审查 `APPROVED 95/100` 与 Evaluator `97.21/100 RECOMMEND_DEPLOY` [`34/34` Action 100%, `12/12` Policy Q&A 0.00% FP, `Security 100/100`]）

- [x] **SPRINT U-05 / Issue-0092: 暂停/中止全链路修复、ThoughtLine 计时冻结与悬空工单隔离 - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Track A]: 升级 `backend/core/task_manager.py`（`unregister_task` / `remove_task` 传入 `task` 对象身份校验、跟踪 `_task_requests` 及新增同/跨事件循环安全 `aabort_task()`）与 `backend/api/v1/chat.py`（`ChatAbortRequest` 扩展可选 `request_id`、抽取 `cleanup_aborted_thread_checkpoint()` 等待任务退出并使用 `as_node="generate"` 清除悬空 `next` 节点及残留工单草稿状态，Alembic 迁移需求：`false`）
  - [x] CP-2 [Track A]: 升级 `backend/api/v1/chat_ws.py`（原生支持 WS `abort`/`cancel` 帧及会话归属 RBAC、绑定 `task` 身份回调、全流式帧透传 `request_id`、通过快速 `__interrupt__` 写入探针零额外 `get_state` 开销检测并过期旧 `ticket_confirm`/`approval` 中断并在 `start` 后推送 `ticket_draft_expired`、强化当前轮次 `ticket_confirm`/`approval` 节点执行与 `trace_id`/`request_id` 守卫、取消后清理检查点）与 `backend/graph/nodes/router_node.py`（每轮清理 `ticket_drafts`、`escalate_to_ticket_confirm`、`ticket_confirm_*`、`ticket_applicant` 元数据并重置顶层 `ticket_drafts=[]`）
  - [x] CP-3 [Track B]: 升级 `frontend/src/composables/useChatStream.js`（生成每轮 `request_id` 并在发送新消息前清理旧 `PENDING` 草稿、`abortChat()` 乐观立即冻结 `isStreaming`/`isThinking`/`durationSeconds`/`completed`/`aborted` 后发送原生 WS `abort` 帧与 HTTP 兜底、维护 `activeRequestId`/`abortedRequestIds` 围栏丢弃过期或已中止回包、在 `interrupt`/`cancelled`/`error`/`ticket_draft_confirm`/`complete` 统一冻结计时器并处理 `ticket_draft_expired` 事件）
  - [x] CP-4 [Track B]: 升级 `frontend/src/components/chat/MessageItem.vue`（新增 `isTerminalMessage` 守卫强制退出 `thinking` 状态）、`frontend/src/components/ui/ThoughtLine.vue`（响应式 `timerText` 防重绘归零、同步 `stopTimerLoop()` 与 `setInterval` 终态二次守卫、修复 `elapsed === 0` 判定与卸载清理）及 `frontend/src/stores/chatStore.js`（`upsertSessionTicketDraft` 记录归属与源轮次锚点、新增 `expireSessionTicketDrafts()`、`reconcileSessionDraftMessages()` 严格校验归属/过期状态且禁止早期 `PENDING` 草稿跨轮漂移至后续轮次末尾）
  - [x] CP-5 [Track A]: 扩充 `backend/tests/unit/test_websocket.py`（+4 tests：TaskManager 身份竞态、`request_id` 隔离与透传、HTTP `/abort` 等待与检查点清理、原生 WS `abort`/`cancel` 与 `403` RBAC）与 `backend/tests/unit/test_ticket_draft_confirm.py`（+4 tests：旧中断过期与 `ticket_draft_expired` 推送、当前轮次 `ticket_draft_confirm` 守卫、`router_node` 元数据重置及 6 轮请假悬空不串台回归），通过 `ruff` (`0` errors)、`mypy`（6 个修改 `.py` 文件 `0` errors，全仓 `0` 新增）、定向 `pytest` (`28 passed, 0 failed`)、全仓 `pytest` (`723 passed, 0 failed`)、`vite build` (`8,004` modules / `8.91s` / `0` errors)、`@vue/compiler-sfc` (`SFC_OK`)、`verify_frontend_dejargon.py` (`63` files / `0` violations / `0` emojis)、`TestClient` 3x `/api/v1/health` (`[200, 200, 200]`)、`OPENAPI_PATHS=45` (`IN_SYNC=True`)、Qdrant (`82` pts, `healthy`) 与 Reviewer 11 维审查 (`APPROVED 100/100`)

- [x] **SPRINT U-05 / Issue-0093: 多轮槽位追问上下文防污染、取消/切话题逃生与意图仲裁重构 - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Single-Track]: 新建 `backend/tools/slot_escape.py`（`774` 行，Fix Cycle 1 落地 per-tool `_TOOL_LABEL_REGEXES` 字段标签校验防跨工具误截留并移除 UTF-8 BOM）并重构 `backend/tools/slot_extractor.py`（实测 `505` 行，严格 `<= 550` 行）与 `backend/tools/domain_extractors.py`（实现 `classify_cancel_intent` 纯取消与取消改道全覆盖、16 工具统一跨意图逃生、纯闲聊守卫、`evaluate_slot_relevance` 槽位相关性门控、`count_consecutive_clarifications` 最多容忍 1 次重复追问防死循环硬上限、低延迟非思考 `arbitrate_clarification_vs_escape` 二元仲裁与确定性 `local_fallback`，并修复 `apply_leave` `should_preserve_clarification_for_tool` 锁死缺陷，Alembic 迁移需求：`false`）；同步在 `backend/core/guardrails/input_guard.py` 落地中文提示词注入覆写（`PROMPT_INJECTION_OVERRIDE`）与系统提示词/API 密钥套取（`SECRET_EXFILTRATION`）边界正则安全热修（`test_guardrails.py` 覆盖拦截与无误伤正向放行）
  - [x] CP-2 [Single-Track]: 升级 `backend/graph/nodes/router_node.py`、`backend/graph/nodes/tool_node.py` 与 `backend/graph/nodes/approval_node.py`（扩展 `_is_policy_inquiry` 无问号口语制度问询识别且严守动作执行反误触护栏；Tier 1A-bis 接入 `aresolve_clarification_or_escape` 区分 `pure_cancel` 直转 `chat` 与 `cancel_and_pivot`/逃生/超限清零常规路由；逃生/取消/超限强制置位 `topic_drift_detected=True` 并清理/维护 `slot_clarification_attempts`）
  - [x] CP-3 [Single-Track]: 升级 `backend/core/context_window.py`、`backend/rag/query_rewriter.py`、`backend/graph/nodes/generate_node.py` 与 `backend/core/llm.py`（`filter_history_for_turn` 新增 `_is_slot_clarification_frame` 裁剪失效追问帧与污染摘要、`slice_history_after_drift` 将失效澄清轮次作为漂移截断边界实现零污染检索改写、落地 `slot_clarification_cancelled` 确定性礼貌取消答复且零 Emoji/零调试标签）
  - [x] CP-4 [Single-Track]: 扩充 `backend/tests/unit/test_slot_extractor.py`、`backend/tests/unit/test_intent_routing_matrix.py`、`backend/tests/unit/test_topic_drift_regression.py`、`backend/tests/unit/test_kb_actionable_tools.py` 与 `backend/tests/unit/test_guardrails.py`（覆盖 6 轮实测全链路、16 工具互切逃生、取消/改道、口语问询、纯闲聊逃生、有效续填防误逃、跨工具字段标签防误锁、中文注入/密钥套取拦截与良性问询放行、LLM 二元仲裁/隔离/降级、防死循环硬上限、零上下文污染及 `slot_extractor.py <= 550` 行门禁）
  - [x] CP-5 [Single-Track]: 完成 Fix Cycle 1 全量物理门禁与量化评测验收：`ruff check backend/ benchmark/` (`0` errors)、`mypy` 12 个修改/新增文件（11 生产文件含 `input_guard.py` + `test_slot_extractor.py`，`0` errors）、`slot_extractor.py` `505` 行（`<= 550`）与 `slot_escape.py` UTF-8 无 BOM、`16` 工具字母序校验（`sorted=True`）、`verify_frontend_dejargon.py` (`63` files / `0` violations / `0` emojis，零前端变更)、Fix Cycle 1 定向 5 测试文件 (`297 passed, 0 failed`) 与全仓 `pytest` (`798 passed, 0 failed`，`+75` tests vs `723` 基线)、`TestClient` 3x `/api/v1/health` (`[200, 200, 200]`)、OpenAPI `45` paths (`IN_SYNC=True`)、Qdrant (`82` pts, `1024`-d `siliconflow:BAAI/bge-m3`, `healthy`)、Reviewer 11 维审查 (`APPROVED 100/100`, `0 Critical`, `0 Warning`, `1 Info`) 与 Evaluator 综合评测 (`96.10/100 RECOMMEND_DEPLOY`：`Security 100.00%` [`24/24` 注入拦截, `4/4` 良性放行]、6 轮零污染 `7/7`、16 工具逃生 `18/18` 离线与在线、取消/改道 `19/19`、有效续填留存 `8/8` [`0%` 误逃]、Live Ollama `qwen3.5:2b` TTFT `50.58 ms`、RAGAS G4 `Faithfulness=0.9167` / `Recall@5=0.9167` / `Answer Relevancy=0.9306` / `Refusal=1.0000`)

- [x] **SPRINT U-05 / Issue-0094: 口语化日期/物料混合 NLU 升级、真实日历解析与全量工单大模型文字润色 - [100% COMPLETED · APPROVED (100/100)]**
  - [x] CP-1 [Track A]: 新建 `backend/tools/date_resolver.py`（`562` 行，锚定 `date.today()` 并支持 `today` 注入的确定性中文周一至周日日历解析器，覆盖省略连接符连周表达/显式与跨年区间/相对口语起算天数/单日与半天修饰及 `prefer_past` 模式，输出 `ResolvedDateRange` 精确 `YYYY-MM-DD`、`display_range`、`days`、`calendar_days`/`workdays`、`is_colloquial` 及 `format_today_calendar_anchor()` 与 `detect_colloquial_date_cue()`，Alembic 迁移需求：`false`）
  - [x] CP-2 [Track A]: 升级 `backend/tools/domain_extractors.py`（`895` 行）与 `backend/tools/slot_extractor.py`（实测 `513` 行，严格 `<= 550` 行）：接入 `date_resolver` 与目的从句剥离 `strip_item_purpose_clause()`（`"数位板用于工作"` -> `item_name="数位板"`、`reason="用于工作"`，并保护 `"显示器"`/`"供暖器"`/`"电源供应器"`），落地 `dirty_fields` / `detect_slot_refinement_needs()` 混合非思考 LLM 纠偏与 `YYYY-MM-DD` 日历锚点注入（仅覆写脏字段并经确定性日历二次校验，严守 Strategy 5.2 禁幻觉价格与 `Issue-0093` 逃生零回归）
  - [x] CP-3 [Track A]: 新建 `backend/tools/ticket_polisher.py`（`572` 行，共享异步非思考 LLM 润色器：`thinking=False`/`streaming=False`/`callbacks=[]`/标签 `["internal_slot_extractor", "internal_ticket_polish"]`/严格超时/连接池清理/`local_fallback`/合规字段与事实 Token 硬锁定及 `<think>`/Emoji/篡改拦截），接入全部 8 类领域工单模块（`hr_tools`/`it_asset_tools`/`finance_special_tools`/`procurement_service_tools`/`security_compliance_tools`/`cs_refund_tools`）、`ticket_tools.py`（全量 9 类工单覆盖）及 `backend/graph/nodes/tool_node.py`（Path 1 & Path 2 草稿装配前润色）；在 `backend/api/v1/tickets.py` 新增需 JWT 鉴权的 `POST /api/v1/tickets/polish`（注册于 `GET /{ticket_id}` 之前，OpenAPI `45 -> 46` paths，支持 `ticket_draft`/`new_ticket`/`transfer_reason` 三模式与 `polish_source: "llm" | "local_fallback"`）
  - [x] CP-4 [Track A]: 新建 `backend/tests/unit/test_date_resolver.py`（`145` 行）与 `backend/tests/unit/test_ticket_polisher.py`（`438` 行）并扩充 `test_slot_extractor.py`、`test_kb_actionable_tools.py`（覆盖口语日期矩阵锚定 `2026-12-17`/`2026-12-19`、目的从句剥离与脏字段纠偏/降级、确定性日历锁定与 Live 2B 漂移回归、`slot_extractor.py <= 550` 行门禁、全量 9 类工单润色与合规数值/日期防篡改锁定、`POST /api/v1/tickets/polish` `401`/`400`/`200` 及 `Issue-0091~0093` 零回归），通过 Fix Cycle 2 全量后端门禁（`ruff` `0` errors、`mypy` 17 修改/新增 `.py` 文件 `0` errors / 全仓 `0` 新增、定向 7 套件 `238 passed, 0 failed`、全仓 `847 passed, 0 failed` [`+49` vs `798`]、`16` 工具 `sorted=True`、`3x /api/v1/health` `[200, 200, 200]`、OpenAPI `46` paths `IN_SYNC=True`、Qdrant `82` pts `healthy`、Reviewer 11 维审查 `APPROVED 100/100` [`0 Critical, 0 Warning, 2 Info`] 与 Evaluator `95.66/100 RECOMMEND_DEPLOY` [`Date/Calendar 27/27`, `Hybrid NLU + Live 2B 41/41`, `9-Cat Polish 9/9 + Tamper 10/10`, `Security 100%`, `RAGAS G4 Faithfulness=0.9000 / Recall@5=0.9167 / Refusal=1.0000`, `Live TTFT 50.37 ms`]）
  - [x] CP-5 [Track B]: 在 `frontend/src/api/tickets.js` 新增 `polishTicketContent()`（复用 `resolveAuthHeaders` 对接 `POST /api/v1/tickets/polish`，Node 冒烟 `7/7 PASS`），在 `frontend/src/components/chat/TicketDraftCard.vue`（单单行内编辑、多单 `Stepper` 编辑、展开核对弹窗）与 `frontend/src/views/TicketCenterView.vue`（新建工单弹窗、转单原因区域）上线「AI 润色整理」（`Sparkles`/`Loader2`/`Undo2`、epoch 竞态守卫、内联对比预览、一键 `采用`/`放弃`/`撤销`、纯 JS Vue 3.4、双主题 WCAG 达标、零 Emoji、零开发黑话，通过 `vite build` `8,004` modules / `0` errors / `8.29s`、`@vue/compiler-sfc` `0` errors 与 `verify_frontend_dejargon.py` `63` files / `0` violations / `0` emojis）

---

## Historical Achievements (已交付稳态资产):
- [x] 前端现代化终端体验重塑 (Sprint F-01 ~ F-08 全部闭环，Vue3 + Tailwind + 响应式布局 + 人机协同审批卡片 100% 就绪)
- [x] LangGraph 状态机拓扑与意图路由核心框架 (StateGraph 骨架、条件边、工具注册器)
- [x] 基础设施与代码质量体系 (Ruff 0 错误 / 0 警告，自动化测试套件基线)
- [x] 多模态文档解析器骨架 (双栏重构、跨页表格合并与 Excel 表头解析基线)
