"""Formato único de errores: {"error": {"code", "message", "details"?}}.

- Las respuestas 422 NO repiten el valor enviado (FastAPI por defecto incluye "input",
  lo que devolvería, por ejemplo, la contraseña).
- Los 500 responden un mensaje genérico, sin traza.
- Los errores de la base de datos nunca llegan al cliente con su texto: conexión caída o
  espera de bloqueo vencida (1205) → 503 genérico; cualquier otro → 500 genérico.

Códigos que el reto no regula (documentados en OpenAPI): 413 (cuerpo demasiado grande),
429 (demasiados intentos o peticiones) y 503 (base de datos no disponible).
"""

import logging
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import InterfaceError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.db import mysql_error_code

logger = logging.getLogger("app.errors")


class ErrorDetail(BaseModel):
    campo: str
    mensaje: str


class ErrorBody(BaseModel):
    code: str
    message: str
    details: list[ErrorDetail] | None = None
    # Datos estructurados opcionales, p. ej. {"assignee": {"id", "full_name"}} en el 409
    # de una toma perdida (el reto pide informar quién es el responsable).
    data: dict[str, Any] | None = None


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
        details: list[dict[str, str]] | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers
        self.details = details
        self.data = data


class PayloadTooLarge(StarletteHTTPException):
    """Cuerpo mayor que el límite. Hereda de HTTPException porque FastAPI convierte en 400
    cualquier otra excepción lanzada mientras lee el cuerpo."""

    def __init__(self) -> None:
        super().__init__(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)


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


def conflict(code: str, message: str, *, data: dict[str, Any] | None = None) -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, code, message, data=data)


def invalid_field(field: str, message: str) -> ApiError:
    """422 con el mismo formato que la validación de Pydantic, sin repetir el valor."""
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_ENTITY,
        "datos_invalidos",
        "Los datos enviados no son válidos.",
        details=[{"campo": field, "mensaje": message}],
    )


def too_many_requests(code: str, message: str, retry_after: int) -> ApiError:
    return ApiError(
        status.HTTP_429_TOO_MANY_REQUESTS, code, message, headers={"Retry-After": str(retry_after)}
    )


def _body(
    code: str,
    message: str,
    details: list[dict[str, str]] | None = None,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    if data is not None:
        error["data"] = data
    return {"error": error}


_HTTP_CODES = {
    401: ("no_autenticado", "Autenticación requerida o inválida."),
    403: ("sin_permiso", "No tienes permiso para esta acción."),
    404: ("no_encontrado", "Recurso no encontrado."),
    405: ("metodo_no_permitido", "Método no permitido."),
    413: ("cuerpo_demasiado_grande", "El cuerpo de la petición supera el tamaño máximo."),
}

_DB_UNAVAILABLE = ("base_no_disponible", "El servicio no está disponible. Intenta de nuevo.")

# Errores de MariaDB/PyMySQL que significan "no disponible ahora": espera de bloqueo
# vencida, deadlock tras el reintento, demasiadas conexiones y conexión perdida o rechazada.
_DB_UNAVAILABLE_CODES = {1205, 1213, 1040, 2002, 2003, 2006, 2013, 2055}


def _field_name(loc: tuple[Any, ...]) -> str:
    parts = [str(p) for p in loc if p not in ("body", "query", "path", "header")]
    return ".".join(parts) or "body"


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error_handler(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_body(exc.code, exc.message, exc.details, exc.data),
            headers=exc.headers,
        )

    async def database_unavailable(request: Request, exc: Exception) -> JSONResponse:
        code = mysql_error_code(exc)
        unavailable = (
            isinstance(exc, InterfaceError)
            or getattr(exc, "connection_invalidated", False)
            or code in _DB_UNAVAILABLE_CODES
        )
        # Solo la clase y el código de MariaDB: el texto del motor puede contener datos.
        logger.error(
            "Error de base de datos en %s %s: %s código=%s",
            request.method, request.url.path, type(exc).__name__, code,
        )
        if not unavailable:  # p. ej. una CHECK violada (4025) sería un error de programación
            return JSONResponse(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                content=_body("error_interno", "Ocurrió un error inesperado."),
            )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content=_body(*_DB_UNAVAILABLE)
        )

    # Conexión caída, servidor no disponible o espera de bloqueo vencida (1205).
    app.add_exception_handler(OperationalError, database_unavailable)
    app.add_exception_handler(InterfaceError, database_unavailable)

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
