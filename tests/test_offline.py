"""Offline tests: no network, no browser."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from duckai_web2api.browser import _to_duck_messages, load_netscape_cookies, trim_messages
from duckai_web2api.models import ALIASES, STATIC_MODELS, resolve
from duckai_web2api.server import compact_tools, parse_tool_call


class TestMessages(unittest.TestCase):
    def test_plain_user_message(self):
        out = _to_duck_messages([{"role": "user", "content": "hi"}])
        self.assertEqual(out, [{"role": "user", "content": [{"type": "text", "text": "hi"}]}])

    def test_system_is_merged_into_first_user(self):
        out = _to_duck_messages([
            {"role": "system", "content": "be brief"},
            {"role": "user", "content": [{"type": "text", "text": "hello"}]},
        ])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["content"][0]["text"], "be brief\n\nhello")

    def test_tool_role_becomes_user(self):
        out = _to_duck_messages([{"role": "tool", "content": "result: 42"}])
        self.assertEqual(out[0]["role"], "user")

    def test_empty_messages_get_fallback(self):
        self.assertEqual(_to_duck_messages([])[0]["role"], "user")

    def test_non_text_parts_are_dropped(self):
        out = _to_duck_messages([{
            "role": "user",
            "content": [{"type": "text", "text": "look"}, {"type": "image_url", "image_url": {"url": "x"}}],
        }])
        self.assertEqual(out[0]["content"][0]["text"], "look")

    def test_assistant_turn_uses_parts(self):
        out = _to_duck_messages([
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
            {"role": "user", "content": "again"},
        ])
        self.assertEqual(out[1], {"role": "assistant", "content": "",
                                  "parts": [{"type": "text", "text": "hello"}]})


class TestTrim(unittest.TestCase):
    def test_short_input_is_untouched(self):
        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]
        self.assertEqual(trim_messages(msgs, 1000), msgs)

    def test_long_input_keeps_newest_turn(self):
        msgs = [
            {"role": "system", "content": "s" * 5000},
            {"role": "user", "content": "old " * 2000},
            {"role": "assistant", "content": "reply " * 1000},
            {"role": "user", "content": "the real question"},
        ]
        out = trim_messages(msgs, 6000)
        total = sum(len(m["content"]) for m in out)
        self.assertLessEqual(total, 6100)
        self.assertEqual(out[-1]["content"], "the real question")
        self.assertEqual(out[0]["role"], "system")
        self.assertIn("truncated", out[0]["content"])


class TestModels(unittest.TestCase):
    def test_alias_hit(self):
        self.assertEqual(resolve("gpt-4o-mini"), ALIASES["gpt-4o-mini"])

    def test_native_id_passthrough(self):
        known = {m["id"] for m in STATIC_MODELS}
        self.assertEqual(resolve("claude-sonnet-5-5", known), "claude-sonnet-5-5")

    def test_unknown_falls_back_to_default(self):
        self.assertEqual(resolve("totally-unknown-model", default="gpt-6-luna"), "gpt-6-luna")

    def test_case_insensitive(self):
        known = {m["id"] for m in STATIC_MODELS}
        self.assertEqual(resolve("GPT-6-LUNA", known), "gpt-6-luna")


class TestToolEmulation(unittest.TestCase):
    TOOLS = [
        {"type": "function", "function": {
            "name": "read", "description": "Read a file",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                           "required": ["path"]}}},
        {"type": "function", "function": {
            "name": "bash", "description": "Run a command",
            "parameters": {"type": "object",
                           "properties": {"command": {"type": "string"}, "timeout": {"type": "number"}},
                           "required": ["command"]}}},
    ]

    def test_compact_marks_required_arguments(self):
        spec = compact_tools(self.TOOLS)
        self.assertIn("read(path*: string)", spec)
        self.assertIn("bash(command*: string, timeout: number)", spec)

    def test_compact_respects_budget(self):
        tools = [{"type": "function", "function": {
            "name": f"t{i}", "description": "x" * 500,
            "parameters": {"type": "object", "properties": {}}}} for i in range(20)]
        self.assertLessEqual(len(compact_tools(tools, budget=500)), 520)

    def test_parses_plain_json_call(self):
        self.assertEqual(parse_tool_call('{"tool":"read","arguments":{"path":"a.txt"}}'),
                         {"name": "read", "arguments": {"path": "a.txt"}})

    def test_parses_fenced_call(self):
        text = '```json\n{"name":"bash","arguments":{"command":"dir"}}\n```'
        self.assertEqual(parse_tool_call(text)["name"], "bash")

    def test_ignores_answer_with_inline_json(self):
        self.assertIsNone(parse_tool_call('Here is data: {"tool":"read"}'))

    def test_ignores_prose(self):
        self.assertIsNone(parse_tool_call("Обычный ответ без вызова."))

    def test_ignores_broken_json(self):
        self.assertIsNone(parse_tool_call('{"tool": "read", '))


class TestCookies(unittest.TestCase):
    def test_only_duck_rows_are_kept(self):
        content = (
            "# Netscape HTTP Cookie File\n"
            ".github.com\tTRUE\t/\tTRUE\t0\tuser_session\tSECRET\n"
            ".duckduckgo.com\tTRUE\t/\tTRUE\t1893456000\tdcm\tvalue123\n"
            "duck.ai\tFALSE\t/\tTRUE\t1893456000\tx\ty\n"
        )
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as fh:
            fh.write(content)
            path = fh.name
        try:
            cookies = load_netscape_cookies(path)
        finally:
            Path(path).unlink(missing_ok=True)

        self.assertEqual(len(cookies), 2)
        self.assertEqual({c["name"] for c in cookies}, {"dcm", "x"})
        self.assertTrue(all("duck" in c["domain"] for c in cookies))


if __name__ == "__main__":
    unittest.main(verbosity=2)
