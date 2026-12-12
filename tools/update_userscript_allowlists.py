#!/usr/bin/env python3
"""Regenerate Ocado Vegan Filter allowlists from the SQLite source of truth."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = REPO_ROOT / "ocado_products.sqlite"
DEFAULT_USERSCRIPT = REPO_ROOT / "ocado-vegan-filter.user.js"

SET_QUERIES = {
    "OFFICIAL_VEGAN_PRODUCT_IDS": "vegan_status = 'vegan' AND vegan_reason = 'tagged'",
    "MANUFACTURER_OR_NAME_VEGAN_PRODUCT_IDS": "vegan_status = 'vegan' AND vegan_reason IN ('manufacturer', 'name')",
    "INGREDIENTS_VEGAN_PRODUCT_IDS": "vegan_status = 'vegan' AND vegan_reason = 'ingredients'",
    "KNOWN_NON_VEGAN_PRODUCT_IDS": "vegan_status = 'nonvegan'",
}


def validate_export_readiness(conn: sqlite3.Connection) -> None:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "sync_context_baseline" in tables:
        raise ValueError("Refusing to export an incomplete catalogue sync; rerun the sync successfully first")
    if "sync_runs" in tables:
        latest = conn.execute("SELECT id, status FROM sync_runs ORDER BY id DESC LIMIT 1").fetchone()
        if latest and latest[1] != "completed":
            raise ValueError(f"Refusing to export sync run {latest[0]} with status {latest[1]!r}")
    columns = {row[1] for row in conn.execute("PRAGMA table_info(products)")}
    if "current_on_ocado" in columns:
        unfinished = conn.execute(
            "SELECT COUNT(*) FROM products WHERE current_on_ocado = 1 AND vegan_status IS NULL"
        ).fetchone()[0]
        if unfinished:
            raise ValueError(f"Refusing to export {unfinished} unclassified current products")


def validate_official_tag_precedence(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(products)")}
    blocked = "p.vegan_positive_block = 1" if "vegan_positive_block" in columns else "0"
    conflicts = [
        row[0]
        for row in conn.execute(
            f"""
            SELECT p.id
            FROM products AS p
            WHERE (
                p.official_vegan = 1
                OR EXISTS (
                    SELECT 1 FROM product_flags AS f
                    WHERE f.product_id = p.id AND f.flag = 'vegan'
                )
              )
              AND NOT (p.vegan_status IS 'nonvegan' OR (p.vegan_status IS 'unknown' AND COALESCE(({blocked}), 0)))
              AND (p.vegan_status IS NOT 'vegan' OR p.vegan_reason IS NOT 'tagged')
            ORDER BY CAST(p.id AS INTEGER), p.id
            """
        )
    ]
    if conflicts:
        sample = " ".join(conflicts[:20])
        raise ValueError(
            f"Refusing to export {len(conflicts)} products whose official Ocado vegan tag "
            f"conflicts with the canonical classification: {sample}"
        )


def load_allowlists(conn: sqlite3.Connection) -> dict[str, list[str]]:
    validate_export_readiness(conn)
    from published_baseline import active, validate
    if active(conn):
        # The user restored the published decisions while retaining newer facts.
        # Validate that exact baseline plus source-bound reviews, not newly scraped tags.
        validate(conn)
    elif conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='refresh_manifest'").fetchone():
        from apply_catalogue_review import validate_activation
        validate_activation(conn)
    else:
        validate_official_tag_precedence(conn)
    result = {}
    for name, status_clause in SET_QUERIES.items():
        rows = conn.execute(
            f"SELECT id FROM products WHERE {status_clause} ORDER BY CAST(id AS INTEGER), id"
        )
        result[name] = [row[0] for row in rows]
    columns = {row[1] for row in conn.execute("PRAGMA table_info(products)")}
    result["BLOCKED_UNKNOWN_PRODUCT_IDS"] = []
    if "vegan_positive_block" in columns:
        if conn.execute("SELECT 1 FROM products WHERE vegan_positive_block = 1 AND vegan_status IS NOT 'unknown'").fetchone():
            raise ValueError("A promotion block must have canonical unknown status")
        result["BLOCKED_UNKNOWN_PRODUCT_IDS"] = [r[0] for r in conn.execute(
            "SELECT id FROM products WHERE vegan_positive_block = 1 ORDER BY CAST(id AS INTEGER), id"
        )]
    return result


def extract_set(source: str, name: str) -> set[str]:
    marker = f"const {name} = new Set("
    start = source.index("`", source.index(marker)) + 1
    end = source.index("`", start)
    return set(re.findall(r"\b\d+\b", source[start:end]))


def format_ids(ids: list[str]) -> str:
    return "\n".join("  " + " ".join(ids[index : index + 8]) for index in range(0, len(ids), 8))


def replace_set(source: str, name: str, ids: list[str]) -> str:
    marker = f"const {name} = new Set("
    start = source.index("`", source.index(marker)) + 1
    end = source.index("`", start)
    desired = set(ids)
    retained: set[str] = set()
    lines = []
    for line in source[start:end].splitlines():
        existing = re.findall(r"\b\d+\b", line)
        kept = [product_id for product_id in existing if product_id in desired]
        retained.update(kept)
        if kept:
            lines.append("  " + " ".join(kept))
    new_ids = sorted(desired - retained, key=int)
    if new_ids:
        lines.extend(format_ids(new_ids).splitlines())
    return source[:start] + "\n" + "\n".join(lines) + "\n  " + source[end:]


def update_counts(source: str, allowlists: dict[str, list[str]]) -> str:
    official = len(allowlists["OFFICIAL_VEGAN_PRODUCT_IDS"])
    manufacturer = len(allowlists["MANUFACTURER_OR_NAME_VEGAN_PRODUCT_IDS"])
    ingredients = len(allowlists["INGREDIENTS_VEGAN_PRODUCT_IDS"])
    nonvegan = len(allowlists["KNOWN_NON_VEGAN_PRODUCT_IDS"])
    total = official + manufacturer + ingredients
    # Count historical and current IDs together, as the script does.
    rounded = total // 1000 * 1000
    label = f"over {rounded:,}" if 0 < rounded < total else f"{total:,}"
    source = re.sub(
        r"(?m)^(// @description\s+.* with )(?:over )?[\d,]+ recognised vegan product(?:s| IDs)\.$",
        rf"\g<1>{label} recognised vegan product IDs.",
        source,
        count=1,
    )
    replacements = {
        "Recognised vegan product IDs": total,
        "Official Ocado vegan product IDs": official,
        "Additional vegan product IDs recognised by this script": total - official,
        "Manufacturer/name evidence product IDs": manufacturer,
        "Ingredients evidence product IDs": ingredients,
        "Known non-vegan product IDs": nonvegan,
        "Unresolved-conflict product IDs": len(allowlists["BLOCKED_UNKNOWN_PRODUCT_IDS"]),
    }
    for label, value in replacements.items():
        source, count = re.subn(rf"(\* {re.escape(label)}: )[\d,]+", rf"\g<1>{value:,}", source, count=1)
        if count != 1:
            raise ValueError(f"Could not update count line: {label}")
    return source


def regenerate(source: str, allowlists: dict[str, list[str]], version: str | None = None) -> str:
    for name, ids in allowlists.items():
        source = replace_set(source, name, ids)
    source = update_counts(source, allowlists)
    if version:
        source, count = re.subn(r"(?m)^(// @version\s+)\S+$", rf"\g<1>{version}", source, count=1)
        if count != 1:
            raise ValueError("Could not update userscript version")
    return source


def reviewed_database(root: Path) -> Path:
    """Resolve a tested candidate by its audit receipt, never by directory mtime."""
    report = root / "audit/catalogue-1.9.0/application.json"
    if report.is_file():
        receipt = json.loads(report.read_text())
        for path in (root / ".rollback-work").glob("refresh-1.9.0-*/fresh.sqlite"):
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='refresh_manifest'").fetchone():
                    continue
                row = db.execute("SELECT activation_json FROM refresh_manifest").fetchone()
                if row and row[0] and receipt == json.loads(row[0]):
                    return path
    raise ValueError("No local database matches the 1.9.0 review receipt. Supply the reviewed candidate with --db.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path)
    parser.add_argument("--userscript", type=Path, default=DEFAULT_USERSCRIPT)
    parser.add_argument("--version")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report allowlist changes without writing the userscript.",
    )
    args = parser.parse_args()

    source = args.userscript.read_text(encoding="utf-8")
    before = {name: extract_set(source, name) for name in (*SET_QUERIES, "BLOCKED_UNKNOWN_PRODUCT_IDS")}
    current_candidate = (
        args.userscript.resolve() == DEFAULT_USERSCRIPT.resolve()
        and re.search(r"(?m)^// @version\s+1\.9\.0$", source)
    )
    database = args.db or (reviewed_database(REPO_ROOT) if current_candidate else DEFAULT_DB)
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        if (not args.dry_run and current_candidate and database.resolve() == DEFAULT_DB.resolve()
                and not conn.execute("SELECT 1 FROM sqlite_master WHERE name='refresh_manifest'").fetchone()):
            raise ValueError("Use the reviewed 1.9.0 candidate database with --db to preserve the refreshed lists")
        allowlists = load_allowlists(conn)
    updated = regenerate(source, allowlists, args.version)
    if not args.dry_run:
        args.userscript.write_text(updated, encoding="utf-8")

    for name, ids in allowlists.items():
        after = set(ids)
        print(f"{name}: {len(after)} (added {len(after - before[name])}, removed {len(before[name] - after)})")
        if after - before[name]:
            print("  added: " + " ".join(sorted(after - before[name], key=int)))
        if before[name] - after:
            print("  removed: " + " ".join(sorted(before[name] - after, key=int)))
    if args.dry_run:
        print("Dry run: userscript was not changed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
