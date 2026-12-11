"""Chromium capture and fresh fact normalization exercise isolated SQLite only."""

import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import capture_ocado_catalogue as capture  # noqa: E402
import prepare_catalogue_review as refresh  # noqa: E402


class CatalogueCaptureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.raw = sqlite3.connect(":memory:")
        self.addCleanup(self.raw.close)
        origin = "https://www.ocado.com/"
        parts = [
            origin + "sitemaps/sitemap-" + suffix + ".xml"
            for suffix in ("categories-part1", "products-part1", "products-part2")
        ]
        urls = [
            parts,
            [origin + "categories/home/" + cid for cid in ("a", "b")],
            [origin + "products/apple/1"],
            [origin + "products/orange/2"],
        ]
        items = []
        for i, (url, group) in enumerate(zip([capture.membership.INDEX, *parts], urls)):
            xml = (
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                + "".join(f"<url><loc>{u}</loc></url>" for u in group)
                + "</urlset>"
            )
            path = self.root / f"sitemap-{i}.xml"
            path.write_text(xml)
            items.append(dict(url=url, file=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        (self.root / "sitemap-captures.json").write_text(json.dumps(items))
        binding, self.leaves, self.products = capture.sitemap_index(self.root)
        capture.initialize(self.raw, binding)

    @staticmethod
    def product(pid):
        return {"retailerProductId": pid, "name": "Item " + pid, "iconAttributes": []}

    def add_page(self, path, token, nxt, ids):
        self.raw.execute(
            "INSERT INTO pages VALUES(?,?,?,100,?,?)",
            (path, token, nxt, *capture.pack([self.product(pid) for pid in ids])),
        )

    def complete(self):
        self.add_page("home/a", "", "n", ["1"])
        self.add_page("home/a", "n", None, ["3"])
        self.add_page("home/b", "", None, ["1"])
        for pid in ("1", "2", "3"):
            data = {
                "product": self.product(pid),
                "bopData": {"fields": [{"title": "ingredients", "content": "Apple"}]},
            }
            self.raw.execute("INSERT INTO details VALUES(?,101,?,?)", (pid, *capture.pack(data)))

    def test_all_sitemap_parts_and_both_category_ids_required(self):
        self.assertEqual(self.leaves, {"home/a": "a", "home/b": "b"})
        self.assertEqual(set(self.products), {"1", "2"})
        (self.root / "sitemap-3.xml").write_text("old")
        with self.assertRaisesRegex(ValueError, "capture mismatch"):
            capture.sitemap_index(self.root)

    def test_resume_incomplete_chain_and_reject_cycles_and_orphans(self):
        self.add_page("home/a", "", "n", ["1"])
        self.assertEqual(list(capture.page_queue(self.raw, self.leaves)), [("home/a", "n"), ("home/b", "")])
        self.add_page("home/a", "n", "n", ["1"])
        with self.assertRaisesRegex(ValueError, "Repeated"):
            capture.page_queue(self.raw, self.leaves)
        self.raw.execute("UPDATE pages SET next_token=NULL")
        with self.assertRaisesRegex(ValueError, "Orphan"):
            capture.page_queue(self.raw, self.leaves)

    def test_discovery_union_and_paginated_details(self):
        self.complete()
        with closing(sqlite3.connect(":memory:")) as db:
            refresh.create_stage(db)
            ids, info = refresh.load_capture(db, self.raw, self.root)
            self.assertEqual(ids, {"1", "2", "3"})
            self.assertEqual(info["category_only"], 1)
            self.assertEqual(info["category_pages_succeeded"], 3)
            self.assertEqual(db.execute("SELECT count(*) FROM products WHERE ingredients='Apple'").fetchone()[0], 3)
            self.assertEqual(refresh.context(db, "3")["categories"], ["home"])
            with self.assertRaisesRegex(ValueError, "unclassified"):
                refresh.exporter.load_allowlists(db)

    def test_missing_or_tampered_details_block_stage(self):
        self.complete()
        with closing(sqlite3.connect(":memory:")) as db:
            refresh.create_stage(db)
            self.raw.execute("UPDATE details SET sha='bad' WHERE id='2'")
            with self.assertRaisesRegex(ValueError, "differs"):
                refresh.load_capture(db, self.raw, self.root)
            self.raw.execute("DELETE FROM details WHERE id='2'")
            with self.assertRaisesRegex(ValueError, "Incomplete detail"):
                refresh.load_capture(db, self.raw, self.root)

    def test_bad_product_identity_never_overwrites_requested_row(self):
        self.assertIsNotNone(capture.detail_error("1", {"product": self.product("2"), "bopData": {}}))
        self.assertIsNotNone(capture.detail_error("1", {"product": self.product("1")}))
        self.assertRaises(ValueError, capture.category_ids, [{"name": "no id"}])

    def test_response_coverage_is_exact_and_successes_are_not_repeated(self):
        self.complete()
        self.raw.execute("DELETE FROM details WHERE id='3'")
        with patch.object(capture.sync, "browser_fetch_bop_batch", return_value=[]) as request:
            with self.assertRaisesRegex(ValueError, "Invalid batch coverage"):
                capture.collect(self.raw, None, self.leaves, self.products, "details", 1)
            request.assert_called_once_with(None, ["3"], 1)

    def test_reassessment_uses_facts_and_public_and_database_status(self):
        label = ("vegan", "ingredients", 0)
        released = {"1": "INGREDIENTS_VEGAN_PRODUCT_IDS"}
        self.assertEqual(refresh.scope_for("1", released, label, []), "retain")
        self.assertEqual(refresh.scope_for("1", released, label, ["name"]), "changed")
        self.assertEqual(refresh.scope_for("1", released, ("nonvegan", None, 0), ["ingredients"]), "changed")
        self.assertEqual(refresh.scope_for("1", released, ("unknown", None, 1), []), "unknown")
        self.assertEqual(refresh.scope_for("2", released, label, []), "unknown")
        self.assertEqual(refresh.scope_for("3", released, None, []), "new")

    def test_prices_and_aisles_do_not_override_product_facts(self):
        old = dict(product={"name": "Bar", "price_gbp": 2.4}, flags=["ocado_price_promise"], categories=["sales"])
        fresh = dict(product={"name": "Bar", "price_gbp": 3.0}, flags=[], categories=[])
        self.assertEqual(refresh.changed_fields(old, fresh), [])
        fresh["product"].update(ingredients="Milk", allergens="Contains Milk", pack_size="400g")
        fresh["flags"] = ["vegan"]
        self.assertEqual(refresh.changed_fields(old, fresh), ["allergens", "flags", "ingredients", "pack_size"])

    def test_source_claims_are_bound_to_known_pack_and_only_review_inputs(self):
        with closing(sqlite3.connect(":memory:")) as db:
            refresh.create_stage(db)
            db.execute("INSERT INTO products(id,name,brand,pack_size) VALUES('2','Fruit Tea','Brand','20 bags')")
            db.execute(
                """INSERT INTO refresh_scope(id,action,previous_json,changed_fields)
                          VALUES('2','changed','null','["name"]')"""
            )
            evidence = dict(
                key="tea",
                url="https://example.org/tea",
                date="2026-12-11",
                title="Fruit Tea",
                quote="This blend is suitable for vegans.",
                scope="UK Fruit Tea only",
                products={"2": ["Fruit Tea", "Brand", "20 bags"]},
            )
            sources = refresh.bind_sources(db, [evidence])
            h = refresh.policy.digest(refresh.context(db, "2"))
            actual = refresh.reviewed_context(db, "2", h, sources)
            self.assertEqual(actual["product"]["website_tea"], evidence["quote"])
            self.assertNotIn("vegan_status", actual["product"])
            self.assertNotIn("previous_json", actual)
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                refresh.bind_sources(db, [evidence, evidence])
            db.execute("UPDATE products SET pack_size='40 bags'")
            with self.assertRaisesRegex(ValueError, "stale manufacturer"):
                refresh.bind_sources(db, [evidence])
            with self.assertRaisesRegex(ValueError, "Stale fresh"):
                refresh.reviewed_context(db, "2", h, sources)
            db.execute("UPDATE products SET pack_size='20 bags'")
            db.execute("UPDATE refresh_scope SET action='retain'")
            with self.assertRaisesRegex(ValueError, "Unexpected"):
                refresh.bind_sources(db, [evidence])

    def test_preview_cohort_includes_only_current_unknowns_new_and_changed(self):
        self.complete()
        with closing(sqlite3.connect(":memory:")) as old, closing(sqlite3.connect(":memory:")) as db:
            refresh.create_stage(old)
            refresh.create_stage(db)
            current, manifest = refresh.load_capture(db, self.raw, self.root)
            for pid, status, reason in [
                ("1", "vegan", "ingredients"),
                ("2", "nonvegan", None),
                ("4", "unknown", None),
            ]:
                old.execute(
                    """INSERT INTO products(id,name,vegan_status,vegan_reason,current_on_ocado)
                               VALUES(?,?,?,?,1)""",
                    (pid, "Item " + pid, status, reason),
                )
            old.execute("UPDATE products SET ingredients='Apple',official_vegan=0 WHERE id='1'")
            old.execute("UPDATE products SET ingredients='Milk' WHERE id='2'")
            labels = {"1": "INGREDIENTS_VEGAN_PRODUCT_IDS", "2": "KNOWN_NON_VEGAN_PRODUCT_IDS"}
            manifest.update(refresh.define_scope(old, db, current, labels))
            manifest.update(script_sha256=refresh.SCRIPT_SHA, release=refresh.RELEASE)
            db.execute("INSERT INTO refresh_manifest(stage_json) VALUES(?)", (json.dumps(manifest),))
            self.assertEqual(
                refresh.staged_manifest(db)["counts"], {"new": 1, "changed": 1, "retain": 1, "historical": 1}
            )
            self.assertEqual(
                dict(db.execute("SELECT id,vegan_status FROM products")),
                {"1": "vegan", "2": None, "3": None, "4": "unknown"},
            )
            db.execute("UPDATE refresh_scope SET changed_fields='[]' WHERE id='2'")
            with self.assertRaisesRegex(ValueError, "selection changed"):
                refresh.staged_manifest(db)
