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


def _platform_validator():
    path = (
        Path(__file__).resolve().parents[3]
        / "helixharness-platform"
        / "eval"
        / "json_schema.py"
    )
    spec = importlib.util.spec_from_file_location("platform_json_schema", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class EvalSchemaAnyOfTest(unittest.TestCase):
    def test_session_hash_any_of_is_enforced(self) -> None:
        schema = _session_hash_schema()
        for validator in (eval_schema, _platform_validator()):
            validator.validate("session-" + "a" * 16, schema)
            validator.validate("session-" + "0123456789abcdef" * 2, schema)
            validator.validate("session-unavailable", schema)
            for invalid in ("session-unknown", "totally-bogus", "session-" + "g" * 16):
                with self.assertRaises(validator.SchemaValidationError):
                    validator.validate(invalid, schema)

    def test_invalid_any_of_declaration_is_rejected(self) -> None:
        for declaration in ([], "session-unavailable", [42]):
            with self.assertRaises(eval_schema.SchemaValidationError):
                eval_schema.validate("x", {"anyOf": declaration})


if __name__ == "__main__":
    unittest.main()
