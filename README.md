# duckai-web2api

OpenAI-compatible API in front of **Duck.ai** chat, driven by a real browser.

Duck.ai has no public API and protects `/duckchat/v1/chat` with several layers:

1. a JavaScript anti-bot challenge (`x-vqd-hash-1`) that needs a real DOM,
2. a fingerprint check — plain headless Chromium is answered with
   `418 ERR_BN_LIMIT`/`ERR_CHALLENGE`,
3. a `durableStream.publicKey` that must be a key **the site itself generated**;
   a freshly generated RSA key is rejected with `400 ERR_BAD_REQUEST`,
4. and it refuses a second chat request while the app's own stream is still open.

This project does not re-implement any of that. It keeps one real browser page on
`duck.ai/chat`, lets the web app create its own key pair, captures that key from the
app's own request, and then performs the same `fetch` calls the app does — with a
freshly solved challenge each time.

```
OpenAI client ──► /v1/chat/completions ──► browser page on duck.ai ──► duck.ai
```

No cookies are involved: duck.ai sets none at all.

## Features

- `POST /v1/chat/completions` — streaming (SSE) and non-streaming
- `POST /v1/completions` — legacy text completion shim
- `GET /v1/models` — live list from duck.ai with a static fallback
- OpenAI → Duck.ai model aliasing (`gpt-4o-mini`, `claude-3-5-sonnet`, ...)
- Optional bearer-token auth, optional HTTP proxy
- Built-in web chat UI at `/`
- Survives challenge changes: if duck.ai changes the challenge, only the page does the work

## Requirements

- Python 3.10+
- Node is **not** required
- A Chromium-based browser. Windows: Microsoft Edge is reused via `browser_channel: "msedge"`;
  otherwise run `playwright install chromium`
- A network path to `duck.ai` (blocked countries need a proxy, see `proxy`)

## Install

```bash
git clone https://github.com/cyberanrhy/duckai-web2api
cd duckai-web2api
python -m pip install -r requirements.txt
copy config.json.example config.json   # Windows
# cp config.json.example config.json   # Linux/macOS
```

## Run

```bash
python run.py
# → http://127.0.0.1:8788  (UI)
# → http://127.0.0.1:8788/v1 (OpenAI API)
```

Useful flags:

```bash
python run.py --port 9000 --proxy http://127.0.0.1:10809 --log-level DEBUG
```

## Configuration

`config.json` (git-ignored, start from `config.json.example`):

| key | default | meaning |
| --- | --- | --- |
| `host` | `127.0.0.1` | listen address |
| `port` | `8788` | listen port |
| `api_key` | `""` | if set, `Authorization: Bearer <key>` is required for `/v1/*` |
| `proxy` | `""` | HTTP proxy used **by the browser**, e.g. `http://127.0.0.1:10809` |
| `headless` | `false` | must stay `false`: duck.ai rejects headless browsers |
| `browser_channel` | `msedge` | browser channel: `msedge`, `chrome`, `chromium` |
| `default_model` | `gpt-4o-mini` | fallback when the client sends an unknown model |
| `request_timeout` | `180` | seconds to wait for one answer |
| `cookies_file` | `""` | optional Netscape `cookies.txt`; duck.ai needs none |
| `models_refresh_seconds` | `1800` | model list cache TTL |
| `minimize_window` | `true` | minimise the automation window after start-up (it keeps working minimised) |
| `max_input_chars` | `12000` | trim older turns / the system prompt to stay under duck.ai's input limit |
| `dump_requests` | `""` | folder where incoming request bodies are written, for inspecting prompts |
| `tool_emulation` | `false` | experimental: turn text `{"tool": ...}` answers into `tool_calls` |
| `profile_dir` | `.browser-profile` | persistent browser profile; keeps a solved captcha across restarts |

`dump_requests` also comes from `DUCKAI_DUMP_REQUESTS`:

```bash
DUCKAI_DUMP_REQUESTS=./dumps python run.py    # writes req-<time>-<chars>.json per request
```

Environment overrides: `DUCKAI_HOST`, `DUCKAI_PORT`, `DUCKAI_API_KEY`,
`DUCKAI_PROXY`, `DUCKAI_COOKIES`, `DUCKAI_HEADLESS`, `DUCKAI_CONFIG`,
`DUCKAI_MINIMIZE_WINDOW`, `DUCKAI_DUMP_REQUESTS`.

## Usage

### curl

```bash
curl http://127.0.0.1:8788/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"gpt-4o-mini","messages":[{"role":"user","content":"Explain QUIC in two sentences"}]}'
```

### OpenAI Python SDK

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8788/v1", api_key="not-needed")
print(client.chat.completions.create(
    model="claude-3-5-sonnet",
    messages=[{"role": "user", "content": "Write a haiku about proxies"}],
).choices[0].message.content)
```

### Streaming

```bash
curl -N http://127.0.0.1:8788/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"gpt-4o-mini","stream":true,"messages":[{"role":"user","content":"count to 5"}]}'
```

## Endpoints

| method | path | notes |
| --- | --- | --- |
| GET | `/` | web chat UI |
| GET | `/health` | `{"status":"ok","ready":true}` |
| GET | `/v1/models` | OpenAI model list |
| POST | `/v1/chat/completions` | `stream` supported |
| POST | `/v1/completions` | legacy shim |
| POST/GET | `/admin/reload` | drop the browser session: new page, new signing key, cookie re-import |
| POST/GET | `/admin/show` | restore the minimised browser window (for solving a captcha) |

## Model aliases

Duck.ai model ids are used as-is (`gpt-6-luna`, `claude-sonnet-5-5`, ...).
Common OpenAI names are mapped automatically:

| you send | duck.ai id |
| --- | --- |
| `gpt-4o-mini`, `gpt-3.5-turbo`, `o3-mini` | `gpt-5.4-mini` |
| `gpt-4o`, `gpt-4.1`, `o1`, `o3` | `gpt-5.6-terra` / `gpt-5.6-sol` |
| `claude-3-5-sonnet` | `claude-sonnet-5-5` |
| `claude-3-5-haiku` | `claude-haiku-5-5` |
| `mistral` | `mistral-small-2603` |
| `llama`, `gpt-oss` | `tinfoil/gpt-oss-120b` |

Aliases live in `duckai_web2api/models.py`.

### Which models actually answer

Duck.ai lists ten models, but several of them are premium and answer
`404 ERR_MODEL_RESTRICTED` without a signed-in DuckDuckGo account. On a clean
anonymous session these work:

`gpt-6-luna`, `gpt-5.4-mini`, `claude-haiku-5-5`, `mistral-small-2603`, `tinfoil/gemma4-31b`

These are usually restricted: `gpt-5.6-terra`, `gpt-5.6-sol`, `claude-sonnet-5-5`,
`claude-opus-5-5`.

The proxy learns this at runtime: a model that returns `ERR_MODEL_RESTRICTED` is
marked `"restricted": true` in `/v1/models`, the web UI greys it out and
automatically retries the question with the next available model.

## Notes and limitations

- **The browser must be headful.** `headless: true` gets `418 ERR_BN_LIMIT`; keep
  `headless: false`. The window is minimised automatically after start-up
  (`minimize_window`) and keeps working while minimised. Do not move it off-screen
  and do not spoof `user_agent` — either breaks the anti-bot challenge.
- One chat request is served at a time (a shared browser page + lock). The first
  request after start-up sends one tiny warm-up message to register the site's RSA key.
- Only HTTP proxies are supported (`http://host:port`), not SOCKS.
- **Cookies are not part of duck.ai's auth.** After a full page load the browser
  context has zero cookies and `document.cookie` is empty. What goes stale is the
  page session: the challenge and the RSA key. `POST /admin/reload` throws that
  away and starts a clean page, and every failed challenge/key request reloads it
  automatically. If you still set `cookies_file`, it is re-imported whenever the
  file's modification time changes — no restart needed.
- **A solved captcha is worth keeping.** Duck.ai sometimes shows a captcha in the
  automation window; passing it clears the block. `POST /admin/show` brings the
  minimised window back for that, and `profile_dir` (`.browser-profile` by
  default) keeps the clearance across restarts.

## Using it as an OpenCode agent

Two pieces: a provider and an agent file.

`~/.config/opencode/opencode.jsonc` (V2 shape):

```jsonc
{
  "providers": {
    "duckai": {
      "name": "Duck.ai",
      "package": "@opencode/ai/providers/openai-compatible",
      "settings": { "baseURL": "http://127.0.0.1:8788/v1", "apiKey": "duckai-local" },
      "models": {
        "gpt-6-luna": {
          "name": "Duck.ai — GPT-6 Luna",
          "capabilities": { "tools": false, "freeform": [], "input": ["text"], "output": ["text"] },
          "limit": { "context": 131072, "output": 8192 }
        }
      }
    }
  }
}
```

OpenCode 1.x still reads the V1 shape, so if `opencode run --model duckai/...`
says "unknown model", also add the same provider under the singular `provider`
key with `npm` + `options` and `"tool_call": false` on each model.

`~/.config/opencode/agents/duck.md`:

```md
---
description: Second opinion from Duck.ai (text only, no tools)
mode: all
model: duckai/gpt-6-luna
permissions:
  - action: edit
    resource: "*"
    effect: deny
  - action: shell
    resource: "*"
    effect: deny
---

You are a second-opinion assistant. Answer only from the given context.
```

Then `opencode run --agent duck "..."`, or pick **duck** from the agent list.

Sanity check from the CLI:

```bash
opencode models | grep duckai        # duckai/gpt-6-luna, duckai/claude-haiku-5-5, ...
opencode agent list | grep '^duck'   # duck (all)
opencode run --agent duck "Explain QUIC in one sentence"
```

### What such an agent can and cannot do

| Works | Does not work |
| --- | --- |
| Q&A, drafting, review, translation | reading or editing files |
| long conversations (older turns are trimmed automatically) | running commands, web search |
| streaming in the TUI | function/tool calling — duck.ai has no API for it |
| follows the confidence marking and style rules from `AGENTS.md` | images or attachments |

Requests bigger than `max_input_chars` are trimmed: the head of the system prompt
plus the newest turns are kept.

### Tool calling (emulated, does not work in practice)

Duck.ai has no function-calling API, so the proxy can emulate it: tool schemas are
compacted into the prompt, the model answers with `{"tool": "...", "arguments": {...}}`,
and the proxy turns that into a real OpenAI `tool_calls` response.

It is **off by default** because Duck.ai's own system prompt tells the model it has
no access to the user's files or commands, and the model follows that over anything
injected into the user turn. Three prompt strategies were tried; all were refused.
The plumbing works, the model refuses. See [docs/tool-calling.md](docs/tool-calling.md).

The practical pattern is the one above: Duck.ai gives the reasoning, the primary
OpenCode agent does the file and shell work and passes the context in.

### Prompt budget

duck.ai caps the whole conversation at roughly 10–20k characters, so OpenCode's
own system prompt is the real bottleneck. Measured on a live session (`build`
agent, 39 project skills installed):

| Block | Before | After |
| --- | ---: | ---: |
| Skill catalog (`<available_skills>`) | 13 653 | 4 988 |
| `AGENTS.md` | 2 991 | 1 887 |
| MCP server instructions | 714 | 0 |
| Base prompt + `<env>` | 4 470 | 4 470 |
| **System prompt total** | **21 828** | **11 345** |

That is 21 828 → 11 345 characters (−48%, ~5 457 → ~2 836 tokens), which is the
difference between `ERR_INPUT_LIMIT` and a working agent. What produced it:

- **Skills.** Every discovered `SKILL.md` is advertised in the system prompt with
  its description and absolute path. Moving unused skill folders out of a
  discovery root removes them. Discovery sources are `skills/` directories only —
  so `.agents/skills-disabled/` is ignored and safe to keep as an archive.
- **`AGENTS.md`.** Usually the second largest block and fully under your control.
- **MCP.** Each connected server contributes its instructions; disabling a server
  you do not use removes them.

To see your own numbers, run the proxy with `DUCKAI_DUMP_REQUESTS=./dumps`, send
one message, and read `messages[0].content` from the largest dump — that is the
exact system prompt.

## Errors

duck.ai error codes are passed through as `error.code`:

| code | meaning / fix |
| --- | --- |
| `ERR_BN_LIMIT` | IP flagged as bot network, or the browser is headless. Use a residential/clean egress, `headless: false`. |
| `ERR_CHALLENGE` | anti-bot challenge rejected. The page reloads and retries once automatically; usually a datacenter IP. |
| `ERR_BAD_REQUEST` | signing key went stale. The page reloads, re-captures the key and retries once. |
| `ERR_MODEL_RESTRICTED` | that model needs a signed-in DuckDuckGo account; pick another one |
| `ERR_MODEL_UNAVAILABLE` | duck.ai refuses this model even after a page reload; pick another one |
| `ERR_INPUT_LIMIT` | conversation too long; lower `max_input_chars` or start a new chat |
| `ERR_COUNTRY_NOT_SUPPORTED` | region block; use a proxy in a supported country |
| `ERR_TIMEOUT` | no answer within `request_timeout` |

## Windows helpers

`start.cmd` / `stop.cmd` / `open.cmd` run the server in the background, stop it by PID
and open the UI. `scripts/make_shortcuts.vbs` creates desktop shortcuts for them.

## Security

- `config.json`, `cookies.txt`, `*.log`, `*.pid` are git-ignored.
- `python scripts/check_secrets.py` scans staged files and exits non-zero if it
  finds a token, a key or a DuckDuckGo cookie row. Use it as a pre-push hook:

```bash
printf '#!/bin/sh\npython scripts/check_secrets.py || exit 1\n' > .git/hooks/pre-push
chmod +x .git/hooks/pre-push
```

- The browser profile is created in Playwright's temporary directory and deleted on exit.
- The provided cookie file is read-only; only `duckduckgo.com` / `duck.ai` rows leave it.

## Disclaimer

Duck.ai is a service of DuckDuckGo. This project is unofficial, unaffiliated and
intended for personal experimentation. Scraping it may violate DuckDuckGo's terms
of service and can get your IP rate-limited. Do not run it as a public service.

## License

MIT — see [LICENSE](LICENSE).

---

### Быстрый старт (RU)

```bat
pip install -r requirements.txt
copy config.json.example config.json
python run.py
```

Открыть `http://127.0.0.1:8788`. Если страна заблокирована (`ERR_COUNTRY_NOT_SUPPORTED`)
или прилетает `ERR_BN_LIMIT` — прописать рабочий прокси в `proxy`.
