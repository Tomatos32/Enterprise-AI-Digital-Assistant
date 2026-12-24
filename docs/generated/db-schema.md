# Auto-Generated Database Schema Snapshot

> **Source of Truth**: `backend/models/*.py` (`Base.metadata`), `backend/migrations/versions/20261203_0001_initial_mysql_baseline.py`, `backend/migrations/versions/20261206_0002_add_langgraph_checkpointer_tables.py`, `backend/migrations/versions/20261206_0003_add_user_auth_columns.py`, `backend/migrations/versions/20261223_0004_add_telemetry_persistence_tables.py` & `backend/migrations/versions/20261224_0005_add_route_hard_cases_table.py`
> **Target Engine**: MySQL 8.4 (`InnoDB`, `utf8mb4`, `utf8mb4_unicode_ci`)
> **Alembic Head**: `20261224_0005`
> **Generated On**: `2026-12-24` (`Issue-0101`)

---

## 1. Table Inventory (15 ORM Tables)

| # | Table Name | ORM Class | Columns | Primary Key | Foreign Keys | Composite & Secondary Indexes |
| :---: | :--- | :--- | :---: | :--- | :--- | :--- |
| 1 | `users` | `User` | 14 | `id` | - | `ix_users_employee_id` (UK), `ix_users_username` (UK), `ix_users_name`, `ix_users_department`, `ix_users_department_status` (`department`, `status`), `ix_users_email` (`email`) |
| 2 | `inventories` | `Inventory` | 8 | `id` | - | `ix_inventories_item_id` (UK), `ix_inventories_item_name`, `ix_inventories_department`, `ix_inventories_department_status` (`department`, `status`), `ix_inventories_item_name_status` (`item_name`, `status`) |
| 3 | `chat_sessions` | `ChatSession` | 7 | `id` | - | `ix_chat_sessions_session_id` (UK), `ix_chat_sessions_user_id`, `ix_chat_sessions_user_deleted_updated` (`user_id`, `is_deleted`, `updated_at`) |
| 4 | `tickets` | `Ticket` | 29 | `id` | `fk_tickets_applicant_employee_id` (`applicant_employee_id` -> `users.employee_id`, `ON DELETE SET NULL`) | `ix_tickets_ticket_id` (UK), `ix_tickets_applicant_employee_id`, `ix_tickets_applicant_username`, `ix_tickets_department_status` (`department`, `status`), `ix_tickets_applicant_status` (`applicant_username`, `status`), `ix_tickets_priority_status_created` (`priority`, `status`, `created_at`), `ix_tickets_created_at` (`created_at`) |
| 5 | `purchases` | `Purchase` | 15 | `id` | `fk_purchases_item_id` (`item_id` -> `inventories.item_id`, `ON DELETE SET NULL`), `fk_purchases_ticket_id` (`ticket_id` -> `tickets.ticket_id`, `ON DELETE SET NULL`) | `ix_purchases_purchase_id` (UK), `ix_purchases_item_id`, `ix_purchases_ticket_id`, `ix_purchases_applicant_username`, `ix_purchases_department_status` (`department`, `approval_status`), `ix_purchases_applicant_status` (`applicant_username`, `approval_status`), `ix_purchases_created_at` (`created_at`) |
| 6 | `approvals` | `Approval` | 19 | `id` | `fk_approvals_purchase_id` (`purchase_id` -> `purchases.purchase_id`, `ON DELETE SET NULL`), `fk_approvals_ticket_id` (`ticket_id` -> `tickets.ticket_id`, `ON DELETE SET NULL`) | `ix_approvals_approval_id` (UK), `ix_approvals_thread_id`, `ix_approvals_purchase_id`, `ix_approvals_ticket_id`, `ix_approvals_applicant_username`, `ix_approvals_department_status` (`department`, `status`), `ix_approvals_applicant_status` (`applicant_username`, `status`), `ix_approvals_status_created_at` (`status`, `created_at`) |
| 7 | `chat_messages` | `ChatMessage` | 9 | `id` | `fk_chat_messages_session_id` (`session_id` -> `chat_sessions.session_id`, `ON DELETE CASCADE`) | `ix_chat_messages_session_id`, `ix_chat_messages_session_created` (`session_id`, `created_at`) |
| 8 | `feedback_records` | `FeedbackRecord` | 8 | `id` | `fk_feedback_records_session_id` (`session_id` -> `chat_sessions.session_id`, `ON DELETE SET NULL`) | `ix_feedback_records_session_id`, `ix_feedback_records_thread_id`, `ix_feedback_records_message_id`, `ix_feedback_records_thread_created` (`thread_id`, `created_at`), `ix_feedback_records_score_created` (`score`, `created_at`) |
| 9 | `lg_checkpoints` | `LangGraphCheckpoint` | 8 | `(`thread_id`, `checkpoint_ns`, `checkpoint_id`)` | - | `ix_lg_checkpoints_thread_ns` (`thread_id`, `checkpoint_ns`), `ix_lg_checkpoints_parent_id` (`parent_checkpoint_id`) |
| 10 | `lg_checkpoint_blobs` | `LangGraphCheckpointBlob` | 6 | `(`thread_id`, `checkpoint_ns`, `channel`, `version`)` | - | `ix_lg_checkpoint_blobs_thread_ns` (`thread_id`, `checkpoint_ns`) |
| 11 | `lg_checkpoint_writes` | `LangGraphCheckpointWrite` | 9 | `(`thread_id`, `checkpoint_ns`, `checkpoint_id`, `task_id`, `idx`)` | - | `ix_lg_checkpoint_writes_thread_ns_ckpt` (`thread_id`, `checkpoint_ns`, `checkpoint_id`) |
| 12 | `telemetry_events` | `TelemetryEvent` | 13 | `id` | - | `uq_telemetry_events_event_uid` (UK), `ix_telemetry_events_cat_time` (`category`, `occurred_at`), `ix_telemetry_events_cat_name_time` (`category`, `name`, `occurred_at`), `ix_telemetry_events_trace_id` (`trace_id`), `ix_telemetry_events_session_id` (`session_id`), `ix_telemetry_events_occurred_at` (`occurred_at`) |
| 13 | `trace_records` | `TraceRecord` | 17 | `id` | - | `uq_trace_records_trace_id` (UK), `ix_trace_records_occurred_at` (`occurred_at`), `ix_trace_records_session_id` (`session_id`), `ix_trace_records_intent_time` (`intent`, `occurred_at`) |
| 14 | `knowledge_task_records` | `KnowledgeTaskRecord` | 20 | `id` | - | `uq_knowledge_task_records_task_id` (UK), `ix_knowledge_task_records_status_created` (`status`, `created_at`), `ix_knowledge_task_records_filename` (`filename`) |
| 15 | `route_hard_cases` | `RouteHardCase` | 11 | `id` | - | `ix_route_hard_cases_status_created` (`status`, `created_at`), `ix_route_hard_cases_signal_created` (`signal_type`, `created_at`), `ix_route_hard_cases_session_msg` (`session_id`, `message_id`) |

*(Plus `alembic_version` migration metadata table = 16 MySQL tables total.)*

---

## 2. Topological DDL & Downgrade Order

- **Upgrade (Parent -> Child / Incremental)**:
  - `20261203_0001`: `users`, `inventories`, `chat_sessions` -> `tickets` -> `purchases` -> `approvals`, `chat_messages`, `feedback_records`
  - `20261206_0002`: `lg_checkpoints`, `lg_checkpoint_blobs`, `lg_checkpoint_writes`
  - `20261206_0003`: `users` (`username`, `hashed_password`, `role`, `role_label`, `department_code`, `ix_users_username`)
  - `20261223_0004`: `telemetry_events`, `trace_records`, `knowledge_task_records`
  - `20261224_0005`: `route_hard_cases`
- **Downgrade (Reverse Incremental / Child -> Parent)**:
  - `20261224_0005 -> 20261223_0004`: drop indexes (`ix_route_hard_cases_session_msg`, `ix_route_hard_cases_signal_created`, `ix_route_hard_cases_status_created`) and table `route_hard_cases`
  - `20261223_0004 -> 20261206_0003`: drop indexes and tables `knowledge_task_records`, `trace_records`, `telemetry_events`
  - `20261206_0003 -> 20261206_0002`: drop `ix_users_username`, `department_code`, `role_label`, `role`, `hashed_password`, `username` from `users`
  - `20261206_0002 -> 20261203_0001`: `lg_checkpoint_writes`, `lg_checkpoint_blobs`, `lg_checkpoints`
  - `20261203_0001 -> base`: `feedback_records`, `chat_messages`, `approvals`, `purchases`, `tickets`, `chat_sessions`, `inventories`, `users`
- **Runtime Bootstrap**: `PYTHONUTF8=1 backend/.venv/Scripts/python.exe backend/scripts/init_db.py --verify`
