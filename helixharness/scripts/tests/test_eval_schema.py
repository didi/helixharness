from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path

import eval_schema


def _session_hash_schema() -> dict:
    reference = Path(__file__).resolve().parent.parent.parent / "reference"
    schema = json.loads((reference / "eval-ledger-schema-v1.json").read_text(encoding="utf-8"))
    return schema["$defs"]["fixedEntry"]["properties"]["session_hash"]


def _validators():
    yield eval_schema
    path = (
        Path(__file__).resolve().parents[3]
        / "helixharness-platform"
        / "eval"
        / "json_schema.py"
    )
    if not path.parent.parent.is_dir():  # Standalone plugin checkout.
        return
    spec = importlib.util.spec_from_file_location("platform_json_schema", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module


class EvalSchemaAnyOfTest(unittest.TestCase):
    def test_session_hash_any_of_is_enforced(self) -> None:
        schema = _session_hash_schema()
        for validator in _validators():
            validator.validate("session-" + "a" * 16, schema)
            validator.validate("session-" + "0123456789abcdef" * 2, schema)
            validator.validate("session-unavailable", schema)
            for invalid in ("session-unknown", "totally-bogus", "session-" + "g" * 16):
                with self.assertRaises(validator.SchemaValidationError):
                    validator.validate(invalid, schema)

    def test_invalid_any_of_declaration_is_rejected(self) -> None:
        for validator in _validators():
            for declaration in (None, [], "session-unavailable", [42], [{}, 42]):
                with self.subTest(validator=validator.__name__, declaration=declaration):
                    with self.assertRaisesRegex(validator.SchemaValidationError, "invalid anyOf"):
                        validator.validate("x", {"anyOf": declaration})

    def test_overlapping_branches_still_apply_sibling_constraints(self) -> None:
        schema = {"anyOf": [{"type": "string"}, {"const": "x"}], "maxLength": 1}
        for validator in _validators():
            validator.validate("x", schema)
            with self.assertRaises(validator.SchemaValidationError):
                validator.validate("xx", schema)


if __name__ == "__main__":
    unittest.main()
