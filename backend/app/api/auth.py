"""认证端点（§9.1：register / login / me）。"""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AUTH_INVALID, VALIDATION, AppError
from app.core.security import create_token, get_current_user, hash_password, verify_password
from app.db import models
from app.db.base import get_db
from app.schemas.auth import AuthOut, LoginIn, RegisterIn

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", response_model=AuthOut, status_code=201)
def register(body: RegisterIn, db: Session = Depends(get_db)) -> AuthOut:
    exists = db.scalar(select(models.User.id).where(models.User.email == body.email))
    if exists:
        raise AppError(400, VALIDATION, "邮箱已被注册")
    user = models.User(email=body.email, password_hash=hash_password(body.password))
    db.add(user)
    db.commit()
    db.refresh(user)
    return AuthOut(token=create_token(user.id), user=user)


@router.post("/login", response_model=AuthOut)
def login(body: LoginIn, db: Session = Depends(get_db)) -> AuthOut:
    user = db.scalar(select(models.User).where(models.User.email == body.email))
    if user is None or not verify_password(body.password, user.password_hash):
        raise AppError(401, AUTH_INVALID, "邮箱或密码错误")
    return AuthOut(token=create_token(user.id), user=user)


@router.get("/me")
def me(user: models.User = Depends(get_current_user)) -> dict:
    return {"id": user.id, "email": user.email, "created_at": user.created_at}
