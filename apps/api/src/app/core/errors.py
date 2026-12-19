from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException


class Problem(BaseModel):
    """Error body, RFC 9457 style. Every error response has this shape."""

    type: str
    title: str
    status: int
    detail: str | None = None
    errors: list[Any] | None = None


class AppError(Exception):
    """Base class for errors the app raises on purpose."""

    status: int = 500
    type: str = "internal_error"
    title: str = "Internal server error"

    def __init__(self, detail: str | None = None) -> None:
        super().__init__(detail or self.title)
        self.detail = detail


class NotFoundError(AppError):
    status = 404
    type = "not_found"
    title = "Not found"


def problem_response(problem: Problem, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(
        problem.model_dump(exclude_none=True),
        status_code=problem.status,
        headers=headers,
        media_type="application/problem+json",
    )


# Error Handlers


async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
    return problem_response(
        Problem(type=exc.type, title=exc.title, status=exc.status, detail=exc.detail)
    )


async def http_error_handler(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
    try:
        phrase = HTTPStatus(exc.status_code).phrase
    except ValueError:  # a code with no standard phrase, e.g. 499
        phrase = "Client error" if exc.status_code < 500 else "Server error"
    # FastAPI's HTTPException allows a non-str detail (e.g. a dict); Problem.detail is a string.
    detail = str(exc.detail) if exc.detail and exc.detail != phrase else None
    return problem_response(
        Problem(
            type=phrase.lower().replace(" ", "_"),
            title=phrase,
            status=exc.status_code,
            detail=detail,
        ),
        headers=exc.headers,
    )


async def validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
    return problem_response(
        Problem(
            type="validation_error",
            title="Invalid request",
            status=422,
            errors=jsonable_encoder(exc.errors()),
        )
    )


async def unhandled_error_handler(_request: Request, _exc: Exception) -> JSONResponse:
    # Starlette re-raises the exception after this response, so uvicorn still logs the traceback.
    return problem_response(
        Problem(type="internal_error", title="Internal server error", status=500)
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, app_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(Exception, unhandled_error_handler)
