"""Role-Based Access Control (RBAC) & User Security Dependencies."""

from enum import Enum
from typing import Dict, List, Mapping, Optional, Sequence, Union
from fastapi import Depends, Header
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.core.departments import resolve_user_department_code
from backend.core.security import decode_access_token
from backend.core.exceptions import AuthenticationError, PermissionDeniedError
import backend.db.session as db_session
from backend.db.seed import DEMO_ACCOUNT_ORDER, seed_demo_users
from backend.models.user import User


class RoleEnum(str, Enum):
    ADMIN = "admin"
    MANAGER = "manager"
    EMPLOYEE = "employee"


ROLE_LABELS: Dict[RoleEnum, str] = {
    RoleEnum.ADMIN: "系统管理员",
    RoleEnum.MANAGER: "部门主管",
    RoleEnum.EMPLOYEE: "普通员工",
}

_ORDER_INDEX: Dict[str, int] = {name: idx for idx, name in enumerate(DEMO_ACCOUNT_ORDER)}


class UserPayload(BaseModel):
    username: str
    display_name: str = ""
    role: RoleEnum
    department: str = "Engineering"
    department_code: str = "IT"
    role_label: str = ""


def serialize_demo_identity(user: User) -> Dict[str, str]:
    """Serializes non-sensitive User metadata for identity switching and profiles."""
    role_val = str(user.role or RoleEnum.EMPLOYEE.value).strip().lower()
    try:
        role_enum = RoleEnum(role_val)
    except ValueError:
        role_enum = RoleEnum.EMPLOYEE
    role_label = str(user.role_label or ROLE_LABELS.get(role_enum, role_enum.value))
    dept_code = str(user.department_code or resolve_user_department_code(user.department))
    return {
        "username": str(user.username or ""),
        "display_name": str(user.name or user.username or ""),
        "role": role_enum.value,
        "role_label": role_label,
        "department": str(user.department or ""),
        "department_code": dept_code,
    }


def _query_demo_identities(db: Session) -> List[Dict[str, str]]:
    seed_demo_users(db)
    users = db.query(User).filter(User.username.in_(DEMO_ACCOUNT_ORDER)).all()
    users.sort(key=lambda u: (_ORDER_INDEX.get(str(u.username or ""), len(_ORDER_INDEX)), u.id))
    return [serialize_demo_identity(u) for u in users if u.username]


def get_demo_identities(db: Optional[Session] = None) -> List[Dict[str, str]]:
    """Returns non-sensitive demo identity metadata from the users table."""
    if db is not None:
        return _query_demo_identities(db)
    with db_session.session_scope(db_session.SessionLocal) as session:
        return _query_demo_identities(session)


def _lookup_user_metadata(username: str, db: Optional[Session] = None) -> Dict[str, str]:
    """Looks up non-sensitive user metadata from DB when JWT claims omit optional fields."""
    def _fetch(session: Session) -> Dict[str, str]:
        user = session.query(User).filter(User.username == username).first()
        if user is None:
            seed_demo_users(session)
            user = session.query(User).filter(User.username == username).first()
        return serialize_demo_identity(user) if user is not None else {}

    try:
        if db is not None:
            return _fetch(db)
        with db_session.session_scope(db_session.SessionLocal) as session:
            return _fetch(session)
    except Exception:
        return {}


def resolve_user_from_token(token: str, db: Optional[Session] = None) -> UserPayload:
    """Decodes a raw JWT token string and builds a validated UserPayload."""
    payload = decode_access_token(token)
    if not payload or "sub" not in payload or "role" not in payload:
        raise AuthenticationError("Invalid or expired JWT access token")

    try:
        role_enum = RoleEnum(payload["role"])
    except ValueError as exc:
        raise AuthenticationError("Invalid user role in access token") from exc

    username = str(payload["sub"])
    has_all_claims = all(
        payload.get(k) for k in ("display_name", "department", "department_code", "role_label")
    )
    db_user = {} if has_all_claims else _lookup_user_metadata(username, db=db)

    display_name = payload.get("display_name") or db_user.get("display_name") or username
    department = payload.get("department") or db_user.get("department") or "General"
    department_code = (
        payload.get("department_code")
        or db_user.get("department_code")
        or resolve_user_department_code(department)
    )
    role_label = payload.get("role_label") or db_user.get("role_label") or ROLE_LABELS.get(role_enum, role_enum.value)

    return UserPayload(
        username=username,
        display_name=display_name,
        role=role_enum,
        department=department,
        department_code=str(department_code),
        role_label=role_label,
    )


def _extract_user_from_header(authorization: str) -> UserPayload:
    """Parses Bearer JWT Authorization header and builds a validated UserPayload."""
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise AuthenticationError("Invalid Authorization header format. Expected 'Bearer <token>'")

    return resolve_user_from_token(parts[1])


async def get_current_user(authorization: Optional[str] = Header(None)) -> UserPayload:
    """Extracts and verifies JWT token from Authorization header."""
    if not authorization:
        raise AuthenticationError("Authorization header is missing")

    return _extract_user_from_header(authorization)


async def get_optional_current_user(authorization: Optional[str] = Header(None)) -> Optional[UserPayload]:
    """Extracts JWT user if Authorization header is provided; returns None when absent."""
    if not authorization:
        return None

    return _extract_user_from_header(authorization)


def has_required_role(
    user: Union[UserPayload, Mapping[str, object], RoleEnum, str, None],
    required_roles: Sequence[Union[RoleEnum, str]],
) -> bool:
    """Non-FastAPI RBAC check helper; empty required_roles always allows access."""
    allowed = {
        (r.value if isinstance(r, RoleEnum) else str(r)).strip().lower()
        for r in (required_roles or ())
        if (r.value if isinstance(r, RoleEnum) else str(r)).strip()
    }
    if not allowed:
        return True

    role_raw: object = None
    if isinstance(user, UserPayload):
        role_raw = user.role.value
    elif isinstance(user, RoleEnum):
        role_raw = user.value
    elif isinstance(user, Mapping):
        role_raw = user.get("role")
    elif isinstance(user, str):
        role_raw = user
    elif user is None:
        return False

    if isinstance(role_raw, RoleEnum):
        norm_role = role_raw.value.strip().lower()
    elif isinstance(role_raw, str):
        norm_role = role_raw.strip().lower()
    else:
        return False

    if not norm_role:
        return False
    return norm_role in allowed


def require_role(allowed_roles: List[RoleEnum]):
    """Factory dependency for RBAC role checking."""
    async def role_checker(current_user: UserPayload = Depends(get_current_user)) -> UserPayload:
        if current_user.role not in allowed_roles:
            raise PermissionDeniedError(
                f"User role '{current_user.role.value}' is not authorized. Required: {[r.value for r in allowed_roles]}"
            )
        return current_user

    return role_checker
