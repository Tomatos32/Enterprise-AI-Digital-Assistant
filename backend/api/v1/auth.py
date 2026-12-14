"""Authentication Router for JWT Token Issuance, Registration, Profile & Dev Role Switching."""

import re
from typing import Optional
import uuid
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.security import create_access_token, get_password_hash, verify_password
from backend.core.rbac import (
    RoleEnum,
    UserPayload,
    get_current_user,
    get_demo_identities,
    require_role,
    serialize_demo_identity,
)
from backend.core.exceptions import AppException, AuthenticationError, PermissionDeniedError, StandardResponse
from backend.db.seed import DEMO_ACCOUNT_ORDER, seed_demo_users
from backend.db.session import get_db
from backend.models.user import User

router = APIRouter()

_USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")
_DEMO_USERNAMES_LOWER = {name.lower() for name in DEMO_ACCOUNT_ORDER}


class LoginRequest(BaseModel):
    username: str
    password: str


class RegisterRequest(BaseModel):
    username: str
    password: str


class RoleSwitchRequest(BaseModel):
    username: Optional[str] = None
    role: Optional[RoleEnum] = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    username: str
    display_name: str
    department: str
    department_code: str
    role_label: str


def _ensure_demo_switching_enabled() -> None:
    """Allows quick demo role switching only in development/test or mock-enabled deployments."""
    if settings.ENVIRONMENT not in ("development", "test") and not settings.USE_MOCK_SYSTEMS:
        raise PermissionDeniedError("Quick demo role switching is disabled in production mode")


def _issue_token_response(user: User) -> TokenResponse:
    """Builds signed JWT access token and standardized non-sensitive user identity payload."""
    identity = serialize_demo_identity(user)
    token_data = {
        "sub": identity["username"],
        "role": identity["role"],
        "department": identity["department"],
        "department_code": identity["department_code"],
        "display_name": identity["display_name"],
        "role_label": identity["role_label"],
    }
    access_token = create_access_token(data=token_data)
    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        role=identity["role"],
        username=identity["username"],
        display_name=identity["display_name"],
        department=identity["department"],
        department_code=identity["department_code"],
        role_label=identity["role_label"],
    )


@router.post("/login", response_model=StandardResponse)
def login(body: LoginRequest, db: Session = Depends(get_db)):
    """Authenticates user against MySQL users table and issues JWT access token."""
    clean_username = body.username.strip()
    user: Optional[User] = None
    if clean_username:
        user = (
            db.query(User)
            .filter(User.username.isnot(None), User.username == clean_username)
            .first()
        )
        if user is None or not user.hashed_password:
            seed_demo_users(db)
            user = (
                db.query(User)
                .filter(User.username.isnot(None), User.username == clean_username)
                .first()
            )
    if not user or not user.hashed_password or not verify_password(body.password, user.hashed_password):
        raise AuthenticationError("Invalid username or password")

    token_resp = _issue_token_response(user)
    return StandardResponse(data=token_resp.model_dump())


@router.post("/register", response_model=StandardResponse)
def register(body: RegisterRequest, db: Session = Depends(get_db)):
    """Registers a new standard employee account in the MySQL users table."""
    clean_username = body.username.strip()
    if len(clean_username) < 3 or len(clean_username) > 64:
        raise AppException("用户名长度需在 3 到 64 个字符之间", code=400)
    if not _USERNAME_PATTERN.fullmatch(clean_username):
        raise AppException("用户名仅支持字母、数字、下划线、点或连字符", code=400)
    if len(body.password) < 6 or len(body.password) > 128:
        raise AppException("密码长度需在 6 到 128 个字符之间", code=400)
    if len(body.password.encode("utf-8")) > 72:
        raise AppException("密码长度超出安全限制（UTF-8 编码不超过 72 字节）", code=400)

    seed_demo_users(db)

    if clean_username.lower() in _DEMO_USERNAMES_LOWER:
        raise AppException("用户名已存在，请更换其他用户名", code=409)

    existing = db.query(User).filter(User.username == clean_username).first()
    if existing is not None:
        raise AppException("用户名已存在，请更换其他用户名", code=409)

    user = User(
        employee_id=f"EMP-REG-{uuid.uuid4().hex[:10].upper()}",
        name=clean_username,
        department="综合事务部",
        department_code="IT",
        title="企业员工",
        rank="P5",
        email=f"{clean_username}.{uuid.uuid4().hex[:6]}@company.local",
        status="Active",
        username=clean_username,
        hashed_password=get_password_hash(body.password),
        role=RoleEnum.EMPLOYEE.value,
        role_label="普通员工",
    )
    try:
        db.add(user)
        db.commit()
        db.refresh(user)
    except IntegrityError as exc:
        db.rollback()
        raise AppException("用户名已存在，请更换其他用户名", code=409) from exc

    return StandardResponse(
        data={
            "username": user.username,
            "display_name": user.name,
            "role": user.role,
            "role_label": user.role_label,
            "department": user.department,
            "department_code": user.department_code,
        }
    )


@router.get("/identities", response_model=StandardResponse)
def list_demo_identities(db: Session = Depends(get_db)):
    """Returns non-sensitive demo identities from users table for quick role switching."""
    _ensure_demo_switching_enabled()
    return StandardResponse(data=get_demo_identities(db))


@router.post("/switch-role", response_model=StandardResponse)
def switch_demo_role(body: RoleSwitchRequest, db: Session = Depends(get_db)):
    """Issues a valid JWT token for a target demo identity in dev/demo mode."""
    _ensure_demo_switching_enabled()

    if body.username is not None and body.username != "":
        clean_username = body.username.strip()
        if clean_username not in DEMO_ACCOUNT_ORDER:
            raise AppException("Requested demo identity not found", code=404)

    def _find_target_user() -> Optional[User]:
        if body.username:
            clean_username = body.username.strip()
            if clean_username not in DEMO_ACCOUNT_ORDER:
                return None
            return (
                db.query(User)
                .filter(User.username == clean_username)
                .first()
            )
        if body.role:
            canonical = (
                db.query(User)
                .filter(
                    User.username == body.role.value,
                    User.username.in_(DEMO_ACCOUNT_ORDER),
                    User.role == body.role.value,
                )
                .first()
            )
            if canonical is not None:
                return canonical
            return (
                db.query(User)
                .filter(User.username.in_(DEMO_ACCOUNT_ORDER), User.role == body.role.value)
                .order_by(User.id.asc())
                .first()
            )
        return None

    target_user = _find_target_user()
    if target_user is None:
        seed_demo_users(db)
        target_user = _find_target_user()

    if not target_user:
        raise AppException("Requested demo identity not found", code=404)

    token_resp = _issue_token_response(target_user)
    return StandardResponse(data=token_resp.model_dump())


@router.get("/me", response_model=StandardResponse)
async def get_my_profile(current_user: UserPayload = Depends(get_current_user)):
    """Returns profile of currently authenticated user."""
    return StandardResponse(data=current_user.model_dump())


@router.get("/admin-only", response_model=StandardResponse)
async def admin_only_endpoint(current_user: UserPayload = Depends(require_role([RoleEnum.ADMIN]))):
    """Protected endpoint for Admin role only."""
    return StandardResponse(data={"message": f"Welcome Admin {current_user.username}"})
