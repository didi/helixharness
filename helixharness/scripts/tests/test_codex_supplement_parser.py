"""Codex cumulative counters need trustworthy stage boundaries."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from telemetry_hosts import SupplementWindow
from telemetry_hosts.supplement_parsers import collect_codex_window


def _count(timestamp: str, tokens: int) -> dict:
    return {
        "timestamp": timestamp,
        "payload": {
            "type": "token_count",
            "model": "synthetic",
            "info": {"total_token_usage": {"input_tokens": tokens, "output_tokens": tokens // 10}},
        },
    }


class CodexSupplementParserTest(unittest.TestCase):
    def collect(self, *records: dict) -> SupplementWindow:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "synthetic.jsonl"
            source.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")
            return collect_codex_window(
                source, started_at="2026-08-12T01:00:00Z", ended_at="2026-08-12T01:01:00Z",
            )

    def test_ambiguous_baseline_never_uses_zero_or_a_stale_total(self) -> None:
        for prior in ([], [_count("2026-08-12T00:59:00Z", 60)]):
            with self.subTest(prior=prior):
                window = self.collect(
                    *prior,
                    _count("2026-08-12T00:59:55", 100),
                    {"timestamp": "2026-08-12T01:00:04Z", "payload": {"type": "user_message", "message": "hi"}},
                    _count("2026-08-12T01:00:05Z", 120),
                )
                self.assertEqual("hi", window.events[0]["text"])
                self.assertEqual("synthetic", window.usage["model"])
                self.assertEqual("unavailable", window.usage["collection_status"])
                self.assertNotIn("input_tokens", window.usage)
                self.assertNotIn("output_tokens", window.usage)

    def test_later_trustworthy_baseline_restores_delta(self) -> None:
        window = self.collect(
            _count("2026-08-12T00:59:00", 60),
            _count("2026-08-12T08:59:55+08:00", 100),
            _count("2026-08-12T01:00:05Z", 120),
        )
        self.assertEqual({"input_tokens": 20, "output_tokens": 2, "model": "synthetic"}, window.usage)

    def test_first_count_and_untimed_non_counter_preserve_real_zero(self) -> None:
        window = self.collect(
            {"timestamp": "2026-08-12T01:00:01", "payload": {"type": "user_message", "message": "hi"}},
            _count("2026-08-12T01:00:05Z", 0),
        )
        self.assertEqual([], window.events)
        self.assertEqual({"input_tokens": 0, "output_tokens": 0, "model": "synthetic"}, window.usage)

    def test_later_stage_does_not_invalidate_a_closed_window(self) -> None:
        window = self.collect(
            _count("2026-08-12T01:00:05Z", 10),
            _count("2026-08-12T01:02:00Z", 20),
            _count("2026-08-12T01:03:00", 30),
        )
        self.assertEqual(10, window.usage["input_tokens"])

    def test_ambiguous_last_count_requires_a_new_in_window_total(self) -> None:
        records = [_count("2026-08-12T01:00:05Z", 10), _count("2026-08-12T01:00:06", 20)]
        self.assertNotIn("input_tokens", self.collect(*records).usage)
        recovered = self.collect(*records, _count("2026-08-12T01:00:07Z", 30))
        self.assertEqual(30, recovered.usage["input_tokens"])


if __name__ == "__main__":
    unittest.main()
