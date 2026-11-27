# Tool calling (emulated)

Duck.ai has no function-calling API: its stream carries text only. This proxy
therefore emulates it.

When a request contains `tools`, the proxy appends a compact list of their
signatures to the system prompt and tells the model to answer a call with a single
JSON object:

```json
{"tool": "read", "arguments": {"path": "README.md"}}
```

If the whole answer is such an object, the proxy converts it into a real OpenAI
`tool_calls` response (`finish_reason: "tool_calls"`, both streaming and
non-streaming), and the client runs the tool. Otherwise the answer is passed
through as normal text.

## What it costs and where it breaks

- **Schemas are compacted.** OpenCode sends full JSON Schemas for every tool,
  which alone would exceed duck.ai's input limit. The proxy turns them into
  `name(path*: string, ...)` lines capped at ~2200 characters. Argument names and
  types survive; long descriptions and deep nesting do not.
- **Only whole-message JSON counts.** An answer that merely mentions JSON stays
  text, so ordinary replies are never mistaken for calls.
- **The model must comply.** `gpt-6-luna` and `gpt-5.4-mini` emit the format
  reliably. Weaker models may add prose or fences; the parser strips fences, but
  prose before the JSON makes the call a plain answer.
- **No parallel calls.** A message with two tool calls is answered with the first
  one only; the model then continues after seeing the result.

Disable with `"tool_emulation": false` in `config.json`.
