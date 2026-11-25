"""Límite de tamaño del cuerpo, cabeceras de seguridad y CORS restrictivo."""

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import RequestResponseEndpoint
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.errors import PayloadTooLarge

# Swagger UI y ReDoc cargan scripts desde un CDN: la CSP estricta los rompería.
_DOCS_PATHS = ("/docs", "/redoc")

_STRICT_CSP = "default-src 'none'; frame-ancestors 'none'"


class BodySizeLimitMiddleware:
    """Rechaza con 413 los cuerpos mayores que `max_bytes`.

    Revisa Content-Length y además cuenta los bytes recibidos, por si el cuerpo llega en
    trozos (chunked) o con un Content-Length falso. La excepción se lanza al leer el
    cuerpo; FastAPI la deja pasar (es HTTPException) y el manejador responde 413 con el
    formato de errores. Nota: el cuerpo se lee antes de autenticar, así que un cuerpo
    demasiado grande responde 413 antes que 401 (no revela ningún dato).
    """

    def __init__(self, app: ASGIApp, *, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = dict(scope["headers"]).get(b"content-length")
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            if declared is not None and declared.isdigit() and int(declared) > self.max_bytes:
                raise PayloadTooLarge()
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise PayloadTooLarge()
            return message

        await self.app(scope, limited_receive, send)


def install_middleware(app: FastAPI, *, frontend_origin: str, max_body_bytes: int) -> None:
    # Primero (capa más interna): las capas externas añaden cabeceras y CORS también al 413.
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=max_body_bytes)

    @app.middleware("http")
    async def security_headers(request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("Referrer-Policy", "no-referrer")
        path = request.url.path
        if not path.startswith(_DOCS_PATHS):
            headers.setdefault("Content-Security-Policy", _STRICT_CSP)
        if path.startswith("/auth"):
            # Respuestas con tokens o datos de identidad: que nadie las guarde en caché.
            headers["Cache-Control"] = "no-store"
            headers["Pragma"] = "no-cache"
        # Sin HSTS: en local no hay HTTPS. Al publicar detrás de HTTPS, agregarlo.
        return response

    # CORS se agrega al final para que sea la capa externa y cubra también los errores.
    # El token viaja en la cabecera Authorization, no en cookies: allow_credentials=False.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[frontend_origin],
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["Retry-After", "Location"],
        allow_credentials=False,
    )
