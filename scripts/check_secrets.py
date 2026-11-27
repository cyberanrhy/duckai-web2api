#!/usr/bin/env python3
"""Block a push that contains credentials.

Scans the files that are staged (default) or tracked by git for:
  * GitHub / GitHub fine-grained PATs
  * OpenAI / OpenRouter / Anthropic style keys
  * Telegram bot tokens
  * duck.ai / DuckDuckGo cookie exports
  * long hex/base64 blobs assigned to *token*/*secret*/*key* names

Exit code 1 means "do not push".
"""

from __future__ import annotations

import re
import subprocess
import sys

PATTERNS = {
    "github_pat": re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}"),
    "github_fine_grained": re.compile(r"github_pat_[A-Za-z0-9_]{50,}"),
    "openai_key": re.compile(r"sk-[A-Za-z0-9]{32,}"),
    "openrouter_key": re.compile(r"sk-or-v1-[a-f0-9]{64}"),
    "anthropic_key": re.compile(r"sk-ant-[A-Za-z0-9\-_]{20,}"),
    "telegram_bot": re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,40}\b"),
    "generic_secret": re.compile(r"(?i)(api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?([A-Za-z0-9_\-]{24,})"),
    "netscape_cookie_row": re.compile(r"(?m)^\s*\.?(?:[\w.-]*duckduckgo\.com|duck\.ai)\s+TRUE\s+/\s+"),
}

# Files that are allowed to contain the words but not real secrets.
SKIP_SUFFIXES = (".png", ".jpg", ".jpeg", ".ico", ".woff", ".woff2", ".pdf", ".zip")


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout


def target_files(staged_only: bool) -> list[str]:
    out = git("diff", "--cached", "--name-only", "--diff-filter=ACM") if staged_only else git("ls-files")
    return [line.strip() for line in out.splitlines() if line.strip()]


def main() -> int:
    staged_only = "--all" not in sys.argv
    files = target_files(staged_only)
    if not files:
        print("no files to scan")
        return 0

    findings: list[tuple[str, str, int, str]] = []
    for path in files:
        if path.lower().endswith(SKIP_SUFFIXES):
            continue
        try:
            text = open(path, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        for name, pattern in PATTERNS.items():
            for match in pattern.finditer(text):
                line_no = text.count("\n", 0, match.start()) + 1
                snippet = match.group(0)[:16] + "..."
                findings.append((path, name, line_no, snippet))

    if not findings:
        print(f"ok: scanned {len(files)} files, no credentials found")
        return 0

    print("BLOCKED: possible credentials found\n")
    for path, name, line_no, snippet in findings:
        print(f"  {path}:{line_no}  [{name}]  {snippet}")
    print("\nRemove the secret, or move it to config.json / cookies.txt (both git-ignored).")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
