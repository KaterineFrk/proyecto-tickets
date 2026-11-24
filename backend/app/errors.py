"""Formato único de errores: {"error": {"code", "message", "details"?}}.

- Las respuestas 422 NO repiten el valor enviado (FastAPI por defecto incluye "input",
  lo que devolvería, por ejemplo, la contraseña).
- Los 500 responden un mensaje genérico, sin traza.
"""

import logging
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("app.errors")


class ErrorDetail(BaseModel):
    campo: str
    mensaje: str


class ErrorBody(BaseModel):
    code: str
    message: str
    details: list[ErrorDetail] | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody


class ApiError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers


# --- Errores comunes. Orden de validación del reto: 401 → 404 → 403 → 409. ---


def unauthorized() -> ApiError:
    return ApiError(
        status.HTTP_401_UNAUTHORIZED,
        "no_autenticado",
        "Autenticación requerida o inválida.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def forbidden() -> ApiError:
    """El recurso está en tu ámbito (o la acción no apunta a uno), pero tu rol no lo permite."""
    return ApiError(status.HTTP_403_FORBIDDEN, "sin_permiso", "No tienes permiso para esta acción.")


def not_found() -> ApiError:
    """Recurso inexistente o fuera de tu organización/credencial: siempre 404, sin confirmar
    que existe, sea cual sea el rol."""
    return ApiError(status.HTTP_404_NOT_FOUND, "no_encontrado", "Recurso no encontrado.")


def _body(code: str, message: str, details: list[dict[str, str]] | None = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    return {"error": error}


_HTTP_CODES = {
    401: ("no_autenticado", "Autenticación requerida o inválida."),
    403: ("sin_permiso", "No tienes permiso para esta acción."),
    404: ("no_encontrado", "Recurso no encontrado."),
    405: ("metodo_no_permitido", "Método no permitido."),
}


def _field_name(loc: tuple[Any, ...]) -> str:
    parts = [str(p) for p in loc if p not in ("body", "query", "path", "header")]
    return ".".join(parts) or "body"


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error_handler(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code, content=_body(exc.code, exc.message), headers=exc.headers
        )

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {"campo": _field_name(tuple(err.get("loc", ()))), "mensaje": str(err.get("msg", ""))}
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=_body("datos_invalidos", "Los datos enviados no son válidos.", details),
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code, message = _HTTP_CODES.get(exc.status_code, ("error_http", "Error en la solicitud."))
        return JSONResponse(
            status_code=exc.status_code,
            content=_body(code, message),
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(Exception)
    async def unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Error no controlado en %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=_body("error_interno", "Ocurrió un error inesperado."),
        )


def error_responses(*codes: int) -> dict[int | str, dict[str, Any]]:
    """Documenta en OpenAPI las respuestas de error de un endpoint."""
    return {code: {"model": ErrorResponse} for code in codes}
