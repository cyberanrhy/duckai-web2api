"""Offline tests for duckai-web2api (no network, no browser).

Usage: python tests/run_tests.py
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_offline import (  # noqa: E402
    TestCookies, TestMessages, TestModels, TestToolEmulation, TestTrim,
)


if __name__ == "__main__":
    unittest.main(verbosity=2)
