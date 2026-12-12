"""Transactional activation and provenance checks on a tiny isolated catalogue."""

import csv
import hashlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import apply_catalogue_review as app  # noqa: E402
import prepare_catalogue_review as prep  # noqa: E402
import published_baseline as policy  # noqa: E402
import review_current_unknowns as runner  # noqa: E402
import verify_catalogue_candidate as verify  # noqa: E402


class CandidateTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.output = self.root / "audit"
        self.db = self.root / "old.sqlite"
        self.fresh = self.root / "fresh.sqlite"
        self.review = self.root / "review"
        self.enterContext(redirect_stdout(io.StringIO()))
        self.labels = {"1": "INGREDIENTS_VEGAN_PRODUCT_IDS", "3": "KNOWN_NON_VEGAN_PRODUCT_IDS"}
        self.enterContext(patch.object(prep, "released_labels", return_value=self.labels))
        with closing(sqlite3.connect(self.db)) as old, old, closing(sqlite3.connect(self.fresh)) as fresh, fresh:
            prep.create_stage(old)
            old.execute("DROP TABLE refresh_manifest")
            old.execute("CREATE TABLE manufacturer_website_evidence(product_id,run_id,source_id)")
            old.executemany(
                """INSERT INTO products (id,name,vegan_status,vegan_reason,current_on_ocado,official_vegan)
                   VALUES(?,?,?,?,1,0)""",
                [
                    ("1", "Carrots", "vegan", "ingredients"),
                    ("2", "Plain apples", "unknown", None),
                    ("3", "Milk", "nonvegan", None),
                ],
            )
            prep.create_stage(fresh)
            run = prep.sync.start_sync_run(fresh)
            fresh.executemany(
                """INSERT INTO products (id,name,current_on_ocado,official_vegan,has_full_product_detail,last_detail_fetch_status)
                                  VALUES(?,?,1,0,1,200)""",
                [("1", "Carrots"), ("2", "Plain apples"), ("4", "Chicken")],
            )
            prep.sync.finish_sync_run(fresh, run, "completed")
            manifest = prep.define_scope(old, fresh, {"1", "2", "4"}, self.labels)
            manifest.update(
                release=prep.RELEASE,
                script_sha256=prep.SCRIPT_SHA,
                before_hash=prep.source_binding(old),
                capture_hash="test",
            )
            fresh.execute("INSERT INTO refresh_manifest(stage_json) VALUES(?)", (policy.encoded(manifest),))
            runner.write_json(self.root / "stage.json", manifest)
        prep.freeze(self.db, self.root, [])
        self.passes = self.review / "passes" / "00000"
        self.passes.mkdir(parents=True)
        with closing(runner.connect(self.review)) as queue, queue:
            contexts = [json.loads(r[0]) for r in queue.execute("SELECT context_json FROM products ORDER BY id")]
            decisions = []
            for value in contexts:
                product = value["product"]
                animal = product["name"] == "Chicken"
                assessment = dict.fromkeys(runner.DIMENSIONS, "clear")
                if animal:
                    assessment["identity"] = "animal"
                reading = dict(
                    product_id=product["id"],
                    status="nonvegan" if animal else "vegan",
                    reason=None if animal else "ingredients",
                    rationale=product["name"] + ".",
                    support=[dict(field="name", quote=product["name"])],
                    concerns=[],
                    assessment=assessment,
                )
                decisions.append(reading)
                result = dict(decision=reading, primary=[reading, reading], arbitration=None, call_ids=["a", "b"])
                queue.execute(
                    "UPDATE products SET result_json=? WHERE id=?", (policy.encoded(result), product["id"])
                )
            self.value = contexts[0]
            self.result = json.loads(queue.execute("SELECT result_json FROM products WHERE id='2'").fetchone()[0])
            for cid, role in (("a", "primary-1"), ("b", "primary-2")):
                binding = policy.digest(
                    dict(
                        version=runner.VERSION,
                        prompt=runner.PROMPT + policy.encoded(contexts),
                        model=runner.PRIMARY[0],
                        effort=runner.PRIMARY[1],
                    )
                )
                admission = dict(
                    call_id=cid,
                    stage=role,
                    model=runner.PRIMARY[0],
                    reasoning_effort=runner.PRIMARY[1],
                    product_ids=["2", "4"],
                    context_hash=binding,
                    isolation_version=app.codex_evidence.ISOLATION_VERSION,
                    started_at_epoch=100,
                    prompt_version=runner.VERSION,
                )
                payload = {"decisions": decisions}
                record = dict(
                    **admission,
                    invocation_started=True,
                    exit_status=0,
                    usage={"output_tokens": 2},
                    events=[{"type": "thread.started", "thread_id": cid}],
                    service_tier="standard",
                    parsed_response=payload,
                    raw_response=policy.encoded(payload),
                    quota_before=dict(
                        auth_type="chatgpt",
                        ordinary_usage_allowed=True,
                        buckets={"codex": {"primary": {"usedPercent": 1}}},
                    ),
                )
                for suffix, body in (("admissions.jsonl", admission), ("jsonl", record)):
                    (self.passes / f"{role}.attempts.{suffix}").write_text(policy.encoded(body) + "\n")

    def activate(self, apply=False):
        app.activate(self.db, self.root, self.output, apply)

    def export(self):
        with closing(prep.readonly(self.fresh)) as db:
            return prep.exporter.load_allowlists(db)

    def test_activation_requires_preview_and_backup_and_preserves_history(self):
        with self.assertRaisesRegex(ValueError, "unclassified"):
            self.export()
        with self.assertRaisesRegex(ValueError, "Preview required"):
            self.activate(True)
        self.assertFalse((self.root / "before-activation.sqlite").exists())
        self.activate()
        self.assertFalse((self.root / "before-activation.sqlite").exists())
        self.activate(True)
        sets = self.export()
        self.assertEqual(sets["INGREDIENTS_VEGAN_PRODUCT_IDS"], ["1", "2"])
        self.assertEqual(sets["KNOWN_NON_VEGAN_PRODUCT_IDS"], ["3", "4"])
        with closing(prep.readonly(self.root / "before-activation.sqlite")) as backup:
            self.assertEqual(
                backup.execute("SELECT count(*) FROM products WHERE vegan_status IS NULL").fetchone()[0], 2
            )
        with closing(prep.readonly(self.db)) as old:
            self.assertEqual(old.execute("SELECT vegan_status FROM products WHERE id='2'").fetchone(), ("unknown",))
        with self.assertRaisesRegex(ValueError, "Already activated"):
            self.activate()

    def test_canonical_or_frozen_source_changes_stop_activation(self):
        self.activate()
        with closing(sqlite3.connect(self.db)) as old, old:
            old.execute("UPDATE products SET ingredients='Sugar' WHERE id='2'")
        with self.assertRaisesRegex(ValueError, "catalogue changed"):
            self.activate(True)

    def test_stale_fresh_facts_rejected_on_export(self):
        self.activate()
        self.activate(True)
        with closing(sqlite3.connect(self.fresh)) as fresh, fresh:
            fresh.execute("UPDATE products SET ingredients='Milk' WHERE id='2'")
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.export()

    def test_retain_or_audit_link_change_is_rejected(self):
        self.activate()
        self.activate(True)
        with closing(sqlite3.connect(self.fresh)) as fresh, fresh:
            fresh.execute("UPDATE products SET vegan_reason='tagged' WHERE id='1'")
        with self.assertRaisesRegex(ValueError, "Out-of-scope"):
            self.export()
        with closing(sqlite3.connect(self.fresh)) as fresh, fresh:
            fresh.execute("UPDATE products SET vegan_reason='ingredients' WHERE id='1'")
            fresh.execute("UPDATE products SET vegan_audit_id=NULL WHERE id='4'")
        with self.assertRaisesRegex(ValueError, "unlinked"):
            self.export()

    def test_changed_proposal_rolls_back_all_labels_and_audit_rows(self):
        self.activate()
        runner.write_json(self.output / "preview.json", {})
        with self.assertRaisesRegex(ValueError, "differs from preview"):
            self.activate(True)
        with closing(prep.readonly(self.fresh)) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM products WHERE vegan_status IS NULL").fetchone()[0], 2
            )
            self.assertEqual(db.execute("SELECT count(*) FROM product_vegan_classification_audit").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT activation_json FROM refresh_manifest").fetchone(), (None,))

    def test_attempts_require_distinct_sessions_and_exact_raw_responses(self):
        path = self.passes / "primary-2.attempts.jsonl"
        data = json.loads(path.read_text())
        data["events"][0]["thread_id"] = "a"
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "independent session"):
            self.activate()
        data["events"][0]["thread_id"] = "b"
        data["raw_response"] = "{}"
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "Raw reading"):
            self.activate()

    def test_missing_results_are_not_unknown(self):
        with closing(runner.connect(self.review)) as queue, queue:
            queue.execute("UPDATE products SET result_json=NULL WHERE id='2'")
        with self.assertRaisesRegex(ValueError, "Unfinished"):
            self.activate()

    def test_unsolicited_arbitration_or_reused_call_rejected(self):
        result = self.result
        result.update(call_ids=["a", "b", "c", "d"], arbitration=result["primary"])
        with self.assertRaisesRegex(ValueError, "arbitration"):
            app.validate_result(self.value, result)
        result.update(call_ids=["a", "a"], arbitration=None)
        with self.assertRaisesRegex(ValueError, "independent"):
            app.validate_result(self.value, result)

    def test_holds_cannot_promote_or_cite_stale_text(self):
        value = self.value
        hold = dict(
            context_hash=policy.digest(value),
            status="unknown",
            block=0,
            rationale="Contradictory description.",
            support=[dict(field="name", quote="apples")],
        )
        self.assertEqual(app.proposed(value, self.result, None, hold)["status"], "unknown")
        for changes in [
            dict(status="vegan"),
            dict(context_hash="stale"),
            dict(support=[dict(field="name", quote="orange")]),
        ]:
            with self.assertRaisesRegex(ValueError, "hold"):
                app.proposed(value, self.result, None, {**hold, **changes})

    def test_ingredient_exclusion_requires_matching_scoped_manufacturer_review(self):
        value, result = self.value, self.result
        quote = "Free of animal-derived ingredients"
        field = "website_s1234567890"
        value["manufacturer_websites"] = {field: {"scope": "This item"}}
        value["product"][field] = quote
        for reading in [result["decision"], *result["primary"]]:
            reading.update(reason="manufacturer", support=[dict(field=field, quote=quote)])
        confirmation = dict(
            context_hash=policy.digest(value), field=field, quote=quote, rationale="Applies to this whole formula."
        )
        self.assertEqual(app.proposed(value, result, None)["status"], "unknown")
        self.assertEqual(app.proposed(value, result, None, confirmation=confirmation)["reason"], "manufacturer")
        for changes in [dict(context_hash="old"), dict(field="name"), dict(quote="animal"), dict(rationale="")]:
            with self.assertRaisesRegex(ValueError, "confirmation"):
                app.proposed(value, result, None, confirmation={**confirmation, **changes})
        for reading in [result["decision"], *result["primary"]]:
            reading.update(status="unknown", reason=None)
        with self.assertRaisesRegex(ValueError, "confirmation"):
            app.proposed(value, result, None, confirmation=confirmation)

    def test_supplier_exclusion_requires_full_sentence_and_two_matching_references(self):
        value = self.value
        field = "detailed_description"
        quote = "This product contains no animal-derived ingredients."
        value["product"][field] = "A description. " + quote
        check = dict(field=field, quote=quote)
        readings = [
            dict(support=[dict(field=field, quote="no animal-derived ingredients.")]),
            dict(support=[dict(field=field, quote=quote)]),
        ]
        self.assertTrue(app.confirmed_exclusion(value, check, readings))
        self.assertFalse(app.confirmed_exclusion(value, check, readings[:1]))
        self.assertFalse(app.confirmed_exclusion(value, check, [readings[0], dict(support=[])]))
        for text in (
            "Formulated without animal derived ingredients.",
            "Free from artificial perfume, colour, soap, animal derived ingredients or harsh chemicals.",
            "Uses only non-animal-derived ingredients.",
            "††Does not contain any animal or animal derived products.",
        ):
            value["product"][field] = text
            cited = dict(support=[dict(field=field, quote=text)])
            self.assertTrue(app.confirmed_exclusion(value, dict(field=field, quote=text), [cited, cited]))
        for text in (
            "It is not animal free.",
            "Animal free except for the topping.",
            "Not tested on animals.",
            "Free from sugar, contains animal derived ingredients.",
            "Does not contain any animal derived products except for the shell.",
        ):
            value["product"][field] = text
            cited = dict(support=[dict(field=field, quote=text)])
            for fragment in (text, "animal free"):
                self.assertFalse(app.confirmed_exclusion(value, dict(field=field, quote=fragment), [cited, cited]))

        field = "website_s1234567890"
        value["manufacturer_websites"] = {field: {"scope": "This item"}}
        answer = "Yes. This spray does not contain any ingredients from animal origin."
        faq = "Is the spray suitable for vegans? " + answer
        value["product"][field] = faq
        check = dict(field=field, quote=faq)
        readings = [dict(support=[check]), dict(support=[dict(field=field, quote=answer)])]
        self.assertTrue(app.confirmed_exclusion(value, check, readings))
        self.assertFalse(app.confirmed_exclusion(value, dict(field=field, quote=answer), readings))
        for text in (
            "Not tested on animals.",
            "It is not animal free.",
            "Could contain animal products.",
            "Contains animal-derived ingredients.",
            "This contains ingredients from animal origin.",
            "This does not contain any ingredients from animal origin except beeswax.",
        ):
            value["product"][field] = text
            check = dict(field=field, quote=text)
            self.assertFalse(app.confirmed_exclusion(value, check, [dict(support=[check])] * 2))

    def test_default_export_matches_receipt_not_last_modified_database(self):
        self.activate()
        self.activate(True)
        with self.assertRaisesRegex(ValueError, "No local"):
            prep.exporter.reviewed_database(self.root)
        published = self.root / "audit/catalogue-1.9.0"
        published.mkdir(parents=True)
        published.joinpath("application.json").write_bytes(self.output.joinpath("application.json").read_bytes())
        candidate = self.root / ".rollback-work/refresh-1.9.0-local/fresh.sqlite"
        candidate.parent.mkdir(parents=True)
        with closing(prep.readonly(self.fresh)) as db, closing(sqlite3.connect(candidate)) as target:
            db.backup(target)
        self.assertEqual(prep.exporter.reviewed_database(self.root), candidate)
        published.joinpath("application.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "No local"):
            prep.exporter.reviewed_database(self.root)

    def test_missing_call_admission_and_changed_model_are_rejected(self):
        path = self.passes / "primary-1.attempts.jsonl"
        entry = json.loads(path.read_text())
        path.write_text(json.dumps({**entry, "model": "wrong"}))
        with self.assertRaisesRegex(ValueError, "classifier"):
            self.activate()
        path.write_text(json.dumps(entry))
        (self.passes / "primary-1.attempts.admissions.jsonl").write_text("")
        with self.assertRaisesRegex(ValueError, "admission"):
            self.activate()

    def test_block_must_identify_conflicting_fields_and_remains_unknown(self):
        pid = self.value["product"]["id"]
        hold = dict(
            context_hash=policy.digest(self.value),
            status="unknown",
            block=1,
            rationale="Contradictory details.",
            support=[dict(field="name", quote="Plain apples")],
        )
        runner.write_json(self.review / "holds.json", {pid: hold})
        with self.assertRaisesRegex(ValueError, "both source fields"):
            self.activate()
        with closing(prep.readonly(self.fresh)) as current:
            self.assertIsNone(current.execute("SELECT vegan_status FROM products WHERE id=?", (pid,)).fetchone()[0])

    def test_new_unknown_with_live_tag_must_be_inspected(self):
        value = json.loads(json.dumps(self.value))
        value["product"]["official_vegan"] = 1
        result = self.result
        for reading in [result["decision"], *result["primary"]]:
            reading.update(status="unknown", reason=None)
        with self.assertRaisesRegex(ValueError, "live vegan"):
            app.proposed(value, result, None)

    def test_raw_negative_needs_reviewed_source_evidence(self):
        self.activate()
        self.activate(True)
        with closing(prep.readonly(self.fresh)) as db:
            row = db.execute(
                """SELECT a.evidence_json FROM products p JOIN product_vegan_classification_audit a ON a.id=p.vegan_audit_id WHERE p.id='4'"""
            ).fetchone()
            finding = json.loads(row[0])["safety"]
            app.reviewed_safety.validate_review(db, finding)
            self.assertEqual(finding["support"], [{"field": "name", "quote": "Chicken"}])
            self.assertEqual(finding["status"], "nonvegan")

    def add_website_review(self, cite_website=True, chicken=False):
        page = dict(
            key="apple",
            title="Apple growers",
            scope="Plain apples",
            quote="These apples are suitable for vegans.",
            url="https://example.org/apples",
            date="2026-12-11",
            products={"2": ["Plain apples", None, None]},
        )
        if chicken:
            page.update(
                key="bird",
                title="Farm",
                quote="Chicken",
                scope="Chicken",
                url="https://example.org/farm",
                products={"4": ["Chicken", None, None]},
            )
        pid = "4" if chicken else "2"
        prep.freeze(self.db, self.root, [page], supplement=True)
        directory = self.root / ("supplement-2" if chicken else "supplement")
        folder = directory / "passes" / "00000"
        folder.mkdir(parents=True)
        with closing(runner.connect(directory)) as queue, queue:
            rows = queue.execute("SELECT id,context_json FROM products").fetchall()
            self.assertEqual([r[0] for r in rows], [pid])
            value = json.loads(rows[0][1])
            self.assertEqual(value["product"]["website_" + page["key"]], page["quote"])
            self.assertNotIn("result_json", value)
            self.assertNotIn("vegan_status", value["product"])
            with closing(prep.readonly(self.review / "review.sqlite")) as initial:
                result = json.loads(
                    initial.execute("SELECT result_json FROM products WHERE id=?", (pid,)).fetchone()[0]
                )
            if not chicken:
                for decision in [result["decision"], *result["primary"]]:
                    decision["reason"] = "manufacturer"
                    if cite_website:
                        decision["support"] = [dict(field="website_apple", quote=page["quote"])]
            result["call_ids"] = ["e", "f"] if chicken else ["c", "d"]
            queue.execute("UPDATE products SET result_json=? WHERE id=?", (policy.encoded(result), pid))
            binding = policy.digest(
                dict(
                    version=runner.VERSION,
                    prompt=runner.PROMPT + policy.encoded([value]),
                    model=runner.PRIMARY[0],
                    effort=runner.PRIMARY[1],
                )
            )
            for stage, cid in enumerate(result["call_ids"], 1):
                for path in self.passes.glob(f"primary-{stage}.attempts*.jsonl"):
                    record = json.loads(path.read_text())
                    record.update(call_id=cid, product_ids=[pid], context_hash=binding)
                    if "events" in record:
                        record["events"][0]["thread_id"] = cid
                        payload = {"decisions": [result["decision"]]}
                        record.update(parsed_response=payload, raw_response=policy.encoded(payload))
                    (folder / path.name).write_text(policy.encoded(record) + "\n")
        return folder

    def test_disjoint_new_sources_preserve_both_cohorts_and_reject_duplicate_ids(self):
        self.add_website_review()
        original = (self.root / "supplement/manifest.json").read_bytes()
        with self.assertRaisesRegex(ValueError, "already reviewed"):
            self.add_website_review()
        self.add_website_review(chicken=True)
        self.activate()
        self.activate(True)
        self.assertEqual((self.output / "supplement/manifest.json").read_bytes(), original)
        self.assertEqual(verify.read_json(self.output / "supplement-2/accounting.json")["reviewed"], 1)
        self.assertEqual(self.export()["KNOWN_NON_VEGAN_PRODUCT_IDS"], ["3", "4"])

    def test_new_evidence_is_scoped_independent_and_both_readings_survive(self):
        self.add_website_review()
        self.activate()
        self.activate(True)
        self.assertEqual(self.export()["MANUFACTURER_OR_NAME_VEGAN_PRODUCT_IDS"], ["2"])
        with closing(prep.readonly(self.fresh)) as db:
            raw = db.execute(
                "SELECT evidence_json FROM product_vegan_classification_audit WHERE product_id='2'"
            ).fetchone()[0]
            value = json.loads(raw)
            self.assertEqual(value["initial"]["readings"], self.result)
            self.assertNotEqual(value["initial"]["context_hash"], value["context_hash"])
            self.assertEqual(value["readings"]["call_ids"], ["c", "d"])

    def test_no_reused_supplier_sessions_or_sites(self):
        folder = self.add_website_review()
        path = folder / "primary-1.attempts.jsonl"
        row = json.loads(path.read_text())
        row["events"][0]["thread_id"] = "b"
        path.write_text(json.dumps(row))
        with self.assertRaisesRegex(ValueError, "independent session"):
            self.activate()
        old = {"2": {"website_abc": {"url": "https://example.org/apples"}}}
        with self.assertRaisesRegex(ValueError, "Duplicate manufacturer"):
            prep.combined_sources(old, {"2": {"new": old["2"]["website_abc"]}})
        with self.assertRaisesRegex(ValueError, "Missing new"):
            prep.combined_sources(old, {})

    def test_new_evidence_cannot_be_used_to_bypass_missing_claim(self):
        self.add_website_review(cite_website=False)
        self.activate()
        self.activate(True)
        self.assertNotIn("2", set().union(*self.export().values()))

    def test_runtime_pin_cannot_change_reviewed_metadata_or_ordered_ids(self):
        generator = prep.exporter
        groups = {name: [] for name in (*generator.SET_QUERIES, "BLOCKED_UNKNOWN_PRODUCT_IDS")}
        groups["INGREDIENTS_VEGAN_PRODUCT_IDS"] = ["11", "22"]
        original = generator.regenerate(generator.DEFAULT_USERSCRIPT.read_text(), groups, prep.RELEASE)
        updated = generator.regenerate(original, groups, verify.VERSION)
        tested = updated.replace("function addStyles() {", "function addStyles() { /* tested */")
        self.assertNotEqual(tested, updated)
        with patch.object(prep, "SCRIPT_SHA", hashlib.sha256(original.encode()).hexdigest()):
            with patch.object(verify, "TESTED_SCRIPT_SHA", hashlib.sha256(tested.encode()).hexdigest()):
                self.assertFalse(verify.check_script(original, tested, groups)[1])
                with self.assertRaisesRegex(ValueError, "exact reviewed upgrade"):
                    verify.check_script(original, tested + "void 0;\n", groups)
            for edit in (tested.replace("11 22", "22 11"), tested.replace("@grant", "@changed")):
                self.assertNotEqual(edit, tested)
                with patch.object(verify, "TESTED_SCRIPT_SHA", hashlib.sha256(edit.encode()).hexdigest()):
                    with self.assertRaisesRegex(ValueError, "exact reviewed upgrade"):
                        verify.check_script(original, edit, groups)

    def test_portable_check_reconstructs_without_local_databases_and_rejects_runtime_edits(self):
        self.add_website_review()
        self.add_website_review(chicken=True)
        self.activate()
        self.activate(True)
        generator = prep.exporter
        new = self.export()
        old = {key: [pid for pid, group in self.labels.items() if group == key] for key in new}
        original = generator.regenerate(generator.DEFAULT_USERSCRIPT.read_text(), old, prep.RELEASE)
        script = self.root / "test.user.js"
        updated = generator.regenerate(original, new, "1.9.0")
        script.write_text(updated)
        with (
            patch.object(prep, "SCRIPT_SHA", hashlib.sha256(original.encode()).hexdigest()),
            patch.object(prep.subprocess, "check_output", return_value=original.encode()),
        ):
            stats = verify.verify(self.output, script)
            self.assertTrue(stats["runtime_unchanged"])
            self.assertEqual(stats["reviewed"], 2)
            self.assertEqual(stats["additional_manufacturer_readings_for"], 2)
            self.assertEqual(stats["current"], {"vegan": 2, "nonvegan": 1})
            self.assertEqual(stats["all_known"], {"vegan": 2, "nonvegan": 2})
            script.write_text(updated + "void 0;\n")
            with self.assertRaisesRegex(ValueError, "exact reviewed upgrade"):
                verify.verify(self.output, script)
            script.write_text(updated)
            summaries = self.output / "decisions.csv"
            rows = list(csv.DictReader(io.StringIO(summaries.read_text())))
            for field in (
                "name",
                "url",
                "public_group",
                "previous_status",
                "previous_reason",
                "arbitrated",
                "supplement",
                "rationale",
            ):
                with self.subTest(field=field):
                    with summaries.open("w", newline="") as f:
                        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
                        writer.writeheader()
                        writer.writerow({**rows[0], field: "Changed."})
                        writer.writerows(rows[1:])
                    with self.assertRaisesRegex(ValueError, "Unmatched decision"):
                        verify.verify(self.output, script)
