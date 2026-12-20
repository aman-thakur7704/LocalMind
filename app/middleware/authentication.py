"""ASGI middleware for request IDs, security headers, size caps, and audit logs."""

import json
import logging
import time
from typing import Any
from uuid import uuid4

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.exceptions import error_envelope
from app.services.usage_service import UsageService

logger = logging.getLogger("localmind.http")

_BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})
_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cache-control", b"no-store"),
    (b"x-xss-protection", b"0"),
)


class RequestGuardrailMiddleware:
    """Applies request size limits, security headers, and metadata-only logging.

    Intentionally never reads or logs Authorization headers, raw API keys,
    prompt contents, or model outputs.
    """

    def __init__(self, app: ASGIApp, max_body_bytes: int) -> None:
        self._app = app
        self._max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        start = time.perf_counter()
        request_id = uuid4().hex
        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", "/"))

        state = scope.setdefault("state", {})
        state["request_id"] = request_id

        # Enforce request body size limit before FastAPI parses JSON.
        if method in _BODY_METHODS:
            content_length = _extract_content_length(scope)
            if content_length is not None and content_length > self._max_body_bytes:
                await self._send_payload_too_large(send, request_id)
                self._finalize(scope, method, path, 413, start, "payload_too_large")
                return

            body_bytes, too_large = await _read_body_bounded(receive, self._max_body_bytes)
            if too_large:
                await self._send_payload_too_large(send, request_id)
                self._finalize(scope, method, path, 413, start, "payload_too_large")
                return

            sent_body = False

            async def replay_receive() -> Message:
                nonlocal sent_body
                if not sent_body:
                    sent_body = True
                    return {"type": "http.request", "body": body_bytes, "more_body": False}
                return {"type": "http.disconnect"}

            receive_fn = replay_receive
        else:
            receive_fn = receive

        status_code = 500

        async def send_with_headers(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 500))
                headers = list(message.get("headers", []))
                existing = {k.lower() for k, _ in headers}
                for key, val in _SECURITY_HEADERS:
                    if key not in existing:
                        headers.append((key, val))
                headers.append((b"x-request-id", request_id.encode("ascii")))
                message["headers"] = headers
            await send(message)

        try:
            await self._app(scope, receive_fn, send_with_headers)
        finally:
            self._finalize(
                scope,
                method,
                path,
                status_code,
                start,
                state.get("error_code"),
            )

    async def _send_payload_too_large(self, send: Send, request_id: str) -> None:
        payload = json.dumps(
            error_envelope(
                f"Request body exceeds maximum allowed size of {self._max_body_bytes} bytes.",
                "invalid_request_error",
                "payload_too_large",
            )
        ).encode("utf-8")
        headers = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(payload)).encode("ascii")),
            (b"x-request-id", request_id.encode("ascii")),
            *_SECURITY_HEADERS,
        ]
        await send({"type": "http.response.start", "status": 413, "headers": headers})
        await send({"type": "http.response.body", "body": payload})

    def _finalize(
        self,
        scope: Scope,
        method: str,
        path: str,
        status_code: int,
        start_time: float,
        error_code: str | None,
    ) -> None:
        latency_ms = (time.perf_counter() - start_time) * 1000.0
        state: dict[str, Any] = scope.get("state", {})
        request_id = str(state.get("request_id", "unknown"))
        client_id = state.get("client_id")
        api_key_id = state.get("api_key_id")
        model_identifier = state.get("model_identifier")
        tool_name = state.get("tool_name")
        prompt_tokens = state.get("prompt_tokens")
        completion_tokens = state.get("completion_tokens")
        endpoint_label = str(state.get("endpoint_template") or path)[:128]

        # Log metadata only — never headers, credentials, or prompt contents.
        logger.info(
            "request_id=%s method=%s endpoint=%s status=%d latency_ms=%.2f client_id=%s key_id=%s model=%s tool=%s error=%s",
            request_id,
            method,
            endpoint_label,
            status_code,
            latency_ms,
            client_id or "-",
            api_key_id or "-",
            model_identifier or "-",
            tool_name or "-",
            error_code or "-",
        )

        # Persist usage metadata for all /v1/* gateway calls.
        if not path.startswith("/v1/"):
            return

        app = scope.get("app")
        session_factory = getattr(getattr(app, "state", None), "session_factory", None)
        if session_factory is None:
            return

        session = session_factory()
        try:
            UsageService(session).record_usage(
                request_id=request_id,
                client_id=client_id,
                api_key_id=api_key_id,
                endpoint=endpoint_label,
                method=method,
                model_identifier=model_identifier,
                tool_name=tool_name,
                status_code=status_code,
                latency_ms=latency_ms,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                error_code=error_code,
            )
        except Exception as exc:
            session.rollback()
            logger.warning(
                "Failed to persist usage log request_id=%s type=%s",
                request_id,
                type(exc).__name__,
            )
        finally:
            session.close()


def _extract_content_length(scope: Scope) -> int | None:
    for key, value in scope.get("headers", []):
        if key.lower() == b"content-length":
            try:
                parsed = int(value.decode("ascii").strip())
                return parsed if parsed >= 0 else None
            except (ValueError, UnicodeDecodeError):
                return None
    return None


async def _read_body_bounded(receive: Receive, max_bytes: int) -> tuple[bytes, bool]:
    chunks: list[bytes] = []
    total = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            break
        chunk = message.get("body", b"")
        if chunk:
            total += len(chunk)
            if total > max_bytes:
                return b"", True
            chunks.append(chunk)
        if not message.get("more_body", False):
            break
    return b"".join(chunks), False
