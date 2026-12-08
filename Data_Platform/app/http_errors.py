"""Request identifiers and the v1 error contract, including FastAPI's detail field."""

import logging
from contextvars import ContextVar
from http import HTTPStatus
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

request_id: ContextVar[str | None] = ContextVar("request_id", default=None)


def error_response(status: int, message: str, detail, headers=None) -> JSONResponse:
    return JSONResponse(
        {
            "code": HTTPStatus(status).name.lower(),
            "message": message,
            "detail": detail,
            "request_id": request_id.get(),
        },
        status_code=status,
        headers=headers,
    )


def install_error_contract(app: FastAPI) -> None:
    @app.middleware("http")
    async def trace(request: Request, call_next):
        identifier = str(uuid4())
        token = request_id.set(identifier)
        try:
            try:
                response = await call_next(request)
            except Exception as error:
                logging.getLogger(__name__).error(
                    "Request %s failed with %s", identifier, type(error).__name__
                )
                response = error_response(500, "Internal server error", "Internal server error")
            response.headers["X-Request-ID"] = identifier
            return response
        finally:
            request_id.reset(token)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException):
        return error_response(error.status_code, str(error.detail), error.detail, error.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError):
        details = [{k: issue[k] for k in ("loc", "msg", "type")} for issue in error.errors()]
        return error_response(422, "Invalid request", details)
