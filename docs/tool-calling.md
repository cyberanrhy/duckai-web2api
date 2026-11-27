# Tool calling (emulated) — tested, does not work in practice

Duck.ai has no function-calling API: its stream carries text only. This proxy can
emulate it — the client's tool schemas are compacted into the prompt, the model is
asked to answer with `{"tool": ..., "arguments": ...}`, and such an answer is
converted into a real OpenAI `tool_calls` response.

**It does not work reliably, so it is off by default** (`"tool_emulation": false`).

## What was tried

| Approach | Result |
| --- | --- |
| Tool list + "reply with only this JSON" | Model answers `{"time": "14:07 UTC"}` — right idea, wrong shape |
| Rules placed right before the question | Ignored; model answers in prose |
| Worked example as an assistant turn (few-shot) | Ignored; model still answers in prose |
| Isolated probe (single fresh page, one tool) | Returned the exact call once |

## Why it fails

Duck.ai wraps every chat in its own system prompt, which states that the assistant
has **no access to the user's computer, files or commands**. The models follow that
instruction over anything injected into the user turn, so they answer
"I can't access files on your computer" instead of emitting a call. The plumbing is
correct — the request is delivered with the tool block (verified in the logs, 4
messages, 568 characters) — the model just refuses to pretend it has tools.

A single probe succeeded once, which is not enough to build an agent on.

## What to use instead

Run Duck.ai as a reasoning/second-opinion agent without tools, and let the primary
OpenCode agent do the file and shell work, passing the needed context into the
question. See the `duck` agent in `README.md`.

## If you want to re-test

Set `"tool_emulation": true`, turn on `capabilities.tools` for the model in the
OpenCode config, and send one request with a `tools` array. If the answer is prose,
nothing changed on Duck.ai's side.
