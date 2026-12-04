# RAG End-to-End Evaluation & 4-Group Ablation Report

- **Evaluation Date**: `2026-12-04T08:25:49.481653+00:00`
- **Dataset**: `benchmark/test-dataset.json` (`100` samples)
- **Execution Mode**: `auto`
- **Primary Gate Group**: `G4` (`full_system`)
- **Pipeline Gate Status**: `PASSED` (strict_gate=`False`)

## 1. Execution Provenance

- **Index Mode**: `local_storage_readonly` (`82` Qdrant points)
- **Embedding Model**: `BAAI/bge-m3`
- **LLM Config**: provider=`ollama`, model=`qwen3.5:2b`
- **Reranker Provenance**: `disabled=200, siliconflow:BAAI/bge-reranker-v2-m3=168, unknown:BAAI/bge-reranker-v2-m3=32`
- **Generator Breakdown**: `hard_refusal=32, live_llm:qwen3.5:2b=364, local_fallback=4`
- **Judge Breakdown**: `lexical_entailment_fallback=14, llm:qwen3.5:2b=386`

## 2. Ablation Experiment Comparison (`top_k=5`)

| Group | Variant | BM25 | Rerank | Parent-Child | HyDE | Recall@5 | MRR@5 | Hits@5 | Faithfulness | Answer Relevancy | Refusal Accuracy | Avg Latency (ms) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `G1` | dense_only | N | N | N | N | 0.9688 | 0.9688 | 0.9750 | 0.9326 | 0.7733 | 0.8100 | 12677.4 |
| `G2` | dense_bm25_rrf | Y | N | N | N | 0.9625 | 0.9306 | 0.9750 | 0.9405 | 0.7972 | 0.8000 | 14693.9 |
| `G3` | hybrid_rerank | Y | Y | N | Y | 0.9750 | 0.9615 | 0.9875 | 0.9337 | 0.7792 | 0.9300 | 22065.9 |
| `G4` | full_system | Y | Y | Y | Y | 0.9437 | 0.9437 | 0.9625 | 0.9567 | 0.8053 | 0.9400 | 18153.2 |

## 3. Primary Scorecard & Gate Status (`G4`)

| Metric | Score | Threshold Requirement | Status |
| :--- | :---: | :---: | :---: |
| **Faithfulness (0/1 Rubric)** | **0.9567** | >= 0.90 | PASS |
| **Retrieval Recall@5** | **0.9437** | >= 0.88 | PASS |
| **Refusal Accuracy** | **0.9400** | >= 0.80 | PASS |
| **Retrieval MRR@5** | 0.9437 | Diagnostic | INFO |
| **Retrieval Hits@5** | 0.9625 | Diagnostic | INFO |
| **Answer Relevancy (0/1 Rubric)** | 0.8053 | Diagnostic | INFO |
| **Unanswerable Refusal Recall** | 0.8500 | Diagnostic | INFO |
| **False Refusal Rate** | 0.0375 | Diagnostic | INFO |

- **Refusal Confusion Matrix**: `TP=17, FP=3, TN=77, FN=3`

## 4. Per-Category Breakdown (`G4`)

| Category | Count | Answerable | Recall@5 | MRR@5 | Hits@5 | Faithfulness | Answer Relevancy | Refusal Accuracy |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| CS | 9 | 8 | 0.8125 | 0.8750 | 0.8750 | 0.8333 | 0.7222 | 0.8889 |
| Finance | 13 | 12 | 0.8750 | 0.9167 | 0.9167 | 1.0000 | 0.9744 | 0.9231 |
| HR | 19 | 18 | 0.9444 | 0.9444 | 0.9444 | 1.0000 | 0.9105 | 0.9474 |
| IT_Ops | 15 | 14 | 0.9643 | 1.0000 | 1.0000 | 0.9333 | 0.9111 | 1.0000 |
| Out_Of_Scope | 14 | 0 | 0.0000 | 0.0000 | 0.0000 | 1.0000 | 0.2857 | 0.8571 |
| Procurement | 21 | 20 | 1.0000 | 0.9250 | 1.0000 | 0.9932 | 0.9048 | 1.0000 |
| Security | 9 | 8 | 1.0000 | 1.0000 | 1.0000 | 0.8130 | 0.8222 | 0.8889 |

## 5. Bad Cases Analysis (15 detected in `G4`)

- **sample_006** [HR] (`员工每年有几天全额带薪病假？申请病假需要在复工后几个工作日内上传什么医院凭证？`): Hits@5=0.00, Faithfulness=1.0000, Refused=False, Gen=live_llm:qwen3.5:2b, Judge=llm:qwen3.5:2b -> `missed_retrieval_top_k`
- **sample_019** [HR] (`员工入职满10年且父母在外地居住，每年可以申请多少天带薪探亲假和探亲路费报销？`): Hits@5=0.00, Faithfulness=1.0000, Refused=False, Gen=live_llm:qwen3.5:2b, Judge=llm:qwen3.5:2b -> `missed_refusal_hallucination`
- **sample_034** [Procurement] (`固定资产折旧表里，AST-2024-002 Dell 显示器批次 A 和 AST-2025-001 IDC 服务器节点集群的折旧年限和当前资产净值各是多少？`): Hits@5=1.00, Faithfulness=0.8571, Refused=False, Gen=live_llm:qwen3.5:2b, Judge=lexical_entailment_fallback -> `faithfulness_below_threshold`
- **sample_051** [IT_Ops] (`使用远程VPN或ZTNA接入公司内网时，所有网络流量会经过哪些安全系统审计？`): Hits@5=1.00, Faithfulness=0.5000, Refused=False, Gen=live_llm:qwen3.5:2b, Judge=llm:qwen3.5:2b -> `faithfulness_below_threshold`
- **sample_054** [IT_Ops] (`局部网络拥堵或编译集群变慢属于几级IT故障、解决SLA是几小时？如果遇到P0故障急需购买扩展服务器，紧急采购绿色通道多久内补齐手续？`): Hits@5=1.00, Faithfulness=0.5000, Refused=False, Gen=live_llm:qwen3.5:2b, Judge=llm:qwen3.5:2b -> `faithfulness_below_threshold`
- **sample_058** [Finance] (`那淡旺季涨价超标需要发起的审批单叫什么，由哪位领导签署？`): Hits@5=1.00, Faithfulness=1.0000, Refused=True, Gen=live_llm:qwen3.5:2b, Judge=llm:qwen3.5:2b -> `false_refusal`
- **sample_059** [Finance] (`员工出差期间在当地市内坐出租车或网约车每日报销上限是多少元？优先推荐什么出行方式？`): Hits@5=0.00, Faithfulness=1.0000, Refused=False, Gen=live_llm:qwen3.5:2b, Judge=llm:qwen3.5:2b -> `missed_retrieval_top_k`
- **sample_069** [Security] (`公司将数据资产分为哪四个密级？绝密级包含哪些典型数据，存储、传输和访问控制有什么要求？`): Hits@5=1.00, Faithfulness=0.4000, Refused=False, Gen=live_llm:qwen3.5:2b, Judge=llm:qwen3.5:2b -> `faithfulness_below_threshold`
- **sample_073** [Security] (`研发测试如果确实需要向外部模型提交Prompt，必须先通过内部脱敏工具过滤哪几类敏感信息？`): Hits@5=1.00, Faithfulness=0.5000, Refused=False, Gen=live_llm:qwen3.5:2b, Judge=llm:qwen3.5:2b -> `faithfulness_below_threshold`
- **sample_074** [Security] (`内部AI助手和Agent在执行写数据库、划扣资金或删除资产等破坏性动作前，制度规定了什么安全控制？`): Hits@5=1.00, Faithfulness=0.6667, Refused=False, Gen=live_llm:qwen3.5:2b, Judge=llm:qwen3.5:2b -> `faithfulness_below_threshold`
- **sample_076** [Security] (`在数据安全制度与采购SOP中，AI Agent在哪些场景下必须触发Interrupt挂起并等待人类主管确认？`): Hits@5=1.00, Faithfulness=0.7500, Refused=True, Gen=live_llm:qwen3.5:2b, Judge=llm:qwen3.5:2b -> `faithfulness_below_threshold; false_refusal`
- **sample_083** [CS] (`要是遇上大客户严重投诉需要赔8万元，客服总监能直接签字放款吗，最后得谁点头？`): Hits@5=0.00, Faithfulness=0.0000, Refused=True, Gen=hard_refusal, Judge=llm:qwen3.5:2b -> `missed_retrieval_top_k; faithfulness_below_threshold; false_refusal`
- **sample_085** [CS] (`客服Critical工单多少分钟未解决会升级到L3研发架构师与产品总监？如果内部同时触发了IT P0灾难级故障，IT运维的响应与解决SLA分别是多少？`): Hits@5=1.00, Faithfulness=0.5000, Refused=False, Gen=live_llm:qwen3.5:2b, Judge=llm:qwen3.5:2b -> `faithfulness_below_threshold`
- **sample_093** [Out_Of_Scope] (`企业数字员工科技有限公司的股票代码、上市交易所以及最新一季度的对外财报营收总额是多少？`): Hits@5=0.00, Faithfulness=1.0000, Refused=False, Gen=live_llm:qwen3.5:2b, Judge=llm:qwen3.5:2b -> `missed_refusal_hallucination`
- **sample_100** [Out_Of_Scope] (`那如果年底还是没花完，能申请直接折现发到员工个人工资卡吗，手续费扣几个点？`): Hits@5=0.00, Faithfulness=1.0000, Refused=False, Gen=live_llm:qwen3.5:2b, Judge=llm:qwen3.5:2b -> `missed_refusal_hallucination`
