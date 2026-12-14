"""Current-user route used by the frontend to decide which screens to show."""
from uuid import UUID
from fastapi import APIRouter
from pydantic import BaseModel
from app.api.deps import CurrentUser
router = APIRouter()
class UserOut(BaseModel):
    id: UUID
    email: str
    name: str
    role: str
@router.get("/me", response_model=UserOut)
def get_me(user: CurrentUser):
    return UserOut(id=user.id, email=user.email, name=user.name, role=user.role.value)
