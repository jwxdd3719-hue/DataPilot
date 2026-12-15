"""认证模型。EmailField 用正则校验（D-015：不引入 §17 清单外的 email-validator）。"""
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

EmailField = Annotated[str, Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", examples=["user@example.com"])]


class RegisterIn(BaseModel):
    email: EmailField
    password: str = Field(min_length=8, max_length=128)  # D-009：≥ 8 位


class LoginIn(BaseModel):
    email: EmailField
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    created_at: datetime


class AuthOut(BaseModel):
    token: str
    user: UserOut
