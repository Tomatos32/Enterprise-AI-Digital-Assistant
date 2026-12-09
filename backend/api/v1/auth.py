"""Authentication Router for JWT Token Issuance, Profile & Dev Role Switching."""

from typing import Optional
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.security import verify_password, create_access_token
from backend.core.rbac import (
    RoleEnum,
    UserPayload,
    get_current_user,
    get_demo_identities,
    require_role,
    serialize_demo_identity,
)
from backend.core.exceptions import AppException, AuthenticationError, PermissionDeniedError, StandardResponse
from backend.db.seed import seed_demo_users
from backend.db.session import get_db
from backend.models.user import User

router = APIRouter()


class LoginRequest(BaseModel):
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


@router.get("/identities", response_model=StandardResponse)
def list_demo_identities(db: Session = Depends(get_db)):
    """Returns non-sensitive demo identities from users table for quick role switching."""
    _ensure_demo_switching_enabled()
    return StandardResponse(data=get_demo_identities(db))


@router.post("/switch-role", response_model=StandardResponse)
def switch_demo_role(body: RoleSwitchRequest, db: Session = Depends(get_db)):
    """Issues a valid JWT token for a target demo identity in dev/demo mode."""
    _ensure_demo_switching_enabled()

    def _find_target_user() -> Optional[User]:
        if body.username:
            clean_username = body.username.strip()
            if clean_username:
                return (
                    db.query(User)
                    .filter(User.username.isnot(None), User.username == clean_username)
                    .first()
                )
            return None
        if body.role:
            canonical = (
                db.query(User)
                .filter(User.username == body.role.value, User.role == body.role.value)
                .first()
            )
            if canonical is not None:
                return canonical
            return (
                db.query(User)
                .filter(User.username.isnot(None), User.role == body.role.value)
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
