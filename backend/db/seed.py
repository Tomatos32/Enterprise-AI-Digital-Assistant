"""Database Seed Data Generator for User and Inventory Tables."""

from contextlib import nullcontext
from functools import lru_cache
from typing import Any, ContextManager, Dict, List, Optional

from sqlalchemy.orm import Session

from backend.core.security import get_password_hash
from backend.db.session import get_static_pool_lock
from backend.models.inventory import Inventory
from backend.models.user import User

DEMO_ACCOUNT_ORDER: tuple[str, ...] = (
    "employee",
    "emp_rd",
    "mgr_it",
    "mgr_hr",
    "manager",
    "mgr_finance",
    "mgr_security",
    "mgr_cs",
    "admin",
)

_DEMO_INITIAL_PASSWORDS: Dict[str, str] = {
    "employee": "emp123",
    "emp_rd": "emp123",
    "mgr_it": "manager123",
    "mgr_hr": "manager123",
    "manager": "manager123",
    "mgr_finance": "manager123",
    "mgr_security": "manager123",
    "mgr_cs": "manager123",
    "admin": "admin123",
}


@lru_cache(maxsize=8)
def _get_cached_password_hash(raw_password: str) -> str:
    """Computes and caches bcrypt password hashes across test/seed calls."""
    return get_password_hash(raw_password)


DEFAULT_USERS: List[Dict[str, Any]] = [
    {
        "employee_id": "EMP-1001",
        "name": "张伟",
        "department": "IT运维部",
        "department_code": "IT",
        "title": "资深运维工程师",
        "rank": "P6",
        "email": "zhangwei@company.com",
        "status": "Active",
        "join_date": "2022-03-15",
        "username": "mgr_it",
        "role": "manager",
        "role_label": "IT运维主管",
    },
    {
        "employee_id": "EMP-1002",
        "name": "李娜",
        "department": "研发部",
        "department_code": "RD",
        "title": "资深后端架构师",
        "rank": "P7",
        "email": "lina@company.com",
        "status": "Active",
        "join_date": "2021-06-10",
        "username": "emp_rd",
        "role": "employee",
        "role_label": "普通员工",
    },
    {
        "employee_id": "EMP-1003",
        "name": "王强",
        "department": "行政后勤部",
        "department_code": "HR",
        "title": "行政经理",
        "rank": "M2",
        "email": "wangqiang@company.com",
        "status": "Active",
        "join_date": "2020-11-01",
        "username": None,
        "role": "employee",
        "role_label": None,
    },
    {
        "employee_id": "EMP-1004",
        "name": "陈明",
        "department": "财务部",
        "department_code": "FINANCE",
        "title": "财务总监",
        "rank": "M3",
        "email": "chenming@company.com",
        "status": "Active",
        "join_date": "2019-04-20",
        "username": "mgr_finance",
        "role": "manager",
        "role_label": "财务主管",
    },
    {
        "employee_id": "EMP-1005",
        "name": "赵敏",
        "department": "行政人事部",
        "department_code": "HR",
        "title": "人力资源总监",
        "rank": "M3",
        "email": "zhaomin@company.com",
        "status": "Active",
        "join_date": "2018-08-12",
        "username": "mgr_hr",
        "role": "manager",
        "role_label": "行政人事主管",
    },
    {
        "employee_id": "EMP-1006",
        "name": "林小晴",
        "department": "人力资源部",
        "department_code": "HR",
        "title": "员工关系专员",
        "rank": "P5",
        "email": "linxiaoqing@company.com",
        "status": "Active",
        "join_date": "2023-05-08",
        "username": "employee",
        "role": "employee",
        "role_label": "普通员工",
    },
    {
        "employee_id": "EMP-1007",
        "name": "陈志远",
        "department": "采购管理部",
        "department_code": "PROCUREMENT",
        "title": "采购管理部主管",
        "rank": "M2",
        "email": "chenzhiyuan@company.com",
        "status": "Active",
        "join_date": "2020-02-18",
        "username": "manager",
        "role": "manager",
        "role_label": "部门主管",
    },
    {
        "employee_id": "EMP-1008",
        "name": "周明辉",
        "department": "IT 系统管理部",
        "department_code": "IT",
        "title": "系统平台管理员",
        "rank": "M3",
        "email": "zhouminghui@company.com",
        "status": "Active",
        "join_date": "2019-09-01",
        "username": "admin",
        "role": "admin",
        "role_label": "系统管理员",
    },
    {
        "employee_id": "EMP-1009",
        "name": "陆沉",
        "department": "信息安全与合规部",
        "department_code": "SECURITY",
        "title": "信息安全主管",
        "rank": "M2",
        "email": "luchen@company.com",
        "status": "Active",
        "join_date": "2021-03-22",
        "username": "mgr_security",
        "role": "manager",
        "role_label": "信息安全主管",
    },
    {
        "employee_id": "EMP-1010",
        "name": "苏晴",
        "department": "客户服务部",
        "department_code": "CS",
        "title": "客户服务主管",
        "rank": "M2",
        "email": "suqing@company.com",
        "status": "Active",
        "join_date": "2021-11-15",
        "username": "mgr_cs",
        "role": "manager",
        "role_label": "客户服务主管",
    },
]

DEFAULT_INVENTORY = [
    {
        "item_id": "DEV-001",
        "item_name": "MacBook Pro 16",
        "spec": "M3 Max / 36G / 1TB",
        "unit_price": 22999.0,
        "stock": 12,
        "department": "IT运维部",
        "status": "In Stock"
    },
    {
        "item_id": "DEV-002",
        "item_name": "Dell UltraSharp 显示器",
        "spec": "27英寸 4K U2723QE",
        "unit_price": 3499.0,
        "stock": 28,
        "department": "行政后勤部",
        "status": "In Stock"
    },
    {
        "item_id": "DEV-003",
        "item_name": "Herman Miller 办公椅",
        "spec": "Aeron 人体工学椅",
        "unit_price": 9800.0,
        "stock": 8,
        "department": "行政后勤部",
        "status": "In Stock"
    },
    {
        "item_id": "DEV-004",
        "item_name": "ThinkPad X1 Carbon",
        "spec": "i7-1370P / 32G / 1TB",
        "unit_price": 14999.0,
        "stock": 15,
        "department": "IT运维部",
        "status": "In Stock"
    },
    {
        "item_id": "DEV-005",
        "item_name": "Logitech MX Master 3S",
        "spec": "无线蓝牙鼠标 8000DPI",
        "unit_price": 699.0,
        "stock": 45,
        "department": "行政后勤部",
        "status": "In Stock"
    }
]


def seed_demo_users(db: Session) -> int:
    """Idempotently seeds or backfills the 10 directory users (9 auth accounts + EMP-1003)."""
    lock_cm: ContextManager[Any] = get_static_pool_lock(db.get_bind()) or nullcontext()
    with lock_cm:
        existing_users = db.query(User).all()
        by_emp_id: Dict[str, User] = {u.employee_id: u for u in existing_users}
        taken_usernames = {u.username for u in existing_users if u.username}

        changed = 0
        for u_data in DEFAULT_USERS:
            emp_id = str(u_data["employee_id"])
            username: Optional[str] = u_data.get("username")
            raw_pw = _DEMO_INITIAL_PASSWORDS.get(username) if username else None
            hashed_pw = _get_cached_password_hash(raw_pw) if raw_pw else None

            existing = by_emp_id.get(emp_id)
            if existing is None:
                payload = dict(u_data)
                if username and username in taken_usernames:
                    payload["username"] = None
                    payload["hashed_password"] = None
                else:
                    payload["hashed_password"] = hashed_pw
                    if username:
                        taken_usernames.add(username)
                user_obj = User(**payload)
                db.add(user_obj)
                by_emp_id[emp_id] = user_obj
                changed += 1
            else:
                row_updated = False
                if username and existing.username is None and username not in taken_usernames:
                    existing.username = username
                    taken_usernames.add(username)
                    row_updated = True
                if hashed_pw and existing.hashed_password is None:
                    existing.hashed_password = hashed_pw
                    row_updated = True
                if u_data.get("role") and not existing.role:
                    existing.role = str(u_data["role"])
                    row_updated = True
                if u_data.get("role_label") and existing.role_label is None:
                    existing.role_label = str(u_data["role_label"])
                    row_updated = True
                if u_data.get("department_code") and existing.department_code is None:
                    existing.department_code = str(u_data["department_code"])
                    row_updated = True
                if existing.employee_id == "EMP-1005" and existing.department == "HR部":
                    existing.department = str(u_data["department"])
                    row_updated = True
                if row_updated:
                    changed += 1

        if changed > 0:
            db.commit()
        return changed


def seed_initial_data(db: Session) -> int:
    """Populates default employee and inventory records idempotently.

    Schema DDL is owned by Alembic migrations (or SQLite test fixtures);
    this helper performs idempotent data seeding only.
    """
    inserted = seed_demo_users(db)

    # Idempotent upsert Inventory by item_id
    lock_cm: ContextManager[Any] = get_static_pool_lock(db.get_bind()) or nullcontext()
    with lock_cm:
        existing_item_ids = {row[0] for row in db.query(Inventory.item_id).all()}
        inv_inserted = 0
        for inv_data in DEFAULT_INVENTORY:
            if inv_data["item_id"] not in existing_item_ids:
                db.add(Inventory(**inv_data))
                existing_item_ids.add(inv_data["item_id"])
                inv_inserted += 1

        if inv_inserted > 0:
            db.commit()
        inserted += inv_inserted
    return inserted
