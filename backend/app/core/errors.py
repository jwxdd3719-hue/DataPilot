"""统一错误码与错误响应（开发文档 §15）。响应体一律 {error: {code, message}}。"""
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

# §15 错误码全集（+ D-008 的 INTERNAL 兜底）
AUTH_INVALID = "AUTH_INVALID"
AUTH_FORBIDDEN = "AUTH_FORBIDDEN"
NOT_FOUND = "NOT_FOUND"
VALIDATION = "VALIDATION"
UPLOAD_TOO_LARGE = "UPLOAD_TOO_LARGE"
PLAN_NOT_CONFIRMABLE = "PLAN_NOT_CONFIRMABLE"
EXEC_TIMEOUT = "EXEC_TIMEOUT"
EXEC_FAILED = "EXEC_FAILED"
DEPS_STALE = "DEPS_STALE"
RUN_CONFLICT = "RUN_CONFLICT"
INTERNAL = "INTERNAL"


class AppError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        self.status_code = status_code
        self.code = code
        self.message = message
        super().__init__(message)


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(RequestValidationError)  # D-011：422 → 400 统一格式
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={"error": {"code": VALIDATION, "message": str(exc.errors()[:3])}},
        )

    @app.exception_handler(Exception)
    async def _internal_error(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={"error": {"code": INTERNAL, "message": str(exc)}},
        )
