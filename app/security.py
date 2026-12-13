"""Production security middleware."""
from __future__ import annotations

import re
import secrets

from fastapi import Request
from fastapi.responses import Response

CSRF_EXEMPT = {"/login", "/logout"}


async def csrf_middleware(request: Request, call_next):
    from app.config import get_settings

    settings = get_settings()
    enabled = bool(settings.csrf_enabled)
    token = request.session.get("_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["_csrf"] = token

    if enabled and request.method in ("POST", "PUT", "PATCH", "DELETE") and request.url.path not in CSRF_EXEMPT:
        submitted = request.headers.get("x-csrf-token")
        if not submitted:
            content_type = request.headers.get("content-type", "")
            if "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
                form = await request.form()
                submitted = form.get("csrf_token")
        if not submitted or not secrets.compare_digest(str(submitted), token):
            return Response("CSRF validation failed", status_code=403)

    response = await call_next(request)
    content_type = response.headers.get("content-type", "")
    if enabled and "text/html" in content_type:
        body = b""
        async for chunk in response.body_iterator:
            body += chunk if isinstance(chunk, bytes) else chunk.encode()
        body = body.replace(
            b'<head>',
            f'<head><meta name="csrf-token" content="{token}">'.encode(),
        )
        body = re.sub(
            rb"(<form\b[^>]*>)",
            rb'\1<input type="hidden" name="csrf_token" value="' + token.encode() + rb'">',
            body,
            flags=re.IGNORECASE,
        )
        headers = dict(response.headers)
        headers.pop("content-length", None)
        return Response(content=body, status_code=response.status_code, headers=headers,
                        media_type=response.media_type, background=response.background)
    return response
