"""JWT / 密码哈希 / 当前用户与 ownership 依赖（AC-34）。"""
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from passlib.context import CryptContext
from sqlalchemy.orm import Session

from app.config import settings
from app.core.errors import AUTH_INVALID, NOT_FOUND, AppError
from app.db import models
from app.db.base import get_db

_pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")
_bearer = HTTPBearer(auto_error=False)

JWT_ALGORITHM = "HS256"
JWT_EXPIRE_DAYS = 7  # D-009


def hash_password(password: str) -> str:
    return _pwd.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    return _pwd.verify(password, hashed)


def create_token(user_id: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {"sub": user_id, "iat": now, "exp": now + timedelta(days=JWT_EXPIRE_DAYS)}
    return jwt.encode(payload, settings.secret_key, algorithm=JWT_ALGORITHM)


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> models.User:
    if creds is None:
        raise AppError(401, AUTH_INVALID, "未登录")
    try:
        payload = jwt.decode(creds.credentials, settings.secret_key, algorithms=[JWT_ALGORITHM])
    except jwt.PyJWTError:
        raise AppError(401, AUTH_INVALID, "登录已失效")
    user = db.get(models.User, str(payload.get("sub", "")))
    if user is None:
        raise AppError(401, AUTH_INVALID, "登录已失效")
    return user


def owned_project(
    pid: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> models.Project:
    """ownership 校验依赖（AC-34）：不存在与无权限统一 404，不泄露存在性。"""
    project = db.get(models.Project, pid)
    if project is None or project.user_id != user.id:
        raise AppError(404, NOT_FOUND, "项目不存在")
    return project
