#!/usr/bin/env python3
"""Stop the background duckai-web2api server.

Usage: python scripts/stop.py
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PID_FILE = ROOT / "server.pid"


def is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        return code.value == 259
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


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
    try:
        pid = int(PID_FILE.read_text(encoding="utf-8").strip())
    except Exception:
        report("Сервер не запущен (нет server.pid).")
        return 0

    if not is_alive(pid):
        report(f"Процесс {pid} уже не работает — чищу pid-файл.")
        PID_FILE.unlink(missing_ok=True)
        return 0

    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, text=True)
    PID_FILE.unlink(missing_ok=True)

    if is_alive(pid):
        report(f"Не удалось остановить процесс {pid}.", error=True)
        return 1
    report(f"Сервер остановлен (pid {pid}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
