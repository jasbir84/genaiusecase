"""Current-user route used by the frontend to decide which screens to show."""
from uuid import UUID
from fastapi import APIRouter, Request
from pydantic import BaseModel
from app.api.deps import CurrentUser
from app.services.access_control import Role
router = APIRouter()
class UserOut(BaseModel):
    id: UUID
    email: str
    name: str
    role: str
@router.get("/me", response_model=UserOut)
def get_me(user: CurrentUser):
    return UserOut(id=user.id, email=user.email, name=user.name, role=user.role.value)

class UserSummary(BaseModel):
    """Enough to pick an assignee. Email and role are shown to Administrators only."""
    id: UUID
    name: str
    email: str | None = None
    role: str | None = None
@router.get("/users", response_model=list[UserSummary], response_model_exclude_none=True)
def list_users(user: CurrentUser, request: Request):
    admin = user.role is Role.ADMIN
    return [UserSummary(id=u.id, name=u.name, email=u.email if admin else None,
                        role=u.role.value if admin else None)
            for u in request.app.state.user_repository.list_users()]
