#!/usr/bin/env python3
"""Tests for deterministic userscript allowlist generation."""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import update_userscript_allowlists as generator


class UpdateUserscriptAllowlistsTests(unittest.TestCase):
    def test_export_requires_latest_sync_completed(self) -> None:
        with sqlite3.connect(":memory:") as conn:
            conn.execute("CREATE TABLE sync_runs(id INTEGER, status TEXT)")
            conn.execute("INSERT INTO sync_runs VALUES (1, 'completed'), (2, 'failed')")
            with self.assertRaisesRegex(ValueError, "sync run 2"):
                generator.validate_export_readiness(conn)

    def test_replace_set_preserves_retained_order_and_appends_new_ids(self) -> None:
        source = "const IDS = new Set(\n    `\n  30 10 20\n  `\n      .trim()\n      .split(/\\s+/),\n  );"
        updated = generator.replace_set(source, "IDS", ["10", "30", "40"])
        self.assertIn("  30 10\n  40", updated)

    def test_description_counts_the_embedded_vegan_ids_only(self) -> None:
        source = generator.DEFAULT_USERSCRIPT.read_text()
        groups = {k: [] for k in (*generator.SET_QUERIES, "BLOCKED_UNKNOWN_PRODUCT_IDS")}
        groups["OFFICIAL_VEGAN_PRODUCT_IDS"] = ["1"]
        groups["KNOWN_NON_VEGAN_PRODUCT_IDS"] = ["2"]
        groups["BLOCKED_UNKNOWN_PRODUCT_IDS"] = ["3"]
        groups["INGREDIENTS_VEGAN_PRODUCT_IDS"] = list(map(str, range(4, 25003)))
        source = generator.update_counts(source, groups)
        self.assertIn("with 25,000 recognised vegan product IDs.", source)
        groups["MANUFACTURER_OR_NAME_VEGAN_PRODUCT_IDS"] = ["25003"]
        updated = generator.update_counts(source, groups)
        self.assertIn("with over 25,000 recognised vegan product IDs.", updated)
        self.assertEqual(updated, generator.update_counts(updated, groups))

    def test_regenerate_uses_only_canonical_vegan_rows(self) -> None:
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute(
            "create table products(id text, official_vegan integer, vegan_status text, vegan_reason text)"
        )
        conn.execute("create table product_flags(product_id text, flag text)")
        conn.executemany(
            "insert into products values (?, ?, ?, ?)",
            [
                ("30", 1, "vegan", "tagged"),
                ("10", 0, "vegan", "manufacturer"),
                ("20", 0, "vegan", "name"),
                ("40", 0, "vegan", "ingredients"),
                ("50", 0, "unknown", None),
                ("60", 0, "nonvegan", None),
            ],
        )
        allowlists = generator.load_allowlists(conn)
        source = (ROOT / "ocado-vegan-filter.user.js").read_text(encoding="utf-8")
        updated = generator.regenerate(source, allowlists, "9.9.9")
        self.assertEqual(generator.extract_set(updated, "OFFICIAL_VEGAN_PRODUCT_IDS"), {"30"})
        self.assertEqual(generator.extract_set(updated, "MANUFACTURER_OR_NAME_VEGAN_PRODUCT_IDS"), {"10", "20"})
        self.assertEqual(generator.extract_set(updated, "INGREDIENTS_VEGAN_PRODUCT_IDS"), {"40"})
        self.assertEqual(generator.extract_set(updated, "KNOWN_NON_VEGAN_PRODUCT_IDS"), {"60"})
        self.assertIn("// @version     9.9.9", updated)
        self.assertIn("Recognised vegan product IDs: 4", updated)
        self.assertIn("Additional vegan product IDs recognised by this script: 3", updated)
        self.assertIn("Known non-vegan product IDs: 1", updated)

    def test_nonvegan_can_override_tag_but_unknown_needs_explicit_block(self) -> None:
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute(
            "create table products(id text, official_vegan integer, vegan_status text, vegan_reason text)"
        )
        conn.execute("create table product_flags(product_id text, flag text)")
        conn.executemany(
            "insert into products values (?, ?, ?, ?)",
            [
                ("10", 1, "nonvegan", None),
                ("20", 0, "unknown", None),
            ],
        )
        conn.execute("insert into product_flags values ('20', 'vegan')")

        with self.assertRaisesRegex(ValueError, "Refusing to export 1 products"):
            generator.load_allowlists(conn)
        conn.execute("ALTER TABLE products ADD COLUMN vegan_positive_block INTEGER DEFAULT 0")
        conn.execute("UPDATE products SET vegan_positive_block=1 WHERE id='20'")
        sets = generator.load_allowlists(conn)
        self.assertEqual(sets["KNOWN_NON_VEGAN_PRODUCT_IDS"], ["10"])
        self.assertEqual(sets["BLOCKED_UNKNOWN_PRODUCT_IDS"], ["20"])
        updated = generator.regenerate((ROOT / "ocado-vegan-filter.user.js").read_text(), sets)
        self.assertEqual(generator.extract_set(updated, "BLOCKED_UNKNOWN_PRODUCT_IDS"), {"20"})
        self.assertIn("Unresolved-conflict product IDs: 1", updated)
        conn.execute("UPDATE products SET vegan_status='vegan',vegan_reason='tagged' WHERE id='20'")
        with self.assertRaisesRegex(ValueError, "canonical unknown"):
            generator.load_allowlists(conn)

    def test_dry_run_does_not_write_userscript(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "products.sqlite"
            userscript_path = tmp_path / "filter.user.js"
            original = (ROOT / "ocado-vegan-filter.user.js").read_text(encoding="utf-8")
            userscript_path.write_text(original, encoding="utf-8")

            conn = sqlite3.connect(db_path)
            conn.execute(
                "create table products(id text, official_vegan integer, vegan_status text, vegan_reason text)"
            )
            conn.execute("create table product_flags(product_id text, flag text)")
            conn.execute("insert into products values ('10', 0, 'vegan', 'ingredients')")
            conn.commit()
            conn.close()

            with redirect_stdout(StringIO()):
                with mock.patch.object(
                    sys,
                    "argv",
                    [
                        "update_userscript_allowlists.py",
                        "--db",
                        str(db_path),
                        "--userscript",
                        str(userscript_path),
                        "--dry-run",
                    ],
                ):
                    self.assertEqual(generator.main(), 0)

            self.assertEqual(userscript_path.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()
