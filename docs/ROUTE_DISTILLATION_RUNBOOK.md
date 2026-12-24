# 路由小分类器蒸馏、规则瘦身与难例回流运维手册

本文档记录 `Issue-0101` 建立的离线蒸馏、轻量分类头训练、规则审计瘦身、版本切换与回滚，以及 `route_hard_cases` 难例闭环的完整命令链。所有命令均使用项目虚拟环境 `backend/.venv/Scripts/python.exe` 与 `PYTHONUTF8=1`，且严禁将任何 `split == "test"` 样本引入采集、标注、训练、验证或审计流程。

---

## 1. 环境与目录约定

- **虚拟环境**：`PYTHONUTF8=1 backend/.venv/Scripts/python.exe`
- **分类头产物目录**：`backend/graph/routing/heads/<engine_slug>/<version>/`
  - `head_<version>.npz`（纯 `numpy` `float32` 权重，运行时强制 `allow_pickle=False`）
  - `head_meta.json`（含 `labels`、`embedding_engine`、`embedding_model`、`embedding_dim`、`engine_fingerprint`、`temperature`、`val_metrics`、`eligible_to_replace_knn`）
- **双引擎并存命名示例**：
  - 离线本地引擎：`local_semantic_local-semantic-ngram-v1_1024/v1/`
  - 在线向量引擎：`siliconflow_BAAI-bge-m3_1024/v1/`
- **运行时配置项**（位于 `backend/core/config.py` 与 `backend/core/runtime_config.py`）：
  - `ROUTER_HEAD_VERSION`：默认 `""`（禁用分类头，回退 kNN）；设为 `"v1"` / `"v2"` 启用对应版本；设为 `""` / `"off"` 立即回滚 kNN。
  - `ROUTER_SEMANTIC_SCORER`：`"knn"`（默认 Shadow-Safe）| `"head"` | `"blend"`。
  - `ROUTER_RULES_DISABLED`：逗号分隔可瘦身 Tier 1B 规则名（默认 `""`）。受保护路径（`input_guard`、`tier0_override`、`slash_command`、`data_source_directive`、`slot_clarification`、`approval_threshold_veto`、`approval_intent`）会被自动剥离并记录告警，永远不可禁用。
  - `ROUTER_HARD_CASE_CAPTURE_ENABLED`：默认 `True`（`TESTING=1` 未配置测试 session factory 时自动 no-op）。

---

## 2. 端到端命令链（Collect -> Label -> Train -> Audit -> Export）

### Step 1：采集脱敏语料（零 `test` 泄漏）

```powershell
$env:PYTHONUTF8 = "1"
# 离线开发/CI（跳过数据库）
backend/.venv/Scripts/python.exe scripts/route_distill/collect_utterances.py `
  --skip-db --out logs/distill/utterances.jsonl

# 生产/联调（读取 chat_messages 用户轮次 + telemetry_events 路由事件 + dev 集，不含 user_id）
backend/.venv/Scripts/python.exe scripts/route_distill/collect_utterances.py `
  --db-limit 2000 --out logs/distill/utterances.jsonl
```

说明：
- 所有文本经 `telemetry_store.redact_text()` 脱敏（手机号、身份证、邮箱、API Key / Bearer Token）。
- 自动剔除任何与 `benchmark/agent-eval-dataset.json` 中 `split == "test"` 归一化重合的样本，并对最终输出执行 `assert_no_test_leakage` 硬断言。

### Step 2：3 套提示词一致性蒸馏标注（预算可控）

```powershell
$env:PYTHONUTF8 = "1"
# 先做 dry-run 核查输入条数与防泄漏
backend/.venv/Scripts/python.exe scripts/route_distill/label_with_llm.py `
  --in logs/distill/utterances.jsonl `
  --max-llm-calls 90 --dry-run

# 正式标注（仅 3/3 完全一致的合法标签写入训练集，分歧样本进入复核队列）
backend/.venv/Scripts/python.exe scripts/route_distill/label_with_llm.py `
  --in logs/distill/utterances.jsonl `
  --train-out logs/distill/route_labeled_train.jsonl `
  --review-out logs/distill/route_review_queue.jsonl `
  --max-llm-calls 90 --timeout 5.0
```

说明：
- 复用 `get_router_llm()`（强制非思考、非流式、`callbacks=[]`、`tags=["internal_distill"]`、显式超时与 `close_if_not_pooled` 连接回收）。

### Step 3：训练纯 numpy 轻量分类头 + 温度缩放校准

```powershell
$env:PYTHONUTF8 = "1"
# 离线引擎 v1
backend/.venv/Scripts/python.exe scripts/route_distill/train_head.py `
  --embedding-provider local_semantic --version v1 --seed 42

# 在线 SiliconFlow BAAI/bge-m3 引擎 v1（需配置 SILICONFLOW_API_KEY / EMBEDDING_API_KEY）
backend/.venv/Scripts/python.exe scripts/route_distill/train_head.py `
  --embedding-provider siliconflow --version v1 --seed 42

# 增量迭代 v2（并入 3/3 共识标注集与难例回流标注集）
backend/.venv/Scripts/python.exe scripts/route_distill/train_head.py `
  --embedding-provider siliconflow --version v2 `
  --extra-jsonl logs/distill/route_labeled_train.jsonl --seed 42
```

准入门禁：
- 脚本自动从 `dev` 按标签分层切分 `val`（`--val-ratio 0.25`），并移除 `train` 与 `val` 之间的归一化重合样本。
- 在 `val` 上拟合温度参数 `T`，验证 `nll_after_temp <= nll_before_temp`。
- 仅当 `val head_macro_f1 >= knn_macro_f1` 时写入 `"eligible_to_replace_knn": true`；否则运行时拒绝替换并自动回退 kNN。

### Step 4：规则审计与建议停用清单（严格仅限 `dev`）

```powershell
$env:PYTHONUTF8 = "1"
backend/.venv/Scripts/python.exe scripts/route_distill/audit_rules.py `
  --embedding-provider local_semantic --head-version v1 --verify-drop `
  --out .harness/logs/rule_audit.json --md-out .harness/logs/rule_audit.md
```

保留策略：`precision >= 0.99` 且 `trigger_count >= 30` 标记为 `keep`；其余 24 条可瘦身规则中的候选项输出为 `ROUTER_RULES_DISABLED` 推荐 CSV，永不删除规则代码。

### Step 5：难例表导出回流（闭环）

```powershell
$env:PYTHONUTF8 = "1"
# 导出 pending 难例（再次执行脱敏校验，零 user_id）
backend/.venv/Scripts/python.exe scripts/route_distill/export_hard_cases.py `
  --status pending --out logs/distill/hard_cases_pending.jsonl

# 导出后送入下一轮 label_with_llm.py -> train_head.py --version v2
backend/.venv/Scripts/python.exe scripts/route_distill/label_with_llm.py `
  --in logs/distill/hard_cases_pending.jsonl `
  --train-out logs/distill/route_labeled_train_v2.jsonl `
  --review-out logs/distill/route_review_queue_v2.jsonl `
  --max-llm-calls 90
```

---

## 3. 离线回归评测与门禁检查

```powershell
$env:PYTHONUTF8 = "1"
# 默认离线逐字节可复现基线
backend/.venv/Scripts/python.exe benchmark/eval_agent_routing.py --split all --llm off --seed 42 --out .harness/logs/r1.json
backend/.venv/Scripts/python.exe benchmark/eval_agent_routing.py --split all --llm off --seed 42 --out .harness/logs/r2.json

# 启用分类头对比评测（local_semantic 或 siliconflow）
backend/.venv/Scripts/python.exe benchmark/eval_agent_routing.py `
  --split all --llm off --seed 42 `
  --semantic-mode active --semantic-scorer head --head-version v1 `
  --embedding-provider local_semantic --out .harness/logs/head_eval.json

backend/.venv/Scripts/python.exe scripts/agent_eval_gate.py `
  --results .harness/logs/head_eval.json --baseline benchmark/agent_baseline.json
```

---

## 4. 版本切换与秒级回滚 SOP

### 4.1 灰度启用与版本切换

1. 通过环境变量（重启生效）或运行时配置热更新（`update_runtime_config`）：
   - 切换至 `v1` 分类头：`SEMANTIC_ROUTER_ENABLED=True`、`SEMANTIC_ROUTER_SHADOW=False`、`ROUTER_SEMANTIC_SCORER="head"`（或 `"blend"`）、`ROUTER_HEAD_VERSION="v1"`。
   - 从 `v1` 切换至 `v2`：仅修改 `ROUTER_HEAD_VERSION="v2"`，运行时缓存键含 `(head_dir, version, engine_fingerprint, meta_sha256)`，无需清理历史产物。
2. 如需主动刷新内存缓存，调用 `backend.graph.routing.semantic_router.reset_semantic_router_cache()`（同步清空嵌入索引与分类头缓存）。

### 4.2 异常回滚（无需重新发版）

- **回滚至上一个稳定分类头**：将 `ROUTER_HEAD_VERSION` 从 `"v2"` 改回 `"v1"`。
- **完全回滚至 kNN 语义路由**：将 `ROUTER_HEAD_VERSION=""` 或 `ROUTER_SEMANTIC_SCORER="knn"`。
- **完全回滚至 Tier 1B 规则 + Tier 2 LLM**：将 `SEMANTIC_ROUTER_ENABLED=False`、`ROUTER_RULES_DISABLED=""`。
- **自动保护回退**：若活跃嵌入引擎/模型/维度与 `head_meta.json` 不一致，或 `eligible_to_replace_knn=False`，或 `.npz` 损坏/包含非有限值，运行时自动记录一次警告并安全回退 kNN，不中断线上对话。

### 4.3 数据库迁移回滚（`route_hard_cases`）

```powershell
# 升级至 20261224_0005
backend/.venv/Scripts/python.exe -m alembic upgrade head

# 仅回滚本表（谨慎：将删除 route_hard_cases 数据）
backend/.venv/Scripts/python.exe -m alembic downgrade 20261223_0004
```

---

## 5. 排障速查

| 现象 | 常见原因 | 处理方式 |
| :--- | :--- | :--- |
| 日志提示 `Head artifact not found` | 活跃 `EMBEDDING_PROVIDER`/`MODEL`/`DIM` 下缺少对应 `<engine_slug>/<version>` 产物 | 运行 `train_head.py --embedding-provider <provider> --version <ver>` 或回滚 `ROUTER_HEAD_VERSION=""` |
| 日志提示 `eligible_to_replace_knn=False` | 新版本在 `val` 上未超过 kNN `macro-F1` | 扩充 3/3 共识标注集与难例样本后重训；未通过门控禁止上线替换 |
| 日志提示 `Refused to disable protected rule` | `ROUTER_RULES_DISABLED` 误含受保护路径 | 从停用列表移除受保护名（系统已自动忽略，无安全风险） |
| 单元测试中 `route_hard_cases` 未写入 | `TESTING=1` 下未调用 `configure_test_persistence()` | 预期 fail-safe 隔离行为；单测如需验证落库请显式注入临时 SQLite session factory |