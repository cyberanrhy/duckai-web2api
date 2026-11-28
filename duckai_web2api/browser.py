"""Browser-backed Duck.ai client.

Duck.ai has no public API. Its chat endpoint is protected by:

* a JS anti-bot challenge (``x-vqd-hash-1``) that needs a real DOM,
* a browser fingerprint check (plain headless Chromium is answered with 418
  ``ERR_BN_LIMIT``),
* a ``durableStream.publicKey`` that must be a key the site itself generated -
  a freshly generated RSA key is rejected with 400 ``ERR_BAD_REQUEST``.

So we keep one headful page on ``https://duck.ai/chat``, let the app create its
own key pair, capture it from the app's own request, and then reuse that key
with our own fetches (with a fresh challenge each time).

Nothing from the browser profile is ever written into the repository.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Awaitable, Callable, Iterable

from playwright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright

log = logging.getLogger("duckai.browser")

HOME_URL = "https://duck.ai/chat"
ORIGIN = "https://duck.ai"

FRIENDLY_ERRORS = {
    "ERR_BN_LIMIT": ("Duck.ai treats this IP/browser as a bot network. The browser must run "
                     "headful (headless is blocked) and the IP must not be a flagged VPN exit.", 503),
    "ERR_CHALLENGE": ("Duck.ai rejected the anti-bot challenge. The page will be reloaded and the "
                      "request retried.", 502),
    "ERR_COUNTRY_NOT_SUPPORTED": ("Duck.ai is not available from this country. Route the proxy "
                                  "through a supported region.", 451),
    "ERR_BAD_REQUEST": ("Duck.ai rejected the request. The site's signing key (durableStream.publicKey) "
                        "is stale - reloading the page and re-capturing it.", 502),
    "ERR_TIMEOUT": ("Duck.ai did not answer in time.", 504),
    "ERR_EMPTY": ("Duck.ai returned an empty answer.", 502),
    "ERR_MODEL_RESTRICTED": ("This model is only available with a signed-in DuckDuckGo account. "
                             "Use gpt-6-luna, gpt-5.4-mini, claude-haiku-5-5, mistral-small-2603 "
                             "or tinfoil/gemma4-31b instead.", 404),
    "ERR_MODEL_UNAVAILABLE": ("Duck.ai refused this model even after a page reload. "
                              "Try another model from /v1/models.", 502),
    "ERR_INPUT_LIMIT": ("The conversation is too long for duck.ai (roughly 10k characters). "
                        "Start a new chat or shorten the input.", 413),
    "JS_EXCEPTION": ("The duck.ai page lost its session. Reloading it and retrying.", 502),
    "ERR_BROWSER": ("The automation browser window was closed. Restarting it.", 502),
}


class DuckError(RuntimeError):
    def __init__(self, code: str, message: str | None = None, status: int | None = None):
        self.code = code
        default_msg, default_status = FRIENDLY_ERRORS.get(code, ("Duck.ai error: " + code, 502))
        self.status = status or default_status
        super().__init__(message or default_msg)


# ---------------------------------------------------------------------------
# Installed before page scripts run: capture the app's own chat request.
# ---------------------------------------------------------------------------
HOOK_JS = r"""
window.__duckCaptures = [];
(function () {
  try {
    const origFetch = window.fetch;
    window.fetch = async function (input, init) {
      try {
        const url = String(input && input.url ? input.url : input);
        if (url.indexOf('/duckchat/v1/chat') !== -1 && init && String(init.method).toUpperCase() === 'POST') {
          const headers = {};
          new Headers(init.headers).forEach((v, k) => { headers[k] = v; });
          const record = {url, headers, body: init.body, done: false};
          window.__duckCaptures.push(record);
          // duck.ai rejects a second chat request while the app's own stream is
          // still open, so remember when the stream is finished.
          const promise = origFetch.apply(this, arguments);
          promise.then((resp) => {
            try {
              resp.clone().text().then(() => { record.done = true; }, () => { record.done = true; });
            } catch (e) { record.done = true; }
          }, () => { record.done = true; });
          return promise;
        }
      } catch (e) {}
      return origFetch.apply(this, arguments);
    };
  } catch (e) {}
})();
"""

JS_SETUP = r"""
() => {
  if (window.__duckBridge) return true;
  window.__duckBridge = {running: false};
  window.__duckSolve = async function () {
    const st = await fetch('/duckchat/v1/status', {headers: {'x-vqd-accept': '1'}, cache: 'no-store'});
    const b64 = st.headers.get('x-vqd-hash-1');
    if (!b64) throw new Error('no x-vqd-hash-1 header (status ' + st.status + ')');
    const decoded = atob(b64);
    // duck.ai ships the challenge as source code, not as data: an async function
    // that fingerprints the browser and returns {server_hashes, client_hashes,
    // signals, meta}. It used to be plain JSON, so older builds still work.
    let value;
    try {
      value = eval(decoded);
      if (value && typeof value.then === 'function') value = await value;
    } catch (e) {
      value = decoded;
    }
    if (typeof value === 'string') return btoa(value);
    return btoa(JSON.stringify(value));
  };
  return true;
}
"""

JS_CHAT = r"""
async (opts) => {
  const bridge = window.__duckBridge || (window.__duckBridge = {running: false});
  const push = (kind, payload) => {
    try { window.__duckEmit(JSON.stringify({kind, payload})); } catch (e) {}
  };
  if (bridge.running) { push('error', {code: 'BUSY'}); return; }
  bridge.running = true;
  try {
    const hash = (opts.capturedHeaders && opts.capturedHeaders['x-vqd-hash-1'])
      || await window.__duckSolve();
    const body = {
      model: opts.model,
      messages: opts.messages,
      canUseTools: true,
      reasoningEffort: 'none',
      canUseApproxLocation: null,
      canDelegateImageGeneration: null,
      replySuggestionsVersion: 1,
      canShowGreeting: false,
      durableStream: {
        messageId: crypto.randomUUID(),
        conversationId: crypto.randomUUID(),
        publicKey: opts.publicKey
      }
    };
    const headers = {
      'content-type': 'application/json',
      'accept': 'text/event-stream',
      'x-vqd-hash-1': hash,
      'x-duckai-continuation': 'resubmit-context',
      'x-duckai-response-id': crypto.randomUUID(),
      'x-duckai-consent-purposes': 'user-location,image-generation,web-search',
      'x-duckai-tool-approval': 'web-search',
      'x-ddg-journey-id': Array.from(crypto.getRandomValues(new Uint8Array(16)))
          .map(b => b.toString(16).padStart(2, '0')).join(''),
      'x-fe-signals': btoa(JSON.stringify({start: Date.now(), events: [], end: Math.round(performance.now())}))
    };
    if (opts.feVersion) headers['x-fe-version'] = opts.feVersion;
    if (opts.capturedHeaders) {
      // reuse whatever the app's own request carried (consent, tool approval, ...)
      for (const k of ['x-duckai-consent-purposes', 'x-duckai-tool-approval', 'x-duckai-continuation']) {
        if (opts.capturedHeaders[k]) headers[k] = opts.capturedHeaders[k];
      }
    }

    const resp = await fetch('/duckchat/v1/chat', {method: 'POST', headers, body: JSON.stringify(body)});
    const ctype = resp.headers.get('content-type') || '';
    if (!ctype.includes('event-stream')) {
      const text = await resp.text();
      let code = 'HTTP_' + resp.status;
      try { code = JSON.parse(text).type || code; } catch (e) {}
      push('error', {code, message: text.slice(0, 300)});
      return;
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      buf += decoder.decode(value, {stream: true});
      let idx;
      while ((idx = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, idx).replace(/\r$/, '');
        buf = buf.slice(idx + 1);
        if (!line.startsWith('data:')) continue;
        const data = line.slice(5).trim();
        if (!data) continue;
        if (data === '[DONE]') { push('done', {}); return; }
        if (data.startsWith('[CHAT_TITLE')) continue;
        let event;
        try { event = JSON.parse(data); } catch (e) { continue; }
        if (event.action === 'error') {
          push('error', {code: event.type || 'ERR_UNKNOWN', message: data.slice(0, 300)});
          return;
        }
        // encrypted reasoning chunks carry no usable text
        if (event.role === 'reasoning') continue;
        const text = event.message ?? event.delta;
        if (text) push('delta', text);
      }
    }
    push('done', {});
  } catch (e) {
    push('error', {code: 'JS_EXCEPTION', message: String(e)});
  } finally {
    bridge.running = false;
  }
}
"""

JS_MODELS = r"""
async () => {
  const r = await fetch('/duckchat/v1/models');
  return await r.text();
}
"""


def _to_duck_messages(messages: Iterable[dict]) -> list[dict]:
    """Normalise OpenAI chat messages into duck.ai's content-block format."""
    system_parts: list[str] = []
    converted: list[dict] = []
    for msg in messages:
        role = (msg.get("role") or "user").lower()
        content = msg.get("content")
        if isinstance(content, list):
            text = "\n".join(
                part.get("text", "") for part in content
                if isinstance(part, dict) and part.get("type") in (None, "text")
            )
        else:
            text = content if isinstance(content, str) else ("" if content is None else str(content))
        if role == "system":
            system_parts.append(text)
            continue
        if role == "tool":
            role = "user"
        if role not in ("user", "assistant"):
            role = "user"
        if role == "assistant":
            # duck.ai stores assistant turns as empty content plus "parts"
            converted.append({"role": "assistant", "content": "",
                              "parts": [{"type": "text", "text": text}]})
        else:
            converted.append({"role": "user", "content": [{"type": "text", "text": text}]})
    if system_parts:
        prefix = "\n\n".join(system_parts)
        if converted and converted[0]["role"] == "user":
            converted[0]["content"][0]["text"] = prefix + "\n\n" + converted[0]["content"][0]["text"]
        else:
            converted.insert(0, {"role": "user", "content": [{"type": "text", "text": prefix}]})
    if not converted:
        converted.append({"role": "user", "content": [{"type": "text", "text": "hi"}]})
    return converted


def load_netscape_cookies(path: str) -> list[dict]:
    """Read a cookies.txt export, keeping only duckduckgo/duck.ai entries."""
    cookies = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 7:
                continue
            domain, _, cookie_path, secure, expires, name, value = parts[:7]
            if "duckduckgo" not in domain and "duck.ai" not in domain:
                continue
            cookie = {
                "name": name,
                "value": value,
                "domain": domain,
                "path": cookie_path or "/",
                "secure": secure.upper() == "TRUE",
                "httpOnly": False,
            }
            try:
                exp = int(expires)
                if exp > 0:
                    cookie["expires"] = exp
            except ValueError:
                pass
            cookies.append(cookie)
    return cookies


def _enum_windows() -> list[int]:
    """All top-level window handles, in Z order."""
    handles: list[int] = []
    try:
        import ctypes
        import ctypes.wintypes as w

        user32 = ctypes.WinDLL("user32", use_last_error=True)

        @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        def callback(hwnd, _):
            handles.append(hwnd)
            return True

        user32.EnumWindows(callback, 0)
    except Exception:
        pass
    return handles


def _window_title(hwnd: int) -> str:
    try:
        import ctypes
        import ctypes.wintypes as w

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value
    except Exception:
        return ""


def _is_window(hwnd: int | None) -> bool:
    if not hwnd:
        return False
    try:
        import ctypes

        return bool(ctypes.WinDLL("user32", use_last_error=True).IsWindow(hwnd))
    except Exception:
        return False


# The tab title changes all the time ("DuckDuckGo AI Chat", "Quick chat start",
# "Basic chat note"), so windows are identified by class and owning process.
_CHROMIUM_WINDOW_CLASSES = ("Chrome_WidgetWin_0", "Chrome_WidgetWin_1")
_BROWSER_IMAGES = ("msedge.exe", "chrome.exe", "brave.exe", "thorium.exe",
                   "vivaldi.exe", "opera.exe")


def _window_class(hwnd: int) -> str:
    try:
        import ctypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        buf = ctypes.create_unicode_buffer(256)
        if user32.GetClassNameW(hwnd, buf, 256) <= 0:
            return ""
        return buf.value
    except Exception:
        return ""


def _window_pid(hwnd: int) -> int:
    try:
        import ctypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def _process_image(pid: int) -> str:
    """Full path of the executable behind a pid, or "" if it is gone."""
    if not pid:
        return ""
    try:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ""
        try:
            size = ctypes.c_ulong(1024)
            buf = ctypes.create_unicode_buffer(1024)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf,
                                                   ctypes.byref(size)):
                return buf.value
            return ""
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return ""


def _window_image(hwnd: int) -> str:
    import os

    return os.path.basename(_process_image(_window_pid(hwnd))).lower()


def _is_browser_window(hwnd: int) -> bool:
    """True for a visible Chromium window, i.e. a candidate automation window."""
    try:
        import ctypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        if not user32.IsWindowVisible(hwnd):
            return False
    except Exception:
        return False
    if _window_class(hwnd) not in _CHROMIUM_WINDOW_CLASSES:
        return False
    if not _is_main_sized(hwnd):
        return False
    return _window_image(hwnd) in _BROWSER_IMAGES


def _is_main_sized(hwnd: int) -> bool:
    """Skip Chromium popups (a translate bubble is 160x28), keep real windows."""
    try:
        import ctypes

        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        rect = RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        return (rect.right - rect.left) >= 400 and (rect.bottom - rect.top) >= 300
    except Exception:
        return True


def _minimize_window(hwnd: int) -> bool:
    try:
        import ctypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        if not user32.IsWindowVisible(hwnd):
            return False
        SW_MINIMIZE = 6
        user32.ShowWindow(hwnd, SW_MINIMIZE)
        return True
    except Exception:
        return False


def trim_messages(messages: Iterable[dict], limit: int) -> list[dict]:
    """Keep a request inside duck.ai's input limit.

    duck.ai rejects conversations over roughly 10-20k characters with
    ``ERR_INPUT_LIMIT``. OpenCode's system prompt alone is bigger than that, so
    keep the head of the system prompt plus the newest turns.
    """
    items: list[dict] = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            text = "\n".join(p.get("text", "") for p in content if isinstance(p, dict))
        else:
            text = content if isinstance(content, str) else str(content or "")
        items.append({"role": (msg.get("role") or "user").lower(), "text": text})

    total = sum(len(i["text"]) for i in items)
    if total <= limit:
        return [{"role": i["role"], "content": i["text"]} for i in items]

    system = [i["text"] for i in items if i["role"] == "system"]
    turns = [i for i in items if i["role"] != "system"]

    out: list[dict] = []
    budget = limit
    if system:
        head = "\n\n".join(system)
        # the system prompt carries the agent rules and tool list: keep it whole
        # unless it alone would leave no room for the newest turn
        cap = max(1024, limit - 1500)
        if len(head) > cap:
            head = head[:cap].rstrip() + "\n\n[... system prompt truncated to fit duck.ai ...]"
        out.append({"role": "system", "content": head})
        budget -= len(head)

    kept: list[dict] = []
    for item in reversed(turns):
        size = len(item["text"])
        if kept and size > budget:
            break
        kept.append(item)
        budget -= size
        if budget <= 0:
            break
    kept.reverse()
    if len(kept) < len(turns):
        kept.insert(0, {"role": "user",
                        "text": "[... earlier conversation trimmed to fit duck.ai ...]"})
    out.extend({"role": i["role"], "content": i["text"]} for i in kept)
    return out


def _restore_window(hwnd: int) -> bool:
    try:
        import ctypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        SW_RESTORE = 9
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


class DuckBrowser:
    """A headful browser that speaks the duck.ai chat protocol."""

    def __init__(self, config, logger: logging.Logger | None = None):
        self.config = config
        self.log = logger or log
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._lock = asyncio.Lock()
        self._models: list[dict] = []
        self._models_at: float = 0.0
        self._queue: asyncio.Queue | None = None
        self._ready = False
        self._public_key: dict | None = None
        self._captured_headers: dict = {}
        self._warm_text = "ok"
        self.restricted_models: set[str] = set()
        self._cookies_mtime: float = 0.0
        self._persistent = False
        self._hwnd: int | None = None

    # -- lifecycle ---------------------------------------------------------
    async def start(self) -> None:
        before = _enum_windows()
        self._pw = await async_playwright().start()
        # No user-agent override and no off-screen window: duck.ai's anti-bot
        # challenge compares the UA against the browser's own client hints and
        # inspects element geometry, so both would make it fail with 418.
        if self.config.profile_dir:
            # a persistent profile keeps the anti-bot clearance (a solved captcha)
            # across restarts
            assert self._pw is not None
            profile = Path(self.config.profile_dir)
            profile.mkdir(parents=True, exist_ok=True)
            kwargs: dict = {
                "user_data_dir": str(profile),
                "headless": self.config.headless,
                "locale": "en-US",
                "viewport": {"width": 1280, "height": 900},
                "args": self._chrome_args(),
            }
            if self.config.browser_channel:
                kwargs["channel"] = self.config.browser_channel
            if self.config.proxy:
                kwargs["proxy"] = {"server": self.config.proxy}
            self.log.info("using persistent browser profile %s", profile)
            self._context = await self._pw.chromium.launch_persistent_context(**kwargs)
            self._browser = self._context.browser
            self._persistent = True
        else:
            self._browser = await self._launch()
            self._context = await self._browser.new_context(
                locale="en-US",
                viewport={"width": 1280, "height": 900},
            )
            self._persistent = False
        self._context.on("close", self._on_context_close)
        if self.config.cookies_file:
            cookies = load_netscape_cookies(self.config.cookies_file)
            if cookies:
                await self._context.add_cookies(cookies)
                self.log.info("loaded %d duck.ai cookies", len(cookies))
                try:
                    self._cookies_mtime = os.path.getmtime(self.config.cookies_file)
                except OSError:
                    pass
            else:
                self.log.warning("no duck.ai cookies in %s", self.config.cookies_file)
        await self._context.add_init_script(HOOK_JS)
        self._page = await self._context.new_page()
        await self._page.expose_function("__duckEmit", self._on_emit)
        await self._ensure_page()
        self._ready = True
        if self.config.minimize_window and not self.config.headless:
            await self._minimize_own_window(before)

    def _own_image(self) -> str:
        """Executable of the browser we launched, e.g. ``msedge.exe``."""
        channel = (self.config.browser_channel or "").lower()
        return {
            "msedge": "msedge.exe",
            "chrome": "chrome.exe",
            "brave": "brave.exe",
            "opera": "opera.exe",
            "vivaldi": "vivaldi.exe",
            "thorium": "thorium.exe",
        }.get(channel, "")

    def _is_own_window(self, hwnd: int) -> bool:
        """Our automation window, not some other Chromium browser the user has open."""
        if not _is_browser_window(hwnd):
            return False
        want = self._own_image()
        return not want or _window_image(hwnd) == want

    async def _minimize_own_window(self, before: list[int]) -> bool:
        """Minimise the window we just opened, so it does not clutter the taskbar.

        The window must stay on screen (not off-screen and not closed): duck.ai's
        challenge inspects element geometry, and off-screen windows fail it.
        """
        await asyncio.sleep(1.5)
        for hwnd in _enum_windows():
            if hwnd in before:
                continue
            if self._is_own_window(hwnd) and _minimize_window(hwnd):
                self._hwnd = hwnd
                self.log.info("browser window minimised")
                return True
        self.log.warning("could not find the browser window to minimise")
        return False

    def _chrome_args(self) -> list[str]:
        return [
            "--no-sandbox",
            "--disable-blink-features=AutomationControlled",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
            "--disable-background-timer-throttling",
        ]

    async def _launch(self) -> Browser:
        assert self._pw is not None
        kwargs: dict = {
            "headless": self.config.headless,
            "args": self._chrome_args(),
        }
        if self.config.browser_channel:
            kwargs["channel"] = self.config.browser_channel
        if self.config.proxy:
            kwargs["proxy"] = {"server": self.config.proxy}
        try:
            return await self._pw.chromium.launch(**kwargs)
        except Exception:
            if "channel" not in kwargs:
                raise
            self.log.warning("browser channel %r unavailable, falling back to bundled chromium",
                             self.config.browser_channel)
            kwargs.pop("channel")
            return await self._pw.chromium.launch(**kwargs)

    async def stop(self) -> None:
        for closer in (self._context, self._browser):
            try:
                if closer:
                    await closer.close()
            except Exception:
                pass
        if self._pw:
            try:
                await self._pw.stop()
            except Exception:
                pass
        self._page = None
        self._context = None
        self._browser = None
        self._pw = None
        self._hwnd = None
        self._ready = False

    async def _load_home(self, page: Page) -> None:
        """Navigate the page to duck.ai/chat and get past the intro screen."""
        self._public_key = None
        self._captured_headers = {}
        await page.goto(HOME_URL, wait_until="domcontentloaded", timeout=90000)
        for _ in range(3):
            try:
                clicked = await page.evaluate("""() => {
                    let hit = false;
                    for (const el of document.querySelectorAll('button, [role=button]')) {
                        if ((el.textContent || '').trim() === 'Continue') { el.click(); hit = true; }
                    }
                    return hit;
                }""")
            except Exception:
                break
            if not clicked:
                break
            await page.wait_for_timeout(500)
        await page.evaluate(JS_SETUP)

    async def _open_home(self) -> None:
        page = await self._ensure_page()
        await self._load_home(page)

    async def _ensure_page(self) -> Page:
        """Return a page that really is on duck.ai, recovering if it was closed."""
        if not self._browser_alive():
            self.log.warning("browser window is gone, restarting it")
            await self._restart()
        assert self._context is not None
        if self._page is None or self._page.is_closed():
            try:
                self._page = await self._context.new_page()
            except Exception:
                # the window went away between the check and the call
                self.log.warning("could not open a page, restarting the browser")
                await self._restart()
                assert self._context is not None
                self._page = await self._context.new_page()
            await self._page.expose_function("__duckEmit", self._on_emit)
            await self._load_home(self._page)
        elif not (self._page.url or "").startswith(ORIGIN):
            self.log.warning("page left duck.ai (%s), navigating back", self._page.url)
            await self._load_home(self._page)
        return self._page

    async def eval_js(self, expr: str):
        """Evaluate a JavaScript expression in the automation page (diagnostics)."""
        page = await self._ensure_page()
        return await page.evaluate(expr)

    def _on_context_close(self, *_: object) -> None:
        """The window was closed (by the user or a crash): forget the session.

        Without this the proxy kept a dead context and answered 500 on the next
        request instead of relaunching the browser.
        """
        self.log.warning("browser window closed, the next request will relaunch it")
        self._context = None
        self._page = None
        self._hwnd = None
        self._ready = False

    async def _restart(self) -> None:
        await self.stop()
        await self.start()

    def show_window(self) -> bool:
        """Bring the automation window back, so a captcha can be solved by hand."""
        handles = []
        if _is_window(self._hwnd):
            handles.append(self._hwnd)
        handles.extend(h for h in _enum_windows() if h not in handles)
        for hwnd in handles:
            if self._is_own_window(hwnd) and _restore_window(hwnd):
                self._hwnd = hwnd
                self.log.info("browser window restored for manual captcha")
                return True
        self.log.warning("could not find the browser window to restore")
        return False

    def _browser_alive(self) -> bool:
        if self._persistent:
            return self._context is not None
        return self._browser is not None and self._browser.is_connected()

    async def reset_session(self) -> dict:
        """Throw away the current duck.ai page state and start a fresh one.

        Useful when duck.ai answers ERR_CHALLENGE or keeps rejecting the signing
        key: the next chat warms up on a clean page.
        """
        async with self._lock:
            if not self._browser_alive():
                await self._restart()
            else:
                await self._open_home()
            cookies = 0
            if self._context is not None:
                cookies = len(await self._context.cookies())
            self.log.info("session reset, %d cookies in the profile", cookies)
            return {"status": "ok", "cookies": cookies}

    async def _sync_cookies(self) -> None:
        """Re-import cookies.txt when the file changes, so a stale export can be replaced live."""
        path = self.config.cookies_file
        if not path or self._context is None:
            return
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return
        if mtime == self._cookies_mtime:
            return
        cookies = load_netscape_cookies(path)
        self._cookies_mtime = mtime
        if not cookies:
            self.log.warning("cookie file %s has no duck.ai rows", path)
            return
        try:
            await self._context.clear_cookies()
            await self._context.add_cookies(cookies)
            self.log.info("re-imported %d duck.ai cookies from %s", len(cookies), path)
        except Exception as exc:
            self.log.warning("cookie re-import failed: %s", exc)

    def _on_emit(self, payload: str) -> None:
        if self._queue is None:
            return
        try:
            self._queue.put_nowait(json.loads(payload))
        except Exception:
            pass

    async def _wait_stream_done(self, page: Page, index: int = -1, timeout: float = 60.0) -> None:
        """Wait until the app's own chat request has finished streaming."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            done = await page.evaluate(
                "(i) => { const c = window.__duckCaptures || []; "
                "const r = i < 0 ? c[c.length - 1] : c[i]; return !r || r.done === true; }",
                index,
            )
            if done:
                return
            await page.wait_for_timeout(200)
        raise DuckError("ERR_TIMEOUT", "duck.ai warm-up request did not finish in time")

    # -- warm-up: let the app create and register its RSA key ---------------
    async def _warm_up(self) -> dict:
        """Send one tiny message through the UI to capture the app's key and headers."""
        page = await self._ensure_page()

        captured = await page.evaluate("() => (window.__duckCaptures || []).length")
        if captured:
            cap = await page.evaluate("() => window.__duckCaptures[window.__duckCaptures.length - 1]")
            body = json.loads(cap["body"])
            key = body["durableStream"]["publicKey"]
            if key:
                await self._wait_stream_done(page)
                self._public_key = key
                self._captured_headers = cap["headers"]
                self.log.info("captured duck.ai signing key from existing request")
                return cap["headers"]

        try:
            await page.click("text=Continue", timeout=1500)
        except Exception:
            pass

        textarea = page.locator("textarea").first
        await textarea.wait_for(state="visible", timeout=30000)
        await textarea.click()
        await textarea.fill(self._warm_text)
        await page.wait_for_timeout(200)
        try:
            await page.locator("button:has-text('Ask')").first.click(timeout=5000)
        except Exception:
            await textarea.press("Enter")

        deadline = time.time() + 60
        while time.time() < deadline:
            caps = await page.evaluate("() => window.__duckCaptures || []")
            if caps:
                body = json.loads(caps[-1]["body"])
                key = body.get("durableStream", {}).get("publicKey")
                if key:
                    await self._wait_stream_done(page, len(caps) - 1)
                    self._public_key = key
                    self._captured_headers = caps[-1]["headers"]
                    self.log.info("captured duck.ai signing key (warm-up sent)")
                    return caps[-1]["headers"]
            await page.wait_for_timeout(500)
        raise DuckError("ERR_BAD_REQUEST", "could not capture duck.ai signing key during warm-up")

    async def _reload(self) -> None:
        self.log.info("reloading duck.ai page and re-capturing the signing key")
        self._public_key = None
        self._captured_headers = {}
        await self._open_home()
        await self._warm_up()

    # -- public API --------------------------------------------------------
    async def models(self, refresh: bool = False) -> list[dict]:
        fresh = (time.time() - self._models_at) < self.config.models_refresh_seconds
        if self._models and fresh and not refresh:
            return self._models
        async with self._lock:
            try:
                page = await self._ensure_page()
                raw = await page.evaluate(JS_MODELS)
                data = json.loads(raw)
                models = [
                    {"id": m.get("id"), "name": m.get("name") or m.get("id"),
                     "provider": m.get("provider", "duckduckgo")}
                    for m in data.get("models", []) if m.get("id")
                ]
                if models:
                    self._models = models
                    self._models_at = time.time()
            except Exception as exc:
                self.log.warning("model list refresh failed: %s", exc)
        return self._models

    async def chat(
        self,
        model: str,
        messages: Iterable[dict],
        on_delta: Callable[[str], Awaitable[None]] | None = None,
        _retry: int = 0,
    ) -> str:
        payload_messages = _to_duck_messages(
            trim_messages(messages, self.config.max_input_chars))
        async with self._lock:
            if not self._ready:
                await self.start()
            await self._sync_cookies()
            page = await self._ensure_page()

            if self._public_key is None:
                await self._warm_up()

            await page.evaluate(JS_SETUP)
            self._queue = asyncio.Queue()
            loop = asyncio.get_running_loop()
            task = loop.create_task(page.evaluate(JS_CHAT, {
                "model": model,
                "messages": payload_messages,
                "publicKey": self._public_key,
                "feVersion": self._captured_headers.get("x-fe-version"),
                "capturedHeaders": self._captured_headers,
            }))

            collected: list[str] = []
            error: dict | None = None
            deadline = self.config.request_timeout
            try:
                while True:
                    item = await asyncio.wait_for(self._queue.get(), timeout=deadline)
                    kind = item.get("kind")
                    if kind == "delta":
                        text = item.get("payload") or ""
                        collected.append(text)
                        if on_delta:
                            await on_delta(text)
                    elif kind == "error":
                        error = item.get("payload") or {"code": "ERR_UNKNOWN"}
                        break
                    elif kind == "done":
                        break
            except asyncio.TimeoutError:
                raise DuckError("ERR_TIMEOUT", f"duck.ai did not answer within {deadline}s")
            finally:
                self._queue = None
                if not task.done():
                    task.cancel()

        if error and not collected:
            code = str(error.get("code", "ERR_UNKNOWN"))
            if code in ("ERR_BAD_REQUEST", "ERR_CHALLENGE", "ERR_BN_LIMIT", "JS_EXCEPTION") and _retry < 1:
                await self._reload()
                return await self.chat(model, messages, on_delta=on_delta, _retry=_retry + 1)
            detail = error.get("message")
            if detail:
                self.log.warning("duck.ai answered %s: %s", code, detail)
            if code == "ERR_MODEL_RESTRICTED":
                self.restricted_models.add(model)
                self.log.warning("model %s needs a signed-in DuckDuckGo account", model)
            elif code == "ERR_BAD_REQUEST":
                # the page was already reloaded once above, so the model itself is the problem
                self.restricted_models.add(model)
                self.log.warning("model %s keeps failing, marking it unavailable", model)
                code = "ERR_MODEL_UNAVAILABLE"
            # Keep the client-facing text friendly; the raw body stays in the log.
            raise DuckError(code, None if code in FRIENDLY_ERRORS else detail)

        text = "".join(collected)
        if not text:
            raise DuckError("ERR_EMPTY")
        self.restricted_models.discard(model)
        return text
