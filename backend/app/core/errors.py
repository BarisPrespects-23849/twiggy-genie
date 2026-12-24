"""One error shape for every API response: {"error": {"code", "message", ...}}."""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import TimeoutError as NoConnection


class AppError(Exception):
    def __init__(
        self, status: int, code: str, message: str, headers: dict[str, str] | None = None, **details: Any
    ) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.headers, self.details = (
            status,
            code,
            message,
            headers,
            details,
        )


def busy() -> AppError:
    """Too many requests at once. This one did nothing and can be sent again."""
    return AppError(
        503,
        "SERVER_BUSY",
        "Twiggy is very busy right now. Try again in a moment.",
        headers={"Retry-After": "1"},
    )


def _error_body(code: str, message: str, **details: Any) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, **details}}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            _error_body(exc.code, exc.message, **exc.details), exc.status, headers=exc.headers
        )

    @app.exception_handler(NoConnection)
    async def _no_connection(request: Request, _: NoConnection) -> JSONResponse:
        return await _app_error(request, busy())

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [
            {"field": ".".join(str(p) for p in e["loc"] if p != "body"), "message": e["msg"]}
            for e in exc.errors()
        ]
        return JSONResponse(_error_body("VALIDATION_ERROR", "The request is not valid.", fields=fields), 422)
