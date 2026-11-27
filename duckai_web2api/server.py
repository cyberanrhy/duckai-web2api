"""OpenAI-compatible HTTP layer for duck.ai."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from pathlib import Path

from aiohttp import web

from .browser import DuckBrowser, DuckError
from .models import STATIC_MODELS, resolve

log = logging.getLogger("duckai.server")

UI_HTML = (Path(__file__).resolve().parent / "ui.html").read_text(encoding="utf-8")


def _now() -> int:
    return int(time.time())


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _chars(content) -> int:
    """Rough size of a message's content, whatever shape it arrives in."""
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        return sum(len(p.get("text", "")) for p in content if isinstance(p, dict))
    return 0


def _error(status: int, message: str, code: str, err_type: str = "proxy_error") -> web.Response:
    return web.json_response(
        {"error": {"message": message, "type": err_type, "code": code}},
        status=status,
    )


class DuckApi:
    def __init__(self, config, browser: DuckBrowser):
        self.config = config
        self.browser = browser
        self.log = log

    def _dump_request(self, body: dict, chars: int) -> None:
        """Write the incoming request to the configured folder, for debugging prompts."""
        try:
            folder = Path(self.config.dump_requests)
            folder.mkdir(parents=True, exist_ok=True)
            name = f"req-{int(time.time() * 1000)}-{chars}.json"
            (folder / name).write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
            self.log.info("request dumped to %s", folder / name)
        except Exception as exc:
            self.log.warning("request dump failed: %s", exc)

    # -- auth --------------------------------------------------------------
    @web.middleware
    async def auth_middleware(self, request: web.Request, handler):
        if request.method == "OPTIONS":
            return web.Response(status=204, headers=self._cors())
        if self.config.api_key and request.path.startswith("/v1/"):
            header = request.headers.get("Authorization", "")
            token = header[7:].strip() if header.lower().startswith("bearer ") else ""
            if token != self.config.api_key:
                return _error(401, "Invalid API key", "invalid_api_key", "authentication_error")
        response = await handler(request)
        response.headers.update(self._cors())
        return response

    @staticmethod
    def _cors() -> dict:
        return {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "*",
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
        }

    # -- routes ------------------------------------------------------------
    async def health(self, request: web.Request) -> web.Response:
        return web.json_response({"status": "ok", "ready": self.browser._ready})

    async def index(self, request: web.Request) -> web.Response:
        return web.Response(text=UI_HTML, content_type="text/html")

    async def list_models(self, request: web.Request) -> web.Response:
        models = await self.browser.models() or STATIC_MODELS
        restricted = getattr(self.browser, "restricted_models", set())
        return web.json_response({
            "object": "list",
            "data": [{
                "id": m["id"],
                "object": "model",
                "created": 0,
                "owned_by": m.get("provider", "duckduckgo"),
                "name": m.get("name", m["id"]),
                "restricted": m["id"] in restricted,
            } for m in models],
        })

    async def chat_completions(self, request: web.Request) -> web.StreamResponse:
        try:
            body = await request.json()
        except Exception:
            return _error(400, "Body must be valid JSON", "invalid_json", "invalid_request_error")

        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            return _error(400, "'messages' must be a non-empty array", "invalid_messages", "invalid_request_error")

        known = await self.browser.models()
        model = resolve(body.get("model"), {m["id"] for m in known} or {m["id"] for m in STATIC_MODELS},
                        default=self.config.default_model)
        stream = bool(body.get("stream"))
        completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
        created = _now()
        prompt_chars = sum(_chars(m.get("content")) for m in messages)
        self.log.info("chat %s: %d messages, %d chars, stream=%s",
                      model, len(messages), prompt_chars, stream)
        if self.config.dump_requests:
            self._dump_request(body, prompt_chars)

        if not stream:
            try:
                text = await self.browser.chat(model, messages)
            except DuckError as exc:
                return _error(exc.status, str(exc), exc.code)
            prompt_tokens = sum(_estimate_tokens(str(m.get("content") or "")) for m in messages)
            return web.json_response({
                "id": completion_id,
                "object": "chat.completion",
                "created": created,
                "model": model,
                "choices": [{
                    "index": 0,
                    "message": {"role": "assistant", "content": text},
                    "finish_reason": "stop",
                }],
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": _estimate_tokens(text),
                    "total_tokens": prompt_tokens + _estimate_tokens(text),
                },
            })

        response = web.StreamResponse(headers={
            "Content-Type": "text/event-stream; charset=utf-8",
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        })
        await response.prepare(request)

        def chunk(delta: dict, finish: str | None = None) -> bytes:
            payload = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
            }
            return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()

        first = True
        try:
            async def on_delta(text: str) -> None:
                nonlocal first
                delta = {"content": text}
                if first:
                    delta = {"role": "assistant", "content": text}
                    first = False
                await response.write(chunk(delta))

            await self.browser.chat(model, messages, on_delta=on_delta)
            await response.write(chunk({}, "stop"))
            await response.write(b"data: [DONE]\n\n")
        except DuckError as exc:
            err = {"error": {"message": str(exc), "type": "proxy_error", "code": exc.code}}
            await response.write(f"data: {json.dumps(err)}\n\n".encode())
            await response.write(b"data: [DONE]\n\n")
        except (asyncio.CancelledError, ConnectionResetError):
            pass
        finally:
            try:
                await response.write_eof()
            except Exception:
                pass
        return response

    async def completions(self, request: web.Request) -> web.Response:
        """Legacy /v1/completions shim."""
        try:
            body = await request.json()
        except Exception:
            return _error(400, "Body must be valid JSON", "invalid_json", "invalid_request_error")
        prompt = body.get("prompt") or ""
        if isinstance(prompt, list):
            prompt = "\n".join(str(p) for p in prompt)
        known = await self.browser.models()
        model = resolve(body.get("model"), {m["id"] for m in known} or {m["id"] for m in STATIC_MODELS},
                        default=self.config.default_model)
        try:
            text = await self.browser.chat(model, [{"role": "user", "content": str(prompt)}])
        except DuckError as exc:
            return _error(exc.status, str(exc), exc.code)
        return web.json_response({
            "id": f"cmpl-{uuid.uuid4().hex[:24]}",
            "object": "text_completion",
            "created": _now(),
            "model": model,
            "choices": [{"index": 0, "text": text, "finish_reason": "stop"}],
            "usage": {},
        })

    def build_app(self) -> web.Application:
        app = web.Application(middlewares=[self.auth_middleware], client_max_size=32 * 1024 * 1024)
        app.router.add_get("/", self.index)
        app.router.add_get("/health", self.health)
        app.router.add_get("/v1/models", self.list_models)
        app.router.add_post("/v1/chat/completions", self.chat_completions)
        app.router.add_post("/v1/completions", self.completions)
        return app
