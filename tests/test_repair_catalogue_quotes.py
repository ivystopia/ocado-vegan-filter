"""Only an exhausted, invalid quotation may receive the format reminder."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import repair_catalogue_quotes as quotes  # noqa: E402


class QuoteRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.value = {"product": {"id": "1", "name": "Apples", "official_vegan": 0}, "flags": [], "categories": []}
        self.valid = dict(
            product_id="1",
            status="unknown",
            reason=None,
            rationale="Unresolved claim.",
            assessment=dict.fromkeys(quotes.runner.DIMENSIONS, "unresolved"),
            concerns=["claim"],
            support=[dict(field="name", quote="Apples")],
        )
        self.invalid = {**self.valid, "support": [dict(field="name", quote="apples")]}
        self.record = dict(
            product_ids=["1"],
            stage="primary-1",
            model=quotes.runner.PRIMARY[0],
            reasoning_effort=quotes.runner.PRIMARY[1],
            invocation_started=True,
            usage={"output_tokens": 3},
            parsed_response={"decisions": [self.invalid]},
            exit_status=0,
            error="Quotation not found in supplied source for 1",
        )

    def test_no_repeat_after_any_valid_reading_including_unknown(self):
        entries = [self.record] * 3
        self.assertFalse(quotes.eligible(entries[:2], self.value, "primary-1"))
        self.assertTrue(quotes.eligible(entries, self.value, "primary-1"))
        entries.insert(0, {**self.record, "parsed_response": {"decisions": [self.valid]}})
        self.assertFalse(quotes.eligible(entries, self.value, "primary-1"))

    def test_model_or_transport_failure_cannot_be_treated_as_quotation_failure(self):
        for key, v in [("model", "other"), ("usage", None), ("exit_status", 1), ("stage", "arbitration-1")]:
            with self.assertRaises(ValueError):
                quotes.eligible([{**self.record, key: v}] * 3, self.value, "primary-1")

    def test_extra_call_is_blind_and_only_annotates_quote_format(self):
        before = json.dumps(quotes.runner.SCHEMA)
        with tempfile.TemporaryDirectory() as temp, patch.object(quotes.codex_evidence, "run") as run:
            task = (Path(temp) / "primary-1.attempts.jsonl", "primary-1", self.value)
            self.assertTrue(quotes.repair(task))
            prompt, schema = run.call_args.args
            self.assertEqual(prompt, quotes.runner.PROMPT + quotes.policy.encoded([self.value]))
            args = run.call_args.kwargs
            self.assertEqual((args["model"], args["effort"]), quotes.runner.PRIMARY)
            self.assertRaises(ValueError, args["validator"], {"decisions": [self.invalid]})
            self.assertEqual(args["validator"]({"decisions": [self.valid]}), {"1": self.valid})
            prop = schema["properties"]["decisions"]["items"]["properties"]["support"]["items"]["properties"]
            self.assertEqual(prop["quote"].pop("description"), quotes.HELP)
            self.assertEqual(before, json.dumps(schema))
            self.assertEqual(before, json.dumps(quotes.runner.SCHEMA))

    def test_literal_choices_keep_case_negation_and_full_fields_for_every_outcome(self):
        value = self.value
        value["product"]["details"] = "Not vegan. Contains egg.\nCheck label!"
        value["flags"] = ["frozen"]
        before = json.dumps(quotes.runner.SCHEMA)
        schema = quotes.quote_schema(value)
        props = schema["properties"]["decisions"]["items"]["properties"]["support"]["items"]["properties"]
        options = props["quote"].pop("enum")
        self.assertCountEqual(
            options,
            [
                "1",
                "0",
                "Apples",
                "frozen",
                value["product"]["details"],
                "Not vegan.",
                "Contains egg.",
                "Check label!",
            ],
        )
        self.assertEqual(schema, quotes.quote_schema())
        self.assertEqual(before, json.dumps(quotes.runner.SCHEMA))

    def test_incomplete_repair_is_not_silently_accepted(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(quotes.codex_evidence, "run", side_effect=ValueError("Invalid quote")),
        ):
            self.assertFalse(quotes.repair((Path(temp) / "primary-1.attempts.jsonl", "primary-1", self.value)))
