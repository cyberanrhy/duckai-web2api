#!/usr/bin/env python3
"""Entry point: python run.py [--config config.json] [--port 8788] [--no-headless]"""

from __future__ import annotations

import argparse
import atexit
import logging
import os
import sys
from pathlib import Path

from aiohttp import web

from duckai_web2api.browser import DuckBrowser
from duckai_web2api.config import Config
from duckai_web2api.server import DuckApi


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="OpenAI-compatible proxy for Duck.ai")
    parser.add_argument("--config", help="path to config.json")
    parser.add_argument("--host", help="listen host")
    parser.add_argument("--port", type=int, help="listen port")
    parser.add_argument("--proxy", help="HTTP proxy for the browser, e.g. http://127.0.0.1:10809")
    parser.add_argument("--headless", action="store_true",
                        help="run the browser headless (duck.ai usually answers 418 ERR_BN_LIMIT)")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()

    setup_logging(args.log_level)
    log = logging.getLogger("duckai")

    config = Config.load(args.config)
    if args.host:
        config.host = args.host
    if args.port:
        config.port = args.port
    if args.proxy is not None:
        config.proxy = args.proxy
    if args.headless:
        config.headless = True

    log.info("config: %s", config._source)
    browser = DuckBrowser(config)
    api = DuckApi(config, browser)
    app = api.build_app()

    async def on_startup(_: web.Application) -> None:
        log.info("starting browser (headless=%s, proxy=%s, channel=%s)",
                 config.headless, config.proxy or "none", config.browser_channel)
        try:
            await browser.start()
            models = await browser.models()
            log.info("browser ready, %d models available", len(models))
        except Exception as exc:
            log.error("browser warm-up failed: %s", exc, exc_info=True)

    async def on_cleanup(_: web.Application) -> None:
        log.info("shutting down browser")
        await browser.stop()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)

    pid_file = Path(config._source).resolve().parent / "server.pid" if config._source.endswith(".json") else None
    if pid_file is None:
        pid_file = Path(__file__).resolve().parent / "server.pid"
    try:
        pid_file.write_text(str(os.getpid()), encoding="utf-8")
        atexit.register(lambda: pid_file.unlink(missing_ok=True))
    except OSError as exc:
        log.warning("cannot write pid file %s: %s", pid_file, exc)

    log.info("listening on http://%s:%d", config.host, config.port)
    try:
        web.run_app(app, host=config.host, port=config.port, print=None, access_log=log)
    except OSError as exc:
        log.error("cannot bind %s:%d -> %s", config.host, config.port, exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
