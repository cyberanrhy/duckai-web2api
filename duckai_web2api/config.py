"""Configuration loading for duckai-web2api."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Config:
    host: str = "127.0.0.1"
    port: int = 8788
    api_key: str = ""
    proxy: str = ""
    headless: bool = False
    browser_channel: str = "msedge"
    default_model: str = "gpt-4o-mini"
    request_timeout: int = 180
    cookies_file: str = ""
    models_refresh_seconds: int = 1800
    minimize_window: bool = True
    max_input_chars: int = 12000
    dump_requests: str = ""
    tool_emulation: bool = True
    profile_dir: str = ".browser-profile"

    @classmethod
    def load(cls, path: str | os.PathLike | None = None) -> "Config":
        candidates = []
        if path:
            candidates.append(Path(path))
        if os.environ.get("DUCKAI_CONFIG"):
            candidates.append(Path(os.environ["DUCKAI_CONFIG"]))
        candidates += [ROOT / "config.json", Path.cwd() / "config.json"]

        cfg = cls()
        for c in candidates:
            if c.exists():
                data = json.loads(c.read_text(encoding="utf-8"))
                for key, value in data.items():
                    if hasattr(cfg, key) and value is not None:
                        setattr(cfg, key, value)
                cfg._source = str(c)
                break
        else:
            cfg._source = "(defaults)"

        # env overrides
        cfg.host = os.environ.get("DUCKAI_HOST", cfg.host)
        cfg.port = int(os.environ.get("DUCKAI_PORT", cfg.port))
        cfg.api_key = os.environ.get("DUCKAI_API_KEY", cfg.api_key)
        cfg.proxy = os.environ.get("DUCKAI_PROXY", cfg.proxy)
        cfg.cookies_file = os.environ.get("DUCKAI_COOKIES", cfg.cookies_file)
        if os.environ.get("DUCKAI_HEADLESS"):
            cfg.headless = os.environ["DUCKAI_HEADLESS"].lower() not in ("0", "false", "no")
        if os.environ.get("DUCKAI_MINIMIZE_WINDOW"):
            cfg.minimize_window = os.environ["DUCKAI_MINIMIZE_WINDOW"].lower() not in ("0", "false", "no")
        cfg.dump_requests = os.environ.get("DUCKAI_DUMP_REQUESTS", cfg.dump_requests)
        if cfg.profile_dir and not Path(cfg.profile_dir).is_absolute():
            base = Path(cfg._source).resolve().parent if cfg._source.endswith(".json") else ROOT
            cfg.profile_dir = str(base / cfg.profile_dir)
        return cfg

    def as_dict(self) -> dict:
        return asdict(self)
