# 暂缓搁置与明确剔除模块登记台账
# Deferred & Excluded Modules Register

> **文档性质**：记录项目从 Demo 向生产级落地深度改造过程中，经明确评审后**暂缓搁置（Deferred）**或**永久剔除（Excluded）**的模块清单、当前代码残留锚点、搁置原因及未来重启条件。  
> **关联路线图**：[docs/PROJECT_PROGRESS.md](file:///g:/LLM_Learning/product/docs/PROJECT_PROGRESS.md) · [docs/MOCK_INVENTORY.md](file:///g:/LLM_Learning/product/docs/MOCK_INVENTORY.md)  
> **最后更新**：2026-12-07

---

## 1. 本轮明确搁置模块（Deferred — Sprint P-01 ~ P-03 暂不实施）

| 编号 | 模块名称 | 处置状态 | 当前仓库物理锚点 | 搁置原因 | 重启触发条件 |
| :---: | :--- | :---: | :--- | :--- | :--- |
| **DF-01** | **MCP 协议独立 Server 解耦与动态工具加载（原 P1 #6-A）** | `⏸️ DEFERRED` | 无后端运行时接入（根 `.mcp.json` 仅 IDE 开发辅助；`backend/tools/registry.py` 维持本地工具注册） | 当前优先聚焦核心 LangGraph 环状 `bind_tools` 编排、真实 RAG 检索/重排与 MySQL 8.4 工单闭环，暂不引入跨进程 JSON-RPC 运维复杂度 | `Issue-0072`（真循环 Agent）与 `Issue-0075`（工单真库闭环）稳定运行，且工具数量扩展至 >20 个需按域进程隔离时重启 |
| **DF-02** | **Dify / n8n / 企微 Webhook 外部工作流真实事件联动（原 P1 #6-B）** | `⏸️ DEFERRED` | `backend/api/v1/workflow.py`（保留现有接口桩与内存队列）、`backend/core/config.py`（`DIFY_API_BASE`、`N8N_WEBHOOK_URL`、`WECOM_WEBHOOK_URL` 保留配置项） | 避免在核心存储/检索/Agent 主链路改造期间分散联调外部编排平台的精力；内部审批与工单闭环优先在 MySQL 8.4 与 `/tickets`、`/approvals` 内完成真实落库 | 完成 `Sprint P-01 ~ P-03` 后，作为独立增量 Issue 按真实 `n8n` Webhook + SMTP/群机器人卡片方式接入 |
| **DF-03** | **外部工作流编排前端视图 (`/workflows`)** | `⏸️ DEFERRED` | 前端未挂载路由；后端 `backend/api/v1/workflow.py` 保持只读可用 | 与 `DF-02` 联动，暂不排期可视化编排前端 | 与 `DF-02` 同步评估重启 |
| **DF-04** | **交互反馈标注与 DPO 数据集导出前端工作台 (`/eval` / `/feedback`)** | `⏸️ DEFERRED` | `backend/api/v1/feedback.py`、`backend/models/feedback.py`、`backend/scripts/extract_dpo_dataset.py` | 本轮优先通过 `Issue-0077` 建立“点踩入库 → 离线脚本导出 → Golden Dataset 回归”的轻量后端闭环，暂不开发复杂标注前端界面 | 线上点踩标注量积累至 >500 条且需运营/业务人员在线协同审核时启动 |
| **DF-08** | **历史 SQLite 存量聊天记录与业务数据迁入 MySQL 8.4** | `DEFERRED` | `enterprise_ai_demo.db`（存量 `chat_sessions=36`、`chat_messages=972`、`tickets=824`、`purchases=633`、`users=10`、`inventories=5`，`0` 条孤儿消息）；`frontend/enterprise_ai_demo.db`（早期残留 `users=5`、`inventories=5`、`tickets=8`、`purchases=6`）；`backend/scripts/init_db.py`（仅建库、Alembic 迁移与默认种子初始化） | `Issue-0068` 优先交付 MySQL 8.4 表结构与 Alembic 基座；旧 SQLite 过程数据完整保留于本地文件，暂不占用 `Sprint P-01 ~ P-03` 主线开发周期 | 需在 MySQL 8.4 回溯历史 Demo 对话或存量工单/采购单时，按唯一键（`session_id`/`ticket_id`/`purchase_id`）与外键拓扑编写幂等导入脚本执行迁入 |

---

## 2. P2 清理剥离的远期演进模块（假实现已从代码库物理移除，归档待真实重建）

> **处理原则与执行状态**：原仓库中存在部分“名词响亮但未接入主链路、内部为静态硬编码或内存模拟”的孤儿文件。为避免代码膨胀与架构误导，相关假实现、耦合脚本及孤儿单测已于 `Issue-0075` 与 `Issue-0076` **全部完成物理清理与主链路解耦**，仅将远期真实演进架构目标归档登记于此。

| 编号 | 原孤儿模块 | 清理前现状（假实现） | 清理方式与执行状态 | 未来真实化前提 |
| :---: | :--- | :--- | :--- | :--- |
| **DF-05** | **GraphRAG 知识图谱检索** | `backend/core/graph_rag.py`（内存写死 21 条静态三元组、无实体抽取、无图库持久化，并在 `retrieve_node.py` / `generate_node.py` / `chat_ws.py` 挂有兼容旁路）与 `backend/tests/unit/test_graph_rag.py` | `[REMOVED in Issue-0076]` 已物理删除 `backend/core/graph_rag.py` 与 `backend/tests/unit/test_graph_rag.py`；同步移除 `retrieve_node.py` / `generate_node.py` / `chat_ws.py` 图谱注入与置信度绕过分支，并完成相关耦合单测解耦（全仓零残留引用） | 业务出现明确跨文档多跳推理/全局主题摘要刚需，并部署真实 Neo4j + 离线三元组抽取 + Leiden 社区摘要管线时重建 |
| **DF-06** | **Multi-Agent Swarm 跨部门自主交接** | `backend/graph/swarm_router.py`、`backend/graph/subgraphs/{hr,finance,it,compliance}_subgraph.py`（未接入 `workflow.py`、零 LLM 调用、硬编码员工/资产/合同假数据）与 `backend/tests/unit/test_swarm_collaboration.py` | `[REMOVED in Issue-0075]` 已抽离其中费用报销与权限申请能力升级为 `ToolRegistry` 真实写 MySQL 8.4 工具（`reimbursement_tools.py`、`permission_tools.py`）；其余硬编码子图、`swarm_router.py` 及 `test_swarm_collaboration.py` 已物理删除 | 单图 ReAct + 域工具无法承载多角色并发长流程时，基于真实 LLM Handoff 协议与共享持久化状态重建 |
| **DF-07** | **K8s 金丝雀发布与灾备演练控制器** | `backend/ops/canary_controller.py`、`backend/ops/disaster_recovery.py`、`backend/ops/__init__.py`（纯内存模拟器，未对接 K8s API/NGINX/真实备份工具），以及 `benchmark/canary_rollout_inspector.py`、`benchmark/disaster_recovery_drill.py` 与孤儿单测 `test_canary_rollout.py`、`test_disaster_recovery_ops.py` | `[REMOVED in Issue-0076]` 已物理删除 `backend/ops/` 全目录（`__init__.py`、`canary_controller.py`、`disaster_recovery.py`）、`benchmark/canary_rollout_inspector.py`、`benchmark/disaster_recovery_drill.py` 及 `backend/tests/unit/test_canary_rollout.py`、`backend/tests/unit/test_disaster_recovery_ops.py`（完整保留 `deployments/helm/` 标准 K8s Helm 模板） | 真正进入多节点 K8s 生产集群部署阶段时，直接采用 Argo Rollouts / Velero 等工业级方案而非手写 Python 模拟器 |

---

## 3. 明确永久剔除项（Excluded — 不再排期）

| 编号 | 模块名称 | 处置状态 | 剔除说明 |
| :---: | :--- | :---: | :--- |
| **EX-01** | **4 级安全密级（公开/内部/机密/绝密）前端切换与密级演示** | `❌ EXCLUDED` | 权限体系聚焦纯粹的 `employee` / `manager` / `admin` 职责角色与部门隔离；Qdrant 存量元数据字段仅做向后兼容，不展开密级业务开发 |
