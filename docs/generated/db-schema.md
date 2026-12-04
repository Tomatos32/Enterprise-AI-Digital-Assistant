# Auto-Generated Database Schema Snapshot

> **Source of Truth**: `backend/models/*.py` (`Base.metadata`) & `backend/migrations/versions/20261203_0001_initial_mysql_baseline.py`
> **Target Engine**: MySQL 8.4 (`InnoDB`, `utf8mb4`, `utf8mb4_unicode_ci`)
> **Alembic Head**: `20261203_0001`
> **Generated On**: `2026-12-03` (`Issue-0068`)

---

## 1. Table Inventory (8 ORM Tables)

| # | Table Name | ORM Class | Columns | Primary Key | Foreign Keys | Composite & Secondary Indexes |
| :---: | :--- | :--- | :---: | :--- | :--- | :--- |
| 1 | `users` | `User` | 9 | `id` | - | `ix_users_employee_id` (UK), `ix_users_name`, `ix_users_department`, `ix_users_department_status` (`department`, `status`), `ix_users_email` (`email`) |
| 2 | `inventories` | `Inventory` | 8 | `id` | - | `ix_inventories_item_id` (UK), `ix_inventories_item_name`, `ix_inventories_department`, `ix_inventories_department_status` (`department`, `status`), `ix_inventories_item_name_status` (`item_name`, `status`) |
| 3 | `chat_sessions` | `ChatSession` | 7 | `id` | - | `ix_chat_sessions_session_id` (UK), `ix_chat_sessions_user_id`, `ix_chat_sessions_user_deleted_updated` (`user_id`, `is_deleted`, `updated_at`) |
| 4 | `tickets` | `Ticket` | 29 | `id` | `fk_tickets_applicant_employee_id` (`applicant_employee_id` -> `users.employee_id`, `ON DELETE SET NULL`) | `ix_tickets_ticket_id` (UK), `ix_tickets_applicant_employee_id`, `ix_tickets_applicant_username`, `ix_tickets_department_status` (`department`, `status`), `ix_tickets_applicant_status` (`applicant_username`, `status`), `ix_tickets_priority_status_created` (`priority`, `status`, `created_at`), `ix_tickets_created_at` (`created_at`) |
| 5 | `purchases` | `Purchase` | 15 | `id` | `fk_purchases_item_id` (`item_id` -> `inventories.item_id`, `ON DELETE SET NULL`), `fk_purchases_ticket_id` (`ticket_id` -> `tickets.ticket_id`, `ON DELETE SET NULL`) | `ix_purchases_purchase_id` (UK), `ix_purchases_item_id`, `ix_purchases_ticket_id`, `ix_purchases_applicant_username`, `ix_purchases_department_status` (`department`, `approval_status`), `ix_purchases_applicant_status` (`applicant_username`, `approval_status`), `ix_purchases_created_at` (`created_at`) |
| 6 | `approvals` | `Approval` | 19 | `id` | `fk_approvals_purchase_id` (`purchase_id` -> `purchases.purchase_id`, `ON DELETE SET NULL`), `fk_approvals_ticket_id` (`ticket_id` -> `tickets.ticket_id`, `ON DELETE SET NULL`) | `ix_approvals_approval_id` (UK), `ix_approvals_thread_id`, `ix_approvals_purchase_id`, `ix_approvals_ticket_id`, `ix_approvals_applicant_username`, `ix_approvals_department_status` (`department`, `status`), `ix_approvals_applicant_status` (`applicant_username`, `status`), `ix_approvals_status_created_at` (`status`, `created_at`) |
| 7 | `chat_messages` | `ChatMessage` | 9 | `id` | `fk_chat_messages_session_id` (`session_id` -> `chat_sessions.session_id`, `ON DELETE CASCADE`) | `ix_chat_messages_session_id`, `ix_chat_messages_session_created` (`session_id`, `created_at`) |
| 8 | `feedback_records` | `FeedbackRecord` | 8 | `id` | `fk_feedback_records_session_id` (`session_id` -> `chat_sessions.session_id`, `ON DELETE SET NULL`) | `ix_feedback_records_session_id`, `ix_feedback_records_thread_id`, `ix_feedback_records_message_id`, `ix_feedback_records_thread_created` (`thread_id`, `created_at`), `ix_feedback_records_score_created` (`score`, `created_at`) |

---

## 2. Topological DDL & Downgrade Order

- **Upgrade (Parent -> Child)**: `users`, `inventories`, `chat_sessions` -> `tickets` -> `purchases` -> `approvals`, `chat_messages`, `feedback_records`
- **Downgrade (Child -> Parent)**: `feedback_records`, `chat_messages`, `approvals`, `purchases`, `tickets`, `chat_sessions`, `inventories`, `users`
- **Runtime Bootstrap**: `PYTHONUTF8=1 backend/.venv/Scripts/python.exe backend/scripts/init_db.py --verify`
