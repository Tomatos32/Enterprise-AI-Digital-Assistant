# HyDE (Hypothetical Document Embeddings) 架构设计与工程实现规范

> **状态**: `ACCEPTED / ISSUE-0064`  
> **适用系统**: Enterprise AI Digital Assistant (`FastAPI + LangGraph + Qdrant + BM25 + Vue3`)  
> **关联模块**: `backend/rag/hyde.py`, `backend/rag/splitter.py`, `backend/rag/query_rewriter.py`, `backend/rag/vector_store.py`, `backend/rag/retriever.py`, `backend/graph/nodes/retrieve_node.py`, `backend/api/v1/chat_ws.py`, `backend/core/runtime_config.py`, `backend/core/metrics.py`

---

## 1. 背景动机与语义鸿沟诊断 (Motivation & Semantic Gap Diagnosis)

在企业知识库问答场景中，员工提问往往具有**口语化、角色假设化、症状描述化**特征，而企业制度文档（`01_HR` ~ `06_CS`）普遍采用**正式 SOP 章节标题、规范条款与 Markdown 矩阵表格**编写，导致原始查询与目标知识切片之间存在显著的词汇与嵌入空间鸿沟：

1. **查询表达与制度文档形态失配**：
   - 示例提问：`"如果我成为UX工程师，公司会给我配备什么设备"`
   - 制度原文（`03_IT_信息安全与系统权限规范.md`）：`### 2.1 新员工入职设备标准配置矩阵` 下的 Markdown 表格（`| 岗位类别 | 标准配置电脑 | 辅助硬件配发 | 审批周期 |` 中的 `UI/UX 设计师`、`MacBook Pro 16" (M3 Pro, 36GB RAM)`、`4K 专业广色域显示器`）。
   - 口语词汇 `"成为UX工程师"`、`"配备什么设备"` 在稠密向量与 BM25 稀疏词项上均偏离正式制度正文，容易在初筛阶段被同含 `"工程师"` / `"职级"` 的 HR 晋升章节（`P/M Dual Ladder`）挤出 Top-K。
2. **Markdown 标题剥离放大了结构失联**：
   - 原 `backend/rag/splitter.py` 在按 `\n### ` 切分时将分隔符拼接到上一切片末尾（`piece = s + chosen_sep`），导致子切片丢失 `### 2.1 新员工入职设备标准配置矩阵` 标题，纯表格子切片更是完全丧失所属业务域与章节上下文。
3. **跨六大业务域泛化需求**：
   - 不能针对单个问题编写硬编码补丁，必须引入统一、可配置、可观测的 **HyDE (Hypothetical Document Embeddings)** 引擎，在检索侧生成“规范风格的企业制度假设文档”以桥接用户问题与正式 SOP 之间的语义距离，同时严守**零幻觉注入**红线。

---

## 2. 端到端系统架构与数据流 (Architecture & Data Flow)

```mermaid
flowchart TD
    Q["User Query (Colloquial / Hypothetical)"] --> R["router_node (Tier 1B / Tier 2 / Tier 3)"]
    R -->|"intent = retrieve"| RN["retrieve_node"]
    RN --> QR["QueryRewriter.arewrite() (Domains & Sub-queries)"]
    QR --> HG["HyDEGenerator.agenerate()"]
    HG -->|"hyde_enabled = false"| DIS["Method: disabled (hyde_document = empty)"]
    HG -->|"LRU Cache Hit"| CACHE["Method: cached result (cache_hit = true)"]
    HG -->|"Non-Thinking LLM (think=False, tags=['internal_hyde'])"| LLM["HyDE LLM Draft (<think> stripped)"]
    HG -->|"Timeout / Offline / local_fallback"| DET["6-Domain Deterministic SOP Synthesizer"]
    LLM --> TEL["record_hyde_event() -> telemetry.cognitive.hyde"]
    DET --> TEL
    CACHE --> TEL
    DIS --> TEL

    LLM -.->|"Ephemeral Retrieval Assist ONLY"| RET["HybridRetriever.retrieve(hyde_document, hyde_alpha=0.55)"]
    DET -.->|"Ephemeral Retrieval Assist ONLY"| RET
    CACHE -.->|"Ephemeral Retrieval Assist ONLY"| RET
    QR --> RET

    RET --> DENSE["Dense Search: L2(0.55*v_q + 0.45*v_hyde) + RBAC Filter"]
    RET --> BM25["Sparse BM25: Real Queries (w=1.0) + HyDE Auxiliary (w=0.5)"]
    DENSE --> RRF["Weighted Reciprocal Rank Fusion (k=60)"]
    BM25 --> RRF
    RRF --> RRK["Reranker.rerank(hyde_text=hyde_document)"]
    RRK --> CTX["state['context'] = Real KB Chunks & KG ONLY"]
    CTX --> GEN["generate_node (Zero HyDE Leakage)"]
    LLM -.->|"chat_ws.py drops 'internal_hyde' stream tokens"| WS["WebSocket Client Stream"]
```

---

## 3. 数学融合模型与检索排序策略 (Vector Blending, Weighted RRF & Reranking)

### 3.1 L2 加权向量融合 (Dense Embedding Blending)

设查询嵌入向量为 $v_q \in \mathbb{R}^d$，假设制度文档嵌入向量为 $v_{\text{hyde}} \in \mathbb{R}^d$，融合系数 $\alpha \in [0, 1]$（系统默认 $\alpha = 0.55$，保留原始查询主导权）：

$$
v_{\text{raw}} = \alpha \cdot \hat{v}_q + (1 - \alpha) \cdot \hat{v}_{\text{hyde}}, \quad \hat{v} = \frac{v}{\|v\|_2}
$$

$$
v_{\text{blend}} = \begin{cases}
\dfrac{v_{\text{raw}}}{\|v_{\text{raw}}\|_2}, & \|v_{\text{raw}}\|_2 > \varepsilon \quad (\varepsilon = 10^{-12}) \\
\hat{v}_q, & \text{otherwise (零范数安全退化)}
\end{cases}
$$

- 在 `backend/rag/vector_store.py::blend_embeddings()` 中实现：支持空向量、维度不匹配与零范数兜底，确保任何异常输入下均不会产生 `NaN` 或崩溃，退化为原始 $v_q$。
- 若启用查询改写多子查询，主查询执行 HyDE 混合向量检索，子查询保留独立稀疏/稠密召回通道，避免多意图信息被单假设文档过度平滑。

### 3.2 加权倒数排名融合 (Weighted Reciprocal Rank Fusion)

`backend/rag/retriever.py::reciprocal_rank_fusion(results_list, k=60, weights=None)` 对多路召回结果进行加权融合：

$$
\text{Score}_{\text{RRF}}(d) = \sum_{i=1}^{M} \frac{w_i}{k + \text{rank}_i(d)}
$$

- 真实查询与改写子查询通道权重：$w_i = 1.0$。
- HyDE 假设文档 BM25 辅助通道权重：$w_{\text{hyde}} = 0.5$。
- 保证假设文档仅用于召回“同域同构的真实制度条款/表格切片”，不会压制用户原始关键词命中的权威片段。

### 3.3 HyDE 感知重排器 (HyDE-Aware Reranker)

在 `Reranker.rerank(..., hyde_text: Optional[str] = None)` 中：
- 当 `hyde_text=None` 时，重排公式与历史行为 **100% 保持一致**（维持既有单元测试契约）。
- 当提供 `hyde_text` 时，计算 `hyde_overlap = _compute_token_overlap(hyde_tokens, doc_tokens)`，并以受控辅助项增强语义匹配分：
  - 原始查询词项重叠度占主导（权重 `0.85`），HyDE 辅助重叠度占温和增益（权重 `0.15`），且单文档提升受域权重与原始分约束，防止幻觉文本推高无关切片。

---

## 4. 零幻觉隔离与流式安全红线 (Zero-Hallucination & Stream Isolation Invariants)

1. **Retrieval-Only Invariant（严禁注入生成上下文）**：
   - `hyde_document` 在 `retrieve_node` 内**仅作为临时内存变量**传给 `HybridRetriever.retrieve(...)`。
   - `retrieve_node` 返回的 `state["context"]` **只允许包含**来自 Qdrant/BM25 的真实知识库切片与企业知识图谱事实，**绝不允许**把 `hyde_document` 写入 `state["context"]` 或 `generate_node` 提示词。
   - `updated_metadata` 仅记录脱敏后的诊断摘要标志：`hyde_method`、`hyde_cache_hit`、`hyde_latency_ms`、`hyde_domain`、`hyde_enabled`。
2. **Non-Thinking Internal LLM & Tag Isolation**：
   - `backend/core/llm.py::get_hyde_llm()` 复用 `_build_lightweight_non_thinking_llm(..., purpose="hyde")`，强制 `think=False`、`streaming=False`、`temperature=0.0`、`max_tokens=220`、`max_retries=0`。
   - 调用时必须传入 `config={"callbacks": [], "tags": ["internal_hyde"]}`，置于 `asyncio.wait_for(..., timeout=timeout_sec)` 之下，并在 `finally` 块中显式关闭 `http_async_client.aclose()`，杜绝事件循环资源泄漏。
   - 若响应包含残余 `<think>...</think>` 推理标签，强制正则剥离。
   - `backend/api/v1/chat_ws.py` 在 `on_chat_model_stream` 中拦截 `"internal_hyde" in event_tags`，确保即使异步回调触发也绝不会向员工端 WebSocket 推送内部 token 或污染 TTFT 指标。

---

## 5. 低延迟缓存与六域离线确定性兜底 (LRU Cache & 6-Domain Deterministic Fallback)

### 5.1 线程安全有界 LRU 缓存

- `HyDEGenerator` 内部维护 `OrderedDict` + `threading.RLock`（默认容量 `max_size=128`），缓存键为 `(normalized_query, primary_domain, sorted_domains_tuple)`。
- 命中缓存时直接返回副本并标记 `cache_hit=True`，避免重复 LLM 调用或重复计算。
- 单次调用仅由外层统一上报一次 `record_hyde_event(...)`，防止 `agenerate()` 降级调用内部确定性合成时产生重复计数。

### 5.2 全企业六域确定性 SOP 合成器

当 `llm_provider == "local_fallback"`、无可用模型端点、或 LLM 调用超时/异常/输出过短时，系统无缝切换至域自适应确定性 SOP 合成器（零外部依赖、亚毫秒级耗时），覆盖全部六大企业制度域与通用兜底：

| 业务域代码 | 对应知识库范围 | 合成 SOP 骨架与结构化词汇 |
| :--- | :--- | :--- |
| `IT` | `03_IT` | 办公硬件设备、新员工入职标准配置矩阵（含研发/UI/UX/产品/通用等岗位类别、电脑与显示器配发）、VPN/内网权限与工单 SLA |
| `PROCUREMENT` | `04_Procurement` | 采购立项、供应商准入、三方比价、竞价谈判、合同审批权限与预算红线 |
| `HR` | `01_HR` | 考勤假期（年假/病假/婚假/产假/调休）、职级双通道晋升、绩效考核、入离职交接与员工福利 |
| `FINANCE` | `02_Finance` | 差旅费报销、机票酒店住宿标准、打车餐补票据、对公付款与月度结账周期 |
| `SECURITY` | `05_Security` | 数据分级分类、涉密权限最小化、高危外发审计、终端安全与应急响应 |
| `CS` | `06_CS` | 客户服务响应 SLA、客诉分级升级、工单流转、退款赔偿与合规话术 |
| `GENERAL` | 跨部门通用制度 | 企业标准操作规程 (SOP)、审批流程、适用对象、执行标准与责任部门 |

> **设计原则**：离线合成器仅生成“正式制度结构与专业术语框架”，绝不针对某个测试用例编造具体数字或答案。

---

## 6. Markdown 切分结构修复与查询改写协同 (Splitter & QueryRewriter Synergy)

1. **`backend/rag/splitter.py`**：
   - 修复分隔符归属错误：当采用 Markdown 标题分隔符（`\n## `、`\n### `、`\n#### `）切分时，标题前缀必须保留在**它所引导的下一章节切片开头**，严禁粘附在上一切片末尾。
   - 章节面包屑继承：`split_documents()` 按顺序追踪活跃的各级标题栈（`h1 > h2 > h3 > h4`），当后续子切片（尤其是 Markdown 表格块或长段落二次切分块）自身缺少上级标题时，自动前置 `[章节路径: <active_headings>]\n` 并同步更新 `char_count = len(page_content)` 与 `section_header` / `section_path` 元数据。
2. **`backend/rag/query_rewriter.py`**：
   - 扩充 `DOMAIN_KEYWORD_WEIGHTS["IT"]` 与 `KNOWN_ENTITIES`：纳入 `"配备"`、`"配发"`、`"办公设备"`、`"设备清单"`、`"标准配置"`、`"ux工程师"`、`"ui/ux"`、`"开发机"`、`"标配"` 等入职与设备配置词项。
   - 条件句单意图防误拆护栏：对于以 `"如果/假如/假设/要是/若/当/成为/入职/作为"` 开头、且不含并列连词（`"并且/同时/以及/另外/还有"`）的单一疑问句（如 `"如果我成为UX工程师，公司会给我配备什么设备"`），禁止将逗号前的纯假设前提拆成孤立子查询。

---

## 7. 运行时配置、RBAC 与可观测性契约 (Runtime Config & Telemetry)

### 7.1 管理员热更新配置项

- `hyde_enabled`: `bool`（默认 `True`），对应 `Settings.HYDE_ENABLED`
- `hyde_llm_timeout`: `float`（默认 `2.5`，校验范围 `[0.2, 15.0]`，`allow_inf_nan=False`），对应 `Settings.HYDE_LLM_TIMEOUT`
- 仅 `RoleEnum.ADMIN` 可通过 `GET / PUT / POST reset` `/api/v1/admin/config` 操作，持久化至 `logs/runtime_config.json`，且绝不暴露敏感密钥。

### 7.2 认知遥测指标 (`GET /api/v1/admin/monitoring/overview` -> `data.telemetry.cognitive.hyde`)

```json
{
  "total_generations": 0,
  "llm_count": 0,
  "deterministic_count": 0,
  "disabled_count": 0,
  "cache_hit_count": 0,
  "cache_hit_rate_percent": 0.0,
  "fallback_count": 0,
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
  "recent_samples": [
    {
      "hyde_id": "HYD-1A2B3C4D",
      "query": "脱敏截断 <= 160 chars",
      "hyde_excerpt": "脱敏截断 <= 160 chars",
      "method": "llm | deterministic | disabled",
      "domain": "IT | PROCUREMENT | HR | FINANCE | SECURITY | CS | GENERAL",
      "cache_hit": false,
      "fallback_triggered": false,
      "latency_ms": 1.25,
      "timestamp": "2026-12-01T00:00:00+00:00"
    }
  ]
}
```

---

## 8. 全知识库自动化口语改写评估与回归门禁 (KB-Wide Automated Evaluation)

为防止“只针对单条反馈用例做局部打补丁”，本架构配套建立**全知识库六域覆盖回归门禁**：

1. **动态索引全真验证**：使用独立内存态 `QdrantClient(":memory:")` 对 `docs/sample_kb/` 全量 6 份制度文档（`01_HR` ~ `06_CS`）执行与生产完全一致的 `split_documents()` + 向量/BM25 建库，绝不污染本地持久化存储目录 `backend/data/qdrant_storage`。
2. **六域口语/假设改写矩阵（>= 18 条）**：覆盖入职设备配置、VPN 与工单 SLA、差旅报销与住宿、年假婚假与职级晋升、采购比价与审批红线、数据分级与外发审批、客诉升级与退款赔付等高频长尾改写问法，验证 Top-K 召回精确命中对应制度章节与表格。
3. **RAGAS 严格门禁**：`benchmark/eval_ragas.py --strict-gate` 强制校验 `Faithfulness >= 0.90` 与 `Context Recall >= 0.88`，确保假设文档增强召回率的同时维持零幻觉生成质量。
