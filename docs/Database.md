# Enterprise AI Digital Assistant - Database Schema Design
> 企业级 AI 数字员工平台数据库设计说明书 (V2.0 · MySQL 8.4 + Alembic 基线)

---

## 1. 数据库总体设计

企业数字员工平台采用 **关系型数据库 (MySQL 8.4)** 与 **向量数据库 (Qdrant)** 双引擎架构（配合 Redis 作为异步任务队列与状态缓存）：
- **MySQL 8.4 (`InnoDB` / `utf8mb4_unicode_ci`)**：作为唯一结构化关系存储底座（`enterprise_ai` 库），承载 15 张核心 SQLAlchemy 2.0 ORM 表（8 张业务表：`users`、`inventories`、`chat_sessions`、`tickets`、`purchases`、`approvals`、`chat_messages`、`feedback_records`；3 张 LangGraph 持久化 Checkpointer 状态表：`lg_checkpoints`、`lg_checkpoint_blobs`、`lg_checkpoint_writes`；4 张监控遥测、追踪、知识任务与路由难例持久化表：`telemetry_events`、`trace_records`、`knowledge_task_records`、`route_hard_cases`）及 Alembic 版本控制表 `alembic_version`（共 16 张物理表）。
- **Redis（可选 L1 热缓存与异步队列）**：除 Celery 异步任务队列外，`Issue-0073` 起为 `SQLAlchemyCheckpointSaver` 提供可选的 L1 检查点热缓存（由 `CHECKPOINT_REDIS_CACHE_ENABLED` 与 `CHECKPOINT_REDIS_TTL_SECONDS` 控制，Redis 异常或离线时自动非致命降级至 MySQL L2 存储）。
- **Qdrant (`enterprise_knowledge`)**：负责企业知识库文档切片的 1024 维稠密向量（Embedding）及元数据 Payload 的本地持久化检索与过滤。

---

## 2. 运行时路由、测试隔离与 Alembic 迁移架构

### 2.1 运行时数据库路由与显式测试隔离 (`backend/core/config.py`, `backend/db/session.py`)
自 `Issue-0068` 起，已移除冗余孤儿模块 `backend/core/database.py`，并**彻底取消非测试环境下连接 MySQL 失败时静默回退 `sqlite:///./enterprise_ai_demo.db` 的兜底行为**：
1. **生产 / 开发运行时 (`TESTING=False`)**：
   - `Settings.SQLALCHEMY_DATABASE_URI` 使用 `urllib.parse.quote_plus` 对 `MYSQL_USER`、`MYSQL_PASSWORD` 进行 URL 编码，默认构造 `mysql+pymysql://<user>:<pwd>@<MYSQL_SERVER>:<MYSQL_PORT>/<MYSQL_DB>?charset=utf8mb4`（默认库名 `enterprise_ai`，可通过 `DATABASE_URL` 显式覆写）。
   - `create_db_engine()` 对 MySQL 惰性创建连接池（`pool_pre_ping=True`、`pool_size=10`、`max_overflow=20`、`pool_recycle=3600`），不在模块导入阶段强制握手建连；若 MySQL 服务不可达或凭据错误，`verify_mysql_connection()` 显式抛出异常，`check_mysql_health()` 返回 `False`（绝不静默回退 SQLite）。
2. **测试隔离模式 (`TESTING=True` / `PYTEST_CURRENT_TEST`)**：
   - `backend/tests/conftest.py` 在 pytest 导入业务模块前默认注入 `TESTING=1`（可通过 `RUN_LIVE_MYSQL_TESTS=1` 显式放行实时 MySQL 联调测试）。
   - `resolve_database_uri()` 在 `is_testing_mode()` 为真时解析 `TEST_DATABASE_URL` 或 `"sqlite:///:memory:"`，配合 `StaticPool` 与 `check_same_thread=False` 执行 `Base.metadata.create_all(bind=eng)`，确保单元测试零污染本地 MySQL 实例且不生成残留 `.db` 文件。
   - `Issue-0073` 在 `backend/db/session.py` 新增 `get_static_pool_lock()` 与 `session_scope()`：针对 `TESTING=1` 下多个 `asyncio.to_thread` 协程并发读写单连接 SQLite `:memory:` `StaticPool` 的场景串行化连接访问（对生产 MySQL `QueuePool` 为零开销空操作）。

### 2.2 Alembic 标准迁移架构（替代 `ensure_schema_columns()`）
历史版本 `backend/db/session.py` 中的手写 DDL 白名单补丁 `_SCHEMA_COLUMN_MIGRATIONS` 与 `ensure_schema_columns()` 已正式退役，所有表结构演进均由 **Alembic** 统一接管：
- **根目录配置**：`alembic.ini`（`script_location = backend/migrations`、`prepend_sys_path = .`、`path_separator = os`，不硬编码任何明文数据库密码）。
- **迁移环境 (`backend/migrations/env.py`)**：加载 `backend.models` 注册全部 15 张 ORM 表至 `Base.metadata`，通过 `_get_migration_url()` 读取显式 `sqlalchemy.url` 或 `settings.SQLALCHEMY_DATABASE_URI` 并直传 `create_engine`（规避 `ConfigParser` 对 URL 编码 `%` 的插值解析异常），开启 `compare_type=True`、`compare_server_default=True` 与 SQLite `render_as_batch=True`。
- **基线版本 (`backend/migrations/versions/20261203_0001_initial_mysql_baseline.py`)**：
  - `upgrade()` 按严格父表到子表拓扑顺序创建 8 张 `InnoDB / utf8mb4_unicode_ci` 业务表与外键、复合索引：`users`, `inventories`, `chat_sessions` -> `tickets` -> `purchases` -> `approvals`, `chat_messages`, `feedback_records`。
  - `downgrade()` 按严格子表到父表逆序删除表对象（`feedback_records` -> `chat_messages` -> `approvals` -> `purchases` -> `tickets` -> `chat_sessions` -> `inventories` -> `users`），防止 MySQL 8.4 InnoDB 触发外键引用约束报错（`ERROR 3730`）。
- **Checkpointer 增量迁移 (`backend/migrations/versions/20261206_0002_add_langgraph_checkpointer_tables.py`)**：
  - `down_revision = "20261203_0001"`，为 `Issue-0073` 持久化状态机创建 `lg_checkpoints`、`lg_checkpoint_blobs`、`lg_checkpoint_writes` 三张 `InnoDB / utf8mb4_unicode_ci` 表（二进制字段使用 `LONGBLOB` 变体，复合主键与索引总宽 `<= 1544` 字节，远低于 `3072` 字节限制），并在 `downgrade()` 按逆序完整清理索引与表。
- **用户认证列增量迁移 (`backend/migrations/versions/20261206_0003_add_user_auth_columns.py`)**：
  - `down_revision = "20261206_0002"`，为 `Issue-0075` 用户目录与认证去 Mock 在 `users` 表增量添加 5 个可空认证/RBAC 列（`username`、`hashed_password`、`role`、`role_label`、`department_code`）及唯一索引 `ix_users_username`（兼容 `batch_alter_table` 与 MySQL 8.4 DDL），并在 `downgrade()` 逆序移除索引与列。
- **监控遥测与知识任务持久化迁移 (`backend/migrations/versions/20261223_0004_add_telemetry_persistence_tables.py`)**：
  - `down_revision = "20261206_0003"`，为 `Issue-0098` 创建 `telemetry_events`、`trace_records` 与 `knowledge_task_records` 三张 `InnoDB / utf8mb4_unicode_ci` 持久化表及其唯一/复合时间索引（所有索引均 `<= 1020` 字节，远低于 `3072` 字节上限），并在 `downgrade()` 按逆序清理索引与表。
- **路由难例回流持久化迁移 (`backend/migrations/versions/20261224_0005_add_route_hard_cases_table.py`, `head`)**：
  - `down_revision = "20261223_0004"`，为 `Issue-0101` 创建 `route_hard_cases` 表（`InnoDB / utf8mb4_unicode_ci`，11 列，零 `user_id`，无硬外键）及 3 个复合索引（`ix_route_hard_cases_status_created`、`ix_route_hard_cases_signal_created`、`ix_route_hard_cases_session_msg`，均远低于 `3072` 字节上限），并在 `downgrade()` 按逆序清理索引与表。
- **幂等建库与初始化 CLI (`backend/scripts/init_db.py`)**：
  - 自动执行 `CREATE DATABASE IF NOT EXISTS <MYSQL_DB> CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci` -> `alembic upgrade head` -> `verify_mysql_connection()` -> `seed_initial_data(db)`（幂等写入 10 名默认员工——含 9 个带 `username`/`hashed_password` 的演示账号与 1 个目录专属员工 `EMP-1003`——以及 5 类 IT 资产库存）-> 可选 `--verify` 全业务表增删改查与外键关联冒烟校验。

---

## 3. 关系型数据库 (MySQL 8.4) 15 表结构规范

### 3.1 物理实体关系图 (ER Diagram)

```mermaid
erDiagram
    users ||--o{ tickets : "applicant_employee_id (SET NULL)"
    inventories ||--o{ purchases : "item_id (SET NULL)"
    tickets ||--o{ purchases : "ticket_id (SET NULL)"
    tickets ||--o{ approvals : "ticket_id (SET NULL)"
    purchases ||--o{ approvals : "purchase_id (SET NULL)"
    chat_sessions ||--o{ chat_messages : "session_id (CASCADE)"
    chat_sessions ||--o{ feedback_records : "session_id (SET NULL)"

    users {
        int id PK
        varchar employee_id UK
        varchar name
        varchar department
        varchar title
        varchar rank
        varchar email
        varchar status
        varchar join_date
        varchar username UK
        varchar hashed_password
        varchar role
        varchar role_label
        varchar department_code
    }

    inventories {
        int id PK
        varchar item_id UK
        varchar item_name
        varchar spec
        float unit_price
        int stock
        varchar department
        varchar status
    }

    chat_sessions {
        int id PK
        varchar session_id UK
        varchar user_id
        varchar title
        boolean is_deleted
        datetime created_at
        datetime updated_at
    }

    chat_messages {
        int id PK
        varchar session_id FK
        varchar role
        text content
        text sources
        text thought
        float duration_seconds
        text thought_steps
        datetime created_at
    }

    tickets {
        int id PK
        varchar ticket_id UK
        varchar title
        text description
        varchar ticket_type
        boolean requires_approval
        varchar priority
        varchar department
        varchar status
        varchar applicant_employee_id FK
        varchar applicant_username
        datetime created_at
        datetime updated_at
    }

    purchases {
        int id PK
        varchar purchase_id UK
        varchar item_id FK
        varchar ticket_id FK
        varchar applicant_username
        varchar item_name
        int quantity
        float unit_price
        float total_price
        varchar department
        varchar approval_status
        datetime created_at
    }

    approvals {
        int id PK
        varchar approval_id UK
        varchar thread_id
        varchar purchase_id FK
        varchar ticket_id FK
        varchar item_name
        int quantity
        float unit_price
        float total_price
        varchar department
        varchar status
        varchar applicant_username
        datetime created_at
        datetime updated_at
    }

    feedback_records {
        int id PK
        varchar session_id FK
        varchar thread_id
        varchar message_id
        int score
        text user_correction
        json context_snapshot
        datetime created_at
    }

    lg_checkpoints {
        varchar thread_id PK
        varchar checkpoint_ns PK
        varchar checkpoint_id PK
        varchar parent_checkpoint_id
        varchar type
        longblob checkpoint
        longblob metadata
        datetime created_at
    }

    lg_checkpoint_blobs {
        varchar thread_id PK
        varchar checkpoint_ns PK
        varchar channel PK
        varchar version PK
        varchar type
        longblob blob
    }

    lg_checkpoint_writes {
        varchar thread_id PK
        varchar checkpoint_ns PK
        varchar checkpoint_id PK
        varchar task_id PK
        int idx PK
        varchar channel
        varchar type
        longblob blob
        varchar task_path
    }

    telemetry_events {
        int id PK
        varchar event_uid UK
        varchar category
        varchar name
        varchar status
        varchar trace_id
        varchar session_id
        float metric_value
        float latency_ms
        varchar summary
        text payload_json
        varchar source
        datetime occurred_at
    }

    trace_records {
        int id PK
        varchar trace_id UK
        varchar session_id
        varchar thread_id
        varchar message_id
        varchar intent
        float total_latency_ms
        float top_rerank_score
        int input_tokens
        int output_tokens
        int cached_tokens
        boolean cache_hit
        int node_count
        float faithfulness_score
        boolean faithfulness_alert
        varchar source
        datetime occurred_at
    }

    knowledge_task_records {
        int id PK
        varchar task_id UK
        varchar task_type
        varchar filename
        varchar filepath
        int size_bytes
        varchar category
        varchar execution_mode
        varchar fallback_reason
        varchar uploader
        varchar status
        varchar stage
        varchar stage_label
        int progress_current
        varchar message
        text result_json
        text error
        varchar failed_stage
        datetime created_at
        datetime updated_at
    }

    route_hard_cases {
        int id PK
        varchar session_id
        varchar message_id
        text query_redacted
        varchar predicted_label
        varchar predicted_method
        float confidence
        varchar signal_type
        datetime created_at
        varchar labeled_label
        varchar status
    }
```

> **外键兼容性契约**：
> - `tickets.applicant_employee_id`、`purchases.item_id`、`purchases.ticket_id`、`approvals.purchase_id`、`approvals.ticket_id`、`feedback_records.session_id` 均为 `nullable=True` 且 `ondelete="SET NULL"`，兼容先产生 LangGraph `interrupt()` 审批单再回填采购单、以及独立创建测试单据等调用路径；
> - `chat_messages.session_id` 为 `nullable=False` 且 `ondelete="CASCADE"`，配合 `ChatSession.messages` (`cascade="all, delete-orphan", passive_deletes=True`) 实现会话删除级联清理；
> - 所有业务表组合索引字段总长度在 MySQL 8.4 `InnoDB / utf8mb4` 下均不超过 `600` 字节，新增 Checkpointer 表复合主键/索引总长度均不超过 `1544` 字节（均远低于 `3072` 字节单索引上限）。

---

### 3.2 数据表结构清单 (15 张 ORM 表)

#### 3.2.1 员工目录与认证表 (`users` · 14 列)
对应 `backend/models/user.py` (`User`)，存储企业员工档案、RBAC 认证凭据与种子目录（默认 10 条记录：9 个可登录演示账号 + `EMP-1003` 目录专属员工）。

| 字段名 | 数据类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `INT` | PRIMARY KEY, AUTO_INCREMENT, INDEX | - | 内部自增主键 |
| `employee_id` | `VARCHAR(50)` | UNIQUE, INDEX, NOT NULL | - | 员工唯一工号（如 `EMP-1001`） |
| `name` | `VARCHAR(100)` | INDEX, NOT NULL | - | 员工姓名 |
| `department` | `VARCHAR(100)` | INDEX, NOT NULL | - | 所属部门 |
| `title` | `VARCHAR(100)` | NOT NULL | - | 岗位名称 |
| `rank` | `VARCHAR(20)` | NOT NULL | - | 职级（如 `P6`, `M2`） |
| `email` | `VARCHAR(100)` | INDEX (`ix_users_email`), NOT NULL | - | 企业邮箱 |
| `status` | `VARCHAR(20)` | NOT NULL | `'Active'` | 在职状态 |
| `join_date` | `VARCHAR(20)` | NULL | `NULL` | 入职日期 |
| `username` | `VARCHAR(64)` | UNIQUE (`ix_users_username`), INDEX, NULL | `NULL` | 登录账号名（目录专属员工为 `NULL`，不可登录） |
| `hashed_password` | `VARCHAR(255)` | NULL | `NULL` | Bcrypt 密码哈希（严禁序列化回传） |
| `role` | `VARCHAR(30)` | NULL | `'employee'` | RBAC 角色（`employee` / `manager` / `admin`） |
| `role_label` | `VARCHAR(64)` | NULL | `NULL` | 角色中文展示标签 |
| `department_code` | `VARCHAR(50)` | NULL | `NULL` | 规范部门代码（`IT`/`HR`/`PROCUREMENT`/`FINANCE`/`SECURITY`/`CS`/`RD`） |

- **索引**：`ix_users_id`、`ix_users_employee_id` (UNIQUE)、`ix_users_username` (UNIQUE)、`ix_users_name`、`ix_users_department`、`ix_users_department_status` (`department`, `status`)、`ix_users_email` (`email`)。

---

#### 3.2.2 资产库存表 (`inventories` · 8 列)
对应 `backend/models/inventory.py` (`Inventory`)，存储 IT 资产与办公设备库存台账。

| 字段名 | 数据类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `INT` | PRIMARY KEY, AUTO_INCREMENT, INDEX | - | 内部自增主键 |
| `item_id` | `VARCHAR(50)` | UNIQUE, INDEX, NOT NULL | - | 物料唯一编码（如 `DEV-001`） |
| `item_name` | `VARCHAR(100)` | INDEX, NOT NULL | - | 物料名称 |
| `spec` | `VARCHAR(200)` | NOT NULL | - | 规格型号说明 |
| `unit_price` | `FLOAT` | NOT NULL | - | 标准参考单价 |
| `stock` | `INT` | NOT NULL | - | 当前可用库存数量 |
| `department` | `VARCHAR(100)` | INDEX, NOT NULL | - | 归口管理部门 |
| `status` | `VARCHAR(50)` | NOT NULL | `'In Stock'` | 库存状态 |

- **索引**：`ix_inventories_id`、`ix_inventories_item_id` (UNIQUE)、`ix_inventories_item_name`、`ix_inventories_department`、`ix_inventories_department_status` (`department`, `status`)、`ix_inventories_item_name_status` (`item_name`, `status`)。

---

#### 3.2.3 会话主表 (`chat_sessions` · 7 列)
对应 `backend/models/chat.py` (`ChatSession`)，管理用户多轮对话会话。

| 字段名 | 数据类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `INT` | PRIMARY KEY, AUTO_INCREMENT, INDEX | - | 内部自增主键 |
| `session_id` | `VARCHAR(64)` | UNIQUE, INDEX, NOT NULL | - | 全局唯一会话 ID |
| `user_id` | `VARCHAR(64)` | INDEX, NOT NULL | `'u_ws_default'` | 归属用户账号标识 |
| `title` | `VARCHAR(200)` | NOT NULL | `'新对话'` | 会话标题 |
| `is_deleted` | `BOOLEAN` | NOT NULL | `0` (`False`) | 软删除标志 |
| `created_at` | `DATETIME` | NOT NULL | `datetime.utcnow` | 创建时间 |
| `updated_at` | `DATETIME` | NOT NULL | `datetime.utcnow` | 最近活跃时间 |

- **索引**：`ix_chat_sessions_id`、`ix_chat_sessions_session_id` (UNIQUE)、`ix_chat_sessions_user_id`、`ix_chat_sessions_user_deleted_updated` (`user_id`, `is_deleted`, `updated_at`)。

---

#### 3.2.4 会话消息明细表 (`chat_messages` · 9 列)
对应 `backend/models/chat.py` (`ChatMessage`)，持久化对话消息、检索来源及 `ThoughtLine` 深度思考链。

| 字段名 | 数据类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `INT` | PRIMARY KEY, AUTO_INCREMENT, INDEX | - | 消息自增主键 |
| `session_id` | `VARCHAR(64)` | FK (`chat_sessions.session_id`, `ON DELETE CASCADE`), INDEX, NOT NULL | - | 关联会话 ID (`fk_chat_messages_session_id`) |
| `role` | `VARCHAR(20)` | NOT NULL | - | 角色：`user`, `assistant`, `system`, `tool` |
| `content` | `TEXT` | NOT NULL | - | 消息正文内容 |
| `sources` | `TEXT` | NULL | `NULL` | JSON 序列化引用来源元数据 |
| `thought` | `TEXT` | NULL | `NULL` | 完整深度思考文本 |
| `duration_seconds` | `FLOAT` | NULL | `NULL` | 思考总耗时（秒） |
| `thought_steps` | `TEXT` | NULL | `NULL` | JSON 序列化 `ThoughtLine` 步骤数组 |
| `created_at` | `DATETIME` | NOT NULL | `datetime.utcnow` | 产生时间 |

- **索引**：`ix_chat_messages_id`、`ix_chat_messages_session_id`、`ix_chat_messages_session_created` (`session_id`, `created_at`)。

---

#### 3.2.5 企业闭环服务工单表 (`tickets` · 29 列)
对应 `backend/models/ticket.py` (`Ticket`)，承载多部门闭环工单与 SLA 审计轨迹。

| 字段名 | 数据类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `INT` | PRIMARY KEY, AUTO_INCREMENT, INDEX | - | 内部自增主键 |
| `ticket_id` | `VARCHAR(50)` | UNIQUE, INDEX, NOT NULL | - | 工单业务编号 (`TICK-YYYYMMDD-NNNN`) |
| `title` | `VARCHAR(200)` | NOT NULL | - | 工单标题 |
| `description` | `TEXT` | NOT NULL | - | 工单详细描述 |
| `ticket_type` | `VARCHAR(50)` | NOT NULL | `'GENERAL'` | 类型（10 类）：`ASSET_LOAN`, `REPAIR`, `HR_SERVICE`, `LEAVE_REQUEST` (`Issue-0091`), `ATTENDANCE_CORRECTION` (`Issue-0091`), `FINANCE_REQUEST`, `SECURITY_REVIEW`, `CS_SUPPORT`, `PROCUREMENT_SERVICE`, `GENERAL`（`VARCHAR(50)` 直接容纳，无需 DDL/Alembic 变更） |
| `requires_approval` | `BOOLEAN` | NOT NULL | `0` (`False`) | 是否需要主管审批前置流转 |
| `priority` | `VARCHAR(20)` | NOT NULL | `'P3'` | 优先级：`P0` ~ `P4` |
| `department` | `VARCHAR(50)` | NOT NULL | `'IT'` | 规范受理部门代码：`IT`, `HR`, `PROCUREMENT`, `FINANCE`, `SECURITY`, `CS` |
| `status` | `VARCHAR(30)` | NOT NULL | `'OPEN'` | 状态：`PENDING_APPROVAL`, `OPEN`, `APPROVED`, `REJECTED`, `IN_PROGRESS`, `RESOLVED`, `CLOSED`, `REOPENED`, `CANCELLED` |
| `applicant_employee_id` | `VARCHAR(50)` | FK (`users.employee_id`, `ON DELETE SET NULL`), INDEX, NULL | `NULL` | 申请人员工工号 (`fk_tickets_applicant_employee_id`) |
| `applicant_username` | `VARCHAR(64)` | INDEX, NULL | `NULL` | 申请人账号（归属与 RBAC 隔离键） |
| `applicant_name` | `VARCHAR(100)` | NULL | `NULL` | 申请人显示姓名 |
| `applicant_department` | `VARCHAR(100)` | NULL | `NULL` | 申请人所属部门 |
| `assignee_username` | `VARCHAR(64)` | NULL | `NULL` | 当前受理人账号 |
| `assignee_name` | `VARCHAR(100)` | NULL | `NULL` | 当前受理人姓名 |
| `reviewer_username` | `VARCHAR(64)` | NULL | `NULL` | 主管审批人账号 |
| `reviewer_name` | `VARCHAR(100)` | NULL | `NULL` | 主管审批人姓名 |
| `review_comment` | `TEXT` | NULL | `NULL` | 主管审批/驳回批注 |
| `resolution_note` | `TEXT` | NULL | `NULL` | 解决说明 / 处置备注 |
| `workflow_logs` | `TEXT` | NULL | `NULL` | JSON 数组格式全生命周期审计轨迹 |
| `response_sla` | `VARCHAR(50)` | NULL | `NULL` | 响应 SLA 目标 |
| `resolution_sla` | `VARCHAR(50)` | NULL | `NULL` | 解决 SLA 目标 |
| `action_taken` | `VARCHAR(200)` | NULL | `NULL` | SLA 处置队列动作说明 |
| `approved_at` | `DATETIME` | NULL | `NULL` | 主管审批通过时间戳 |
| `started_at` | `DATETIME` | NULL | `NULL` | 开始受理时间戳 |
| `resolved_at` | `DATETIME` | NULL | `NULL` | 标记已解决时间戳 |
| `closed_at` | `DATETIME` | NULL | `NULL` | 确认关闭时间戳 |
| `created_at` | `DATETIME` | NOT NULL | `datetime.utcnow` | 创建时间 |
| `updated_at` | `DATETIME` | NULL | `datetime.utcnow` | 最近更新时间 |

- **索引**：`ix_tickets_id`、`ix_tickets_ticket_id` (UNIQUE)、`ix_tickets_applicant_employee_id`、`ix_tickets_applicant_username`、`ix_tickets_department_status` (`department`, `status`)、`ix_tickets_applicant_status` (`applicant_username`, `status`)、`ix_tickets_priority_status_created` (`priority`, `status`, `created_at`)、`ix_tickets_created_at` (`created_at`)。

---

#### 3.2.6 采购订单表 (`purchases` · 15 列)
对应 `backend/models/purchase.py` (`Purchase`)，记录采购申请单据及与库存/工单的关联。

| 字段名 | 数据类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `INT` | PRIMARY KEY, AUTO_INCREMENT, INDEX | - | 内部自增主键 |
| `purchase_id` | `VARCHAR(50)` | UNIQUE, INDEX, NOT NULL | - | 采购单唯一编号 (`PO-*`) |
| `item_id` | `VARCHAR(50)` | FK (`inventories.item_id`, `ON DELETE SET NULL`), INDEX, NULL | `NULL` | 关联物料编码 (`fk_purchases_item_id`) |
| `ticket_id` | `VARCHAR(50)` | FK (`tickets.ticket_id`, `ON DELETE SET NULL`), INDEX, NULL | `NULL` | 关联工单编号 (`fk_purchases_ticket_id`) |
| `applicant_username` | `VARCHAR(64)` | INDEX, NULL | `NULL` | 申请人账号 |
| `item_name` | `VARCHAR(100)` | NOT NULL | - | 采购物料名称 |
| `quantity` | `INT` | NOT NULL | - | 采购数量 |
| `unit_price` | `FLOAT` | NOT NULL | - | 采购单价 |
| `total_price` | `FLOAT` | NOT NULL | - | 采购总价 |
| `department` | `VARCHAR(100)` | NOT NULL | - | 归口部门 |
| `reason` | `VARCHAR(200)` | NULL | `NULL` | 采购事由 |
| `approval_status` | `VARCHAR(50)` | NOT NULL | - | 审批结果状态 |
| `approval_node` | `VARCHAR(100)` | NULL | `NULL` | 审批节点名称 |
| `action_note` | `VARCHAR(200)` | NULL | `NULL` | 处置说明 |
| `created_at` | `DATETIME` | NOT NULL | `datetime.utcnow` | 创建时间 |

- **索引**：`ix_purchases_id`、`ix_purchases_purchase_id` (UNIQUE)、`ix_purchases_item_id`、`ix_purchases_ticket_id`、`ix_purchases_applicant_username`、`ix_purchases_department_status` (`department`, `approval_status`)、`ix_purchases_applicant_status` (`applicant_username`, `approval_status`)、`ix_purchases_created_at` (`created_at`)。

---

#### 3.2.7 审批决策流水表 (`approvals` · 19 列)
对应 `backend/models/approval.py` (`Approval`)，记录大额采购等敏感操作的 HITL 中断审批流水。

| 字段名 | 数据类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `INT` | PRIMARY KEY, AUTO_INCREMENT, INDEX | - | 内部自增主键 |
| `approval_id` | `VARCHAR(50)` | UNIQUE, INDEX, NOT NULL | - | 审批单唯一编号 (`APP-*`) |
| `thread_id` | `VARCHAR(100)` | INDEX, NOT NULL | - | LangGraph 中途唤醒 Thread ID |
| `purchase_id` | `VARCHAR(50)` | FK (`purchases.purchase_id`, `ON DELETE SET NULL`), INDEX, NULL | `NULL` | 关联采购单号 (`fk_approvals_purchase_id`) |
| `ticket_id` | `VARCHAR(50)` | FK (`tickets.ticket_id`, `ON DELETE SET NULL`), INDEX, NULL | `NULL` | 关联工单编号 (`fk_approvals_ticket_id`) |
| `item_name` | `VARCHAR(100)` | NOT NULL | - | 采购物料名称 |
| `quantity` | `INT` | NOT NULL | - | 采购数量 |
| `unit_price` | `FLOAT` | NOT NULL | - | 单价 |
| `total_price` | `FLOAT` | NOT NULL | - | 总价 |
| `department` | `VARCHAR(100)` | NOT NULL | - | 归口部门 |
| `reason` | `VARCHAR(200)` | NULL | `NULL` | 申请事由 |
| `status` | `VARCHAR(50)` | NOT NULL | `'PENDING'` | 状态：`PENDING`, `APPROVED`, `REJECTED`, `FAILED` |
| `applicant_username` | `VARCHAR(64)` | INDEX, NULL | `NULL` | 申请人账号（支撑 `/api/v1/approval/mine`） |
| `applicant_name` | `VARCHAR(100)` | NULL | `NULL` | 申请人姓名 |
| `approver_username` | `VARCHAR(64)` | NULL | `NULL` | 审批主管账号 |
| `approver_name` | `VARCHAR(100)` | NULL | `NULL` | 审批主管姓名 |
| `comment` | `VARCHAR(500)` | NULL | `NULL` | 主管审批批注 / 驳回原因 |
| `created_at` | `DATETIME` | NOT NULL | `datetime.utcnow` | 发起时间 |
| `updated_at` | `DATETIME` | NULL | `datetime.utcnow` | 审批处理时间 |

- **索引**：`ix_approvals_id`、`ix_approvals_approval_id` (UNIQUE)、`ix_approvals_thread_id`、`ix_approvals_purchase_id`、`ix_approvals_ticket_id`、`ix_approvals_applicant_username`、`ix_approvals_department_status` (`department`, `status`)、`ix_approvals_applicant_status` (`applicant_username`, `status`)、`ix_approvals_status_created_at` (`status`, `created_at`)。

---

#### 3.2.8 人类反馈与 DPO 评测样本表 (`feedback_records` · 8 列)
对应 `backend/models/feedback.py` (`FeedbackRecord`)，记录用户点赞/点踩评分与纠正上下文快照。

| 字段名 | 数据类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `INT` | PRIMARY KEY, AUTO_INCREMENT | - | 自增主键 |
| `session_id` | `VARCHAR(64)` | FK (`chat_sessions.session_id`, `ON DELETE SET NULL`), INDEX, NULL | `NULL` | 关联会话 ID (`fk_feedback_records_session_id`) |
| `thread_id` | `VARCHAR(128)` | INDEX, NOT NULL | - | 对话 Thread ID |
| `message_id` | `VARCHAR(128)` | INDEX, NOT NULL | - | 评价目标消息 ID |
| `score` | `INT` | NOT NULL | - | 反馈评分：`1` (like) / `-1` (dislike) |
| `user_correction` | `TEXT` | NULL | `NULL` | 用户补充纠正说明 |
| `context_snapshot` | `JSON` | NULL | `NULL` | 运行时上下文快照 |
| `created_at` | `DATETIME` | NOT NULL | `UTC now` | 创建时间（timezone-aware UTC） |

- **索引**：`ix_feedback_records_session_id`、`ix_feedback_records_thread_id`、`ix_feedback_records_message_id`、`ix_feedback_records_thread_created` (`thread_id`, `created_at`)、`ix_feedback_records_score_created` (`score`, `created_at`)。

---

#### 3.2.9 LangGraph 检查点主表 (`lg_checkpoints` · 8 列)
对应 `backend/models/checkpoint.py` (`LangGraphCheckpoint`)，持久化 LangGraph 状态机每次执行的序列化快照与元数据（支持跨进程/服务重启恢复 `thread_id` 状态）。

| 字段名 | 数据类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `thread_id` | `VARCHAR(128)` | PRIMARY KEY, NOT NULL | - | 会话/状态机 Thread ID |
| `checkpoint_ns` | `VARCHAR(128)` | PRIMARY KEY, NOT NULL | `''` | 检查点命名空间（子图隔离） |
| `checkpoint_id` | `VARCHAR(64)` | PRIMARY KEY, NOT NULL | - | 检查点单调递增唯一标识 |
| `parent_checkpoint_id` | `VARCHAR(64)` | INDEX (`ix_lg_checkpoints_parent_id`), NULL | `NULL` | 父级检查点 ID |
| `type` | `VARCHAR(64)` | NULL | `NULL` | 检查点序列化类型标记（如 `json` / `msgpack`） |
| `checkpoint` | `LONGBLOB` | NOT NULL | - | 序列化检查点状态体（SQLAlchemy `LargeBinary` / MySQL `LONGBLOB`） |
| `metadata` | `LONGBLOB` | NOT NULL | - | 序列化元数据（ORM 属性名 `metadata_blob`） |
| `created_at` | `DATETIME` | NOT NULL | `datetime.utcnow` | 落盘时间戳 |

- **索引**：复合主键 `(thread_id, checkpoint_ns, checkpoint_id)`、`ix_lg_checkpoints_thread_ns` (`thread_id`, `checkpoint_ns`)、`ix_lg_checkpoints_parent_id` (`parent_checkpoint_id`)。

---

#### 3.2.10 LangGraph 通道大对象表 (`lg_checkpoint_blobs` · 6 列)
对应 `backend/models/checkpoint.py` (`LangGraphCheckpointBlob`)，按 `(thread_id, checkpoint_ns, channel, version)` 去重存储状态通道大字段。

| 字段名 | 数据类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `thread_id` | `VARCHAR(128)` | PRIMARY KEY, NOT NULL | - | Thread ID |
| `checkpoint_ns` | `VARCHAR(128)` | PRIMARY KEY, NOT NULL | `''` | 检查点命名空间 |
| `channel` | `VARCHAR(64)` | PRIMARY KEY, NOT NULL | - | LangGraph 通道名称（如 `messages`、`context`） |
| `version` | `VARCHAR(64)` | PRIMARY KEY, NOT NULL | - | 通道单调版本号（`32位计数.16位哈希`） |
| `type` | `VARCHAR(64)` | NOT NULL | - | 序列化类型标记 |
| `blob` | `LONGBLOB` | NULL | `NULL` | 通道负载数据（`empty` 标记时可为空） |

- **索引**：复合主键 `(thread_id, checkpoint_ns, channel, version)`、`ix_lg_checkpoint_blobs_thread_ns` (`thread_id`, `checkpoint_ns`)。

---

#### 3.2.11 LangGraph 待决写入日志表 (`lg_checkpoint_writes` · 9 列)
对应 `backend/models/checkpoint.py` (`LangGraphCheckpointWrite`)，记录节点并发执行与 HITL `interrupt()` 挂起时的中间写入（遵循 `WRITES_IDX_MAP`：`idx >= 0` 幂等写一次，负值特殊写覆盖更新）。

| 字段名 | 数据类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `thread_id` | `VARCHAR(128)` | PRIMARY KEY, NOT NULL | - | Thread ID |
| `checkpoint_ns` | `VARCHAR(128)` | PRIMARY KEY, NOT NULL | `''` | 检查点命名空间 |
| `checkpoint_id` | `VARCHAR(64)` | PRIMARY KEY, NOT NULL | - | 所属检查点 ID |
| `task_id` | `VARCHAR(64)` | PRIMARY KEY, NOT NULL | - | 执行任务 ID |
| `idx` | `INT` | PRIMARY KEY, `autoincrement=False`, NOT NULL | - | 写入顺序序号（正值写一次，负值对应 `WRITES_IDX_MAP` 特殊写） |
| `channel` | `VARCHAR(64)` | NOT NULL | - | 目标通道名称 |
| `type` | `VARCHAR(64)` | NULL | `NULL` | 序列化类型标记 |
| `blob` | `LONGBLOB` | NOT NULL | - | 序列化写入载荷 |
| `task_path` | `VARCHAR(255)` | NOT NULL | `''` | 任务图路径 |

- **索引**：复合主键 `(thread_id, checkpoint_ns, checkpoint_id, task_id, idx)`、`ix_lg_checkpoint_writes_thread_ns_ckpt` (`thread_id`, `checkpoint_ns`, `checkpoint_id`)。

---

#### 3.2.12 遥测事件持久化表 (`telemetry_events` · 13 列)
对应 `backend/models/telemetry.py` (`TelemetryEvent`)，持久化工具调用审计、认知路由/改写/槽位/HyDE、TTFT、Token 消耗、Prompt Cache 与忠实度质检事件（由 `backend/core/telemetry_store.py` 异步批量写入及启动幂等历史回溯）。

| 字段名 | 数据类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `INT` | PRIMARY KEY, AUTO_INCREMENT | - | 内部自增主键 |
| `event_uid` | `VARCHAR(64)` | UNIQUE (`uq_telemetry_events_event_uid`), NOT NULL | - | 幂等事件唯一标识（如 `bf_msg_ttft_<id>` / `bf_msg_route_<id>`） |
| `category` | `VARCHAR(32)` | NOT NULL | - | 事件类别：`ttft` \| `llm_tokens` \| `prompt_cache` \| `tool_call` \| `routing` \| `rewrite` \| `slot_extraction` \| `hyde` \| `faithfulness` |
| `name` | `VARCHAR(120)` | NULL | `NULL` | 细分名称（模型名 / 工具名 / 意图 / 方法 / 裁判来源） |
| `status` | `VARCHAR(32)` | NULL | `NULL` | 状态或层级（`success`/`error`/`tier_historical`/`hit`/`miss`/`ok`/`alert` 等） |
| `trace_id` | `VARCHAR(64)` | INDEX, NULL | `NULL` | 关联全链路 Trace ID |
| `session_id` | `VARCHAR(64)` | INDEX, NULL | `NULL` | 关联会话 ID |
| `metric_value` | `FLOAT` | NULL | `NULL` | 数值指标（TTFT 秒数 / 置信度 / 忠实度得分 / 缓存计数） |
| `latency_ms` | `FLOAT` | NULL | `NULL` | 耗时（毫秒） |
| `summary` | `VARCHAR(255)` | NULL | `NULL` | 脱敏后摘要文本（已清除凭据与 PII） |
| `payload_json` | `TEXT` | NULL | `NULL` | 脱敏后扩展 JSON 载荷 |
| `source` | `VARCHAR(32)` | NOT NULL | `'runtime'` | 来源标记：`'runtime'` \| `'backfill_chat_messages'` |
| `occurred_at` | `DATETIME` | INDEX, NOT NULL | `datetime.utcnow` | 事件发生时间（naive UTC） |

- **索引**：`uq_telemetry_events_event_uid` (UNIQUE)、`ix_telemetry_events_cat_time` (`category`, `occurred_at`)、`ix_telemetry_events_cat_name_time` (`category`, `name`, `occurred_at`)、`ix_telemetry_events_trace_id` (`trace_id`)、`ix_telemetry_events_session_id` (`session_id`)、`ix_telemetry_events_occurred_at` (`occurred_at`)。

---

#### 3.2.13 轮次全链路追踪表 (`trace_records` · 17 列)
对应 `backend/models/telemetry.py` (`TraceRecord`)，持久化每次对话轮次的链路追踪摘要与流后异步无参考忠实度评测结果。

| 字段名 | 数据类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `INT` | PRIMARY KEY, AUTO_INCREMENT | - | 内部自增主键 |
| `trace_id` | `VARCHAR(64)` | UNIQUE (`uq_trace_records_trace_id`), NOT NULL | - | 唯一轮次 Trace ID（回溯为 `bf_msg_<id>`） |
| `session_id` | `VARCHAR(64)` | INDEX, NULL | `NULL` | 关联会话 ID |
| `thread_id` | `VARCHAR(128)` | NULL | `NULL` | LangGraph Thread ID |
| `message_id` | `VARCHAR(64)` | NULL | `NULL` | 关联助手消息标识（如 `db_msg_<id>`） |
| `intent` | `VARCHAR(32)` | NULL | `NULL` | 识别意图分类 |
| `total_latency_ms` | `FLOAT` | NOT NULL | `0.0` | 轮次总耗时（毫秒） |
| `top_rerank_score` | `FLOAT` | NULL | `NULL` | 最高 Rerank 分数 |
| `input_tokens` | `INT` | NOT NULL | `0` | 输入 Token 数 |
| `output_tokens` | `INT` | NOT NULL | `0` | 输出 Token 数 |
| `cached_tokens` | `INT` | NOT NULL | `0` | Prefix Cache 命中 Token 数 |
| `cache_hit` | `BOOLEAN` | NOT NULL | `0` (`False`) | 语义缓存是否命中 |
| `node_count` | `INT` | NOT NULL | `0` | 执行节点/步骤数 |
| `faithfulness_score` | `FLOAT` | NULL | `NULL` | 在线忠实度质检得分 |
| `faithfulness_alert` | `BOOLEAN` | NOT NULL | `0` (`False`) | 低分告警标志（`< 0.7`） |
| `source` | `VARCHAR(32)` | NOT NULL | `'runtime'` | 来源标记：`'runtime'` \| `'backfill_chat_messages'` |
| `occurred_at` | `DATETIME` | INDEX, NOT NULL | `datetime.utcnow` | 发生时间（naive UTC） |

- **索引**：`uq_trace_records_trace_id` (UNIQUE)、`ix_trace_records_occurred_at` (`occurred_at`)、`ix_trace_records_session_id` (`session_id`)、`ix_trace_records_intent_time` (`intent`, `occurred_at`)。

---

#### 3.2.14 知识库入库任务台账表 (`knowledge_task_records` · 20 列)
对应 `backend/models/telemetry.py` (`KnowledgeTaskRecord`)，取代易失文件台账，持久化文档上传、同步解析与入库任务状态（`TESTING=1` / 离线时保留 JSON 回退兼容）。

| 字段名 | 数据类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `INT` | PRIMARY KEY, AUTO_INCREMENT | - | 内部自增主键 |
| `task_id` | `VARCHAR(128)` | UNIQUE (`uq_knowledge_task_records_task_id`), NOT NULL | - | 任务唯一 ID |
| `task_type` | `VARCHAR(32)` | NOT NULL | `'upload'` | 任务类型（`upload` / `sync`） |
| `filename` | `VARCHAR(255)` | INDEX, NOT NULL | - | 文档文件名 |
| `filepath` | `VARCHAR(512)` | NULL | `NULL` | 存储路径 |
| `size_bytes` | `INT` | NOT NULL | `0` | 文件字节数 |
| `category` | `VARCHAR(64)` | NULL | `NULL` | 制度域分类 |
| `execution_mode` | `VARCHAR(32)` | NOT NULL | `'sync'` | 执行模式（`sync` / `celery` / `async_fallback`） |
| `fallback_reason` | `VARCHAR(512)` | NULL | `NULL` | 降级原因说明 |
| `uploader` | `VARCHAR(64)` | NOT NULL | `'admin'` | 上传操作人账号 |
| `status` | `VARCHAR(32)` | NOT NULL | `'PENDING'` | 任务状态（`PENDING`/`PROGRESS`/`SUCCESS`/`FAILURE`） |
| `stage` | `VARCHAR(32)` | NOT NULL | `'QUEUED'` | 当前阶段（`QUEUED`/`PARSING`/`CHUNKING`/`INDEXING`/`COMPLETED`/`FAILED`） |
| `stage_label` | `VARCHAR(128)` | NULL | `NULL` | 阶段中文标签 |
| `progress_current` | `INT` | NOT NULL | `0` | 当前进度（`0..100`） |
| `message` | `VARCHAR(512)` | NULL | `NULL` | 状态摘要信息 |
| `result_json` | `TEXT` | NULL | `NULL` | JSON 序列化执行结果 |
| `error` | `TEXT` | NULL | `NULL` | 失败错误详情 |
| `failed_stage` | `VARCHAR(32)` | NULL | `NULL` | 失败阶段键名 |
| `created_at` | `DATETIME` | NOT NULL | `datetime.utcnow` | 创建时间 |
| `updated_at` | `DATETIME` | NOT NULL | `datetime.utcnow` | 更新时间 |

- **索引**：`uq_knowledge_task_records_task_id` (UNIQUE)、`ix_knowledge_task_records_status_created` (`status`, `created_at`)、`ix_knowledge_task_records_filename` (`filename`)。

---

#### 3.2.15 路由难例回流表 (`route_hard_cases` · 11 列)
对应 `backend/models/route_hard_case.py` (`RouteHardCase`)，存储经 PII 脱敏后的在线路由难例用于离线蒸馏与人工复核（`Issue-0101` 新增）。设计上**刻意不设 `user_id` 列**，且不对 `session_id` 建立硬外键约束（与 `telemetry_events` / `trace_records` 一致，确保临时会话或单测场景不会触发外键失败）；写入前统一经 `telemetry_store.redact_text()` 脱敏并由 `enqueue_hard_case()`（非阻塞有界队列）或 `write_hard_case_sync()`（fail-safe，点踩回流）落库。

| 字段名 | 数据类型 | 约束 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `INT` | PRIMARY KEY, AUTO_INCREMENT | - | 内部自增主键 |
| `session_id` | `VARCHAR(64)` | NULL | `NULL` | 关联会话 ID（无硬外键） |
| `message_id` | `VARCHAR(64)` | NULL | `NULL` | 关联消息 ID（如 `db_msg_<id>`） |
| `query_redacted` | `TEXT` | NOT NULL | - | 经 `redact_text` 脱敏后的用户提问 |
| `predicted_label` | `VARCHAR(120)` | NULL | `NULL` | 路由预测标签（`intent` 或 `tool:<name>`） |
| `predicted_method` | `VARCHAR(64)` | NULL | `NULL` | 预测来源方法（如 `semantic_router` / `llm_contextual` / `user_feedback`） |
| `confidence` | `FLOAT` | NULL | `NULL` | 路由置信度 |
| `signal_type` | `VARCHAR(64)` | NOT NULL | - | 采集信号类型：`semantic_ambiguous_or_miss` \| `llm_head_disagreement` \| `slot_clarification_escape_or_cancelled` \| `user_thumbs_down` |
| `created_at` | `DATETIME` | NOT NULL | `datetime.utcnow` | 采集时间（naive UTC） |
| `labeled_label` | `VARCHAR(120)` | NULL | `NULL` | 离线回流标注标签（初始为空） |
| `status` | `VARCHAR(24)` | NOT NULL | `'pending'` | 回流状态：`pending` \| `labeled` \| `exported` \| `ignored` |

- **索引**：`ix_route_hard_cases_status_created` (`status`, `created_at`)、`ix_route_hard_cases_signal_created` (`signal_type`, `created_at`)、`ix_route_hard_cases_session_msg` (`session_id`, `message_id`)。

---

## 4. 向量数据库 (Qdrant) 设计

### 4.1 Qdrant 集合结构 (`enterprise_knowledge`)
- **部署模式**：本地持久化存储（`local_storage`，路径 `backend/data/qdrant_storage`，生产环境可配置 `QDRANT_HOST`/`QDRANT_PORT`）。`Issue-0073` 起通过 `backend/rag/vector_store.py` 中的 `_QDRANT_CLIENT_LOCK` 协调异步检索客户端（`AsyncQdrantClient`）与同步入库/评测客户端（`QdrantClient`）在 `local_storage` 下的单进程 `.lock` 文件锁安全移交，并提供 `aclose_qdrant_client()` 在 FastAPI `lifespan` 停机时释放锁。
- **Collection 名称**：`enterprise_knowledge`（当前已索引 `82` 个 Points，`dimension_aligned=True`，`chunking_version="parent_child_v1"`）。
- **向量维度 (Vector Dimension)**：`1024` 维（当前实测引擎 `siliconflow:BAAI/bge-m3:1024`，并支持本地 `fastembed` `BAAI/bge-small-zh-v1.5` 512 维动态对齐重建）。
- **距离度量 (Distance Metric)**：`Cosine`（余弦相似度）。

### 4.2 Payload 元数据结构与过滤边界
每个写入 Qdrant 的 Point 携带结构化元数据（用于来源溯源与领域加权检索，不包含 4 级安全密级前端权限切换器，该项已永久剔除 `[EXCLUDED]`）：

```json
{
  "source_file": "01_FINANCE_TRAVEL_POLICY.md",
  "category": "FINANCE",
  "section_path": "第 3 章 差旅住宿与交通报销标准",
  "chunk_id": "uuid5-deterministic-id",
  "text": "..."
}
```
