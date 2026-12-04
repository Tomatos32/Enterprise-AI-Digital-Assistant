"""Database Seed Data Generator for User and Inventory Tables."""

from sqlalchemy.orm import Session
from backend.models.user import User
from backend.models.inventory import Inventory

DEFAULT_USERS = [
    {
        "employee_id": "EMP-1001",
        "name": "张伟",
        "department": "IT运维部",
        "title": "资深运维工程师",
        "rank": "P6",
        "email": "zhangwei@company.com",
        "status": "Active",
        "join_date": "2022-03-15"
    },
    {
        "employee_id": "EMP-1002",
        "name": "李娜",
        "department": "研发部",
        "title": "资深后端架构师",
        "rank": "P7",
        "email": "lina@company.com",
        "status": "Active",
        "join_date": "2021-06-10"
    },
    {
        "employee_id": "EMP-1003",
        "name": "王强",
        "department": "行政后勤部",
        "title": "行政经理",
        "rank": "M2",
        "email": "wangqiang@company.com",
        "status": "Active",
        "join_date": "2020-11-01"
    },
    {
        "employee_id": "EMP-1004",
        "name": "陈明",
        "department": "财务部",
        "title": "财务总监",
        "rank": "M3",
        "email": "chenming@company.com",
        "status": "Active",
        "join_date": "2019-04-20"
    },
    {
        "employee_id": "EMP-1005",
        "name": "赵敏",
        "department": "HR部",
        "title": "人力资源总监",
        "rank": "M3",
        "email": "zhaomin@company.com",
        "status": "Active",
        "join_date": "2018-08-12"
    },
    {
        "employee_id": "EMP-1006",
        "name": "林小晴",
        "department": "人力资源部",
        "title": "员工关系专员",
        "rank": "P5",
        "email": "linxiaoqing@company.com",
        "status": "Active",
        "join_date": "2023-05-08"
    },
    {
        "employee_id": "EMP-1007",
        "name": "陈志远",
        "department": "采购管理部",
        "title": "采购管理部主管",
        "rank": "M2",
        "email": "chenzhiyuan@company.com",
        "status": "Active",
        "join_date": "2020-02-18"
    },
    {
        "employee_id": "EMP-1008",
        "name": "周明辉",
        "department": "IT 系统管理部",
        "title": "系统平台管理员",
        "rank": "M3",
        "email": "zhouminghui@company.com",
        "status": "Active",
        "join_date": "2019-09-01"
    },
    {
        "employee_id": "EMP-1009",
        "name": "陆沉",
        "department": "信息安全与合规部",
        "title": "信息安全主管",
        "rank": "M2",
        "email": "luchen@company.com",
        "status": "Active",
        "join_date": "2021-03-22"
    },
    {
        "employee_id": "EMP-1010",
        "name": "苏晴",
        "department": "客户服务部",
        "title": "客户服务主管",
        "rank": "M2",
        "email": "suqing@company.com",
        "status": "Active",
        "join_date": "2021-11-15"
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


def seed_initial_data(db: Session) -> int:
    """Populates default employee and inventory records idempotently.

    Schema DDL is owned by Alembic migrations (or SQLite test fixtures);
    this helper performs idempotent data seeding only.
    """
    inserted = 0

    # Idempotent upsert Users by employee_id
    existing_emp_ids = {row[0] for row in db.query(User.employee_id).all()}
    for u_data in DEFAULT_USERS:
        if u_data["employee_id"] not in existing_emp_ids:
            db.add(User(**u_data))
            existing_emp_ids.add(u_data["employee_id"])
            inserted += 1

    # Idempotent upsert Inventory by item_id
    existing_item_ids = {row[0] for row in db.query(Inventory.item_id).all()}
    for inv_data in DEFAULT_INVENTORY:
        if inv_data["item_id"] not in existing_item_ids:
            db.add(Inventory(**inv_data))
            existing_item_ids.add(inv_data["item_id"])
            inserted += 1

    if inserted > 0:
        db.commit()
    return inserted
