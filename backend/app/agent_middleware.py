"""ASGI middleware: Host allowlist + Origin/Bearer gates for Local OCR Agent."""

from __future__ import annotations

from typing import Callable

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from .agent_security import (
    classify_origin,
    host_allowed,
    pairing_start_allowed_origin,
    public_paths,
    verify_bearer_token,
)


class AgentSecurityMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._public = public_paths()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive=receive)
        path = request.url.path
        method = request.method.upper()

        if method == "OPTIONS":
            await self.app(scope, receive, send)
            return

        host = request.headers.get("host")
        if not host_allowed(host):
            response = JSONResponse(
                {"detail": "Host not allowed for Local OCR Agent."},
                status_code=400,
            )
            await response(scope, receive, send)
            return

        origin = request.headers.get("origin")
        origin_class = classify_origin(origin)
        authorization = request.headers.get("authorization")

        # Pairing start: only local UI / same-machine tools (no Origin), never Vercel.
        if path == "/api/agent/pairing/start":
            if not pairing_start_allowed_origin(origin_class):
                response = JSONResponse(
                    {"detail": "Pairing codes must be started on the local agent PC."},
                    status_code=403,
                )
                await response(scope, receive, send)
                return
            await self.app(scope, receive, send)
            return

        # Session restore: Vercel Origin only (handler also requires loopback Host).
        if path == "/api/agent/session/restore":
            if origin_class != "operations":
                response = JSONResponse(
                    {"detail": "Session restore is only allowed from the operations site."},
                    status_code=403,
                )
                await response(scope, receive, send)
                return
            await self.app(scope, receive, send)
            return

        if (
            path in self._public
            or path.startswith("/docs")
            or path.startswith("/redoc")
            or path.startswith("/agent/")
        ):
            # /agent/* HTML helpers are loopback-only via Host allowlist.
            await self.app(scope, receive, send)
            return

        # Operations (Vercel): Bearer required.
        if origin_class == "operations":
            if not verify_bearer_token(authorization):
                response = JSONResponse(
                    {
                        "detail": "Local Agent pairing required. Open pairing on this PC and enter the code on the website.",
                        "code": "pairing_required",
                    },
                    status_code=401,
                )
                await response(scope, receive, send)
                return
            await self.app(scope, receive, send)
            return

        # Local UI / LAN UI (lan mode): preserve existing no-token workflow.
        if origin_class in {"local_ui", "lan_ui"}:
            await self.app(scope, receive, send)
            return

        # Missing Origin: allow safe GETs from same machine tools; block mutating APIs
        # unless Authorization is valid (scripted clients with token).
        if origin_class == "missing":
            if method in {"GET", "HEAD"}:
                await self.app(scope, receive, send)
                return
            if verify_bearer_token(authorization):
                await self.app(scope, receive, send)
                return
            response = JSONResponse(
                {"detail": "Origin required for this request."},
                status_code=403,
            )
            await response(scope, receive, send)
            return

        response = JSONResponse(
            {"detail": "Origin not allowed."},
            status_code=403,
        )
        await response(scope, receive, send)


def install_agent_middleware(app: Callable) -> None:
    app.add_middleware(AgentSecurityMiddleware)
