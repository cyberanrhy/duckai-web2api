"""Offline tests: no network, no browser."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from duckai_web2api.browser import _to_duck_messages, load_netscape_cookies
from duckai_web2api.models import ALIASES, STATIC_MODELS, resolve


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
