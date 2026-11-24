"""Cabeceras de seguridad y CORS restrictivo."""

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import RequestResponseEndpoint

# Swagger UI y ReDoc cargan scripts desde un CDN: la CSP estricta los rompería.
_DOCS_PATHS = ("/docs", "/redoc")

_STRICT_CSP = "default-src 'none'; frame-ancestors 'none'"


def install_middleware(app: FastAPI, *, frontend_origin: str) -> None:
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
        expose_headers=["Retry-After"],
        allow_credentials=False,
    )
