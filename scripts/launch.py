#!/usr/bin/env python3
"""Start duckai-web2api in the background and open the web UI.

Usage: python scripts/launch.py
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from duckai_web2api.config import Config  # noqa: E402

PID_FILE = ROOT / "server.pid"
LOG_DIR = ROOT / "logs"
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000


def is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        return code.value == 259  # STILL_ACTIVE
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def read_pid() -> int:
    try:
        return int(PID_FILE.read_text(encoding="utf-8").strip())
    except Exception:
        return 0


def health_ok(host: str, port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/health", timeout=2) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError):
        return False


def pythonw() -> str:
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    return str(candidate if candidate.exists() else exe)


def report(message: str, error: bool = False) -> None:
    print(message)
    if sys.stdout and sys.stdout.isatty():
        return
    try:
        ctypes.windll.user32.MessageBoxW(
            None, message, "duckai-web2api" + (" - ошибка" if error else ""),
            0x10 if error else 0x40,
        )
    except Exception:
        pass


def main() -> int:
    config = Config.load()
    url = f"http://{config.host}:{config.port}/"

    pid = read_pid()
    if pid and is_alive(pid):
        report(f"Сервер уже запущен (pid {pid}).\n\nОткрываю {url}")
        webbrowser.open(url)
        return 0
    PID_FILE.unlink(missing_ok=True)

    LOG_DIR.mkdir(exist_ok=True)
    log_path = LOG_DIR / "server.log"
    log_file = open(log_path, "a", encoding="utf-8", buffering=1)
    log_file.write(f"\n===== start {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")

    kwargs = {"stdout": log_file, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        kwargs["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
    proc = subprocess.Popen([pythonw(), str(ROOT / "run.py")], cwd=str(ROOT), **kwargs)
    report(f"Запускаю сервер (pid {proc.pid}).\n\nЛог: {log_path}")

    deadline = time.time() + 90
    while time.time() < deadline:
        if health_ok(config.host, config.port):
            report(f"Сервер готов.\n\n{url}")
            webbrowser.open(url)
            return 0
        if proc.poll() is not None:
            report(f"Сервер завершился с кодом {proc.returncode}.\n\nСмотри лог: {log_path}", error=True)
            return 1
        time.sleep(1)

    report(f"Сервер не поднялся за 90 секунд.\n\nСмотри лог: {log_path}", error=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
