"""Normalize a complete capture in isolation and freeze just the requested review cohort."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import subprocess
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

import build_ocado_database as builder
import capture_ocado_catalogue as capture
import classify_ocado_vegan as classifier
import published_baseline as policy
import review_current_unknowns as reviewer
import sync_ocado_database as sync
import update_userscript_allowlists as exporter

ROOT = Path(__file__).resolve().parents[1]
RELEASE = "1.8.0"
SCRIPT_SHA = "9dbe1c17fe15584ef0e7467d7c7f2e2f93f4b1d9a71f459414a414fab08ea7fd"
REVIEW = ("new", "unknown", "changed")
TEXT = ["id", "name", "brand", "type", "pack_size", "alcohol", "official_vegan", *sync.KNOWN_TEXT_COLUMNS]
STATE = "vegan_status,vegan_reason,coalesce(vegan_positive_block,0)"
PROOF = "vegan_audit_id,vegan_evidence_hash,vegan_policy_version,vegan_classifier_version,vegan_classified_at_epoch"


def readonly(path):
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    conn.execute("PRAGMA query_only=ON")
    conn.execute("BEGIN")
    return conn


def released_labels():
    script = subprocess.check_output(["git", "show", RELEASE + ":ocado-vegan-filter.user.js"], cwd=ROOT)
    if hashlib.sha256(script).hexdigest() != SCRIPT_SHA:
        raise ValueError("Release script has changed")
    ids = {}
    for group in (*exporter.SET_QUERIES, "BLOCKED_UNKNOWN_PRODUCT_IDS"):
        for pid in exporter.extract_set(script.decode(), group):
            if pid in ids:
                raise ValueError("Overlapping release labels")
            ids[pid] = group
    return ids


def validate_source(source, released):
    allowlists = exporter.load_allowlists(source)
    groups = {pid: group for group, ids in allowlists.items() for pid in ids}
    if any(groups.get(pid) != group for pid, group in released.items()):
        raise ValueError("Unexpected missing or changed release decision")
    if source.execute("SELECT 1 FROM products WHERE vegan_status IS NULL").fetchone():
        raise ValueError("Missing previous classification")


def source_binding(conn):
    """Bind prior facts, labels and audit IDs under the same read transaction."""
    h = hashlib.sha256()
    for query in (
        "SELECT * FROM products ORDER BY id",
        "SELECT * FROM product_flags ORDER BY product_id,flag",
        "SELECT * FROM product_categories ORDER BY product_id,category_path",
        "SELECT * FROM manufacturer_vegan_evidence ORDER BY product_id,field_title,content",
        "SELECT * FROM manufacturer_website_evidence ORDER BY product_id,run_id,source_id",
        "SELECT * FROM sync_runs ORDER BY id",
    ):
        for row in conn.execute(query):
            h.update(policy.encoded(row).encode() + b"\n")
    return h.hexdigest()


def context(conn, pid):
    value = policy.source_context(conn, pid)
    extras = [k for k in TEXT if k not in policy.SOURCE_FIELDS]
    row = conn.execute("SELECT " + ",".join(extras) + " FROM products WHERE id=?", (pid,)).fetchone()
    value["product"].update({k: v for k, v in zip(extras, row) if v not in (None, "")})
    return value


def changed_fields(before, after):
    """Compare actual text and dietary flags. URLs, offers and navigation are volatile."""

    def evidence(row):
        fields = {k: v for k in TEXT if (v := row["product"].get(k)) not in ("", None)}
        fields["flags"] = sorted(set(row["flags"]) - {"ocado_price_promise"})
        return fields

    old, new = evidence(before), evidence(after)
    return sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))


def scope_for(pid, released, previous, changed):
    if previous is None:
        return "new"
    if previous[0] == "unknown" or pid not in released:
        return "unknown"
    return "changed" if changed else "retain"


def create_stage(conn):
    # This is only called after an exclusive create of a new staging file.
    builder.create_schema(conn)
    classifier.ensure_classification_schema(conn)
    sync.ensure_sync_schema(conn)
    for name, kind in (
        ("vegan_audit_id", "INTEGER"),
        ("vegan_evidence_hash", "TEXT"),
        ("vegan_policy_version", "TEXT"),
        ("vegan_positive_block", "INTEGER DEFAULT 0"),
    ):
        sync.ensure_column(conn, "products", name, kind)
    conn.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_stage_nutrition ON product_nutrition(product_id);
        CREATE INDEX IF NOT EXISTS idx_stage_claims ON manufacturer_vegan_evidence(product_id);
        CREATE TABLE refresh_scope (
          id TEXT PRIMARY KEY, action TEXT NOT NULL, was_current INTEGER, previous_json TEXT NOT NULL,
          old_hash TEXT, fresh_hash TEXT, changed_fields TEXT NOT NULL, release_group TEXT
        );
        CREATE TABLE refresh_manifest (stage_json TEXT NOT NULL, activation_json TEXT);
    """
    )


def load_capture(conn, raw, root):
    binding, leaves, products = capture.sitemap_index(root)
    if raw.execute("SELECT hash FROM binding").fetchall() != [(binding,)] or capture.page_queue(raw, leaves):
        raise ValueError("Unfinished or inconsistent discovery")
    run = sync.start_sync_run(conn)
    pages = 0
    category_ids = set()
    fingerprint = hashlib.sha256(binding.encode())
    for slug, token, next_token, received, sha, blob in raw.execute("SELECT * FROM pages ORDER BY slug,token"):
        page = capture.unpack(sha, blob)
        path, cid = slug.rsplit("/", 1)
        category_ids.update(capture.category_ids(page))
        fingerprint.update(policy.encoded([slug, token, next_token, received, sha]).encode())
        for product in page:
            sync.stage_category_product(conn, run, path, product)
        conn.execute(
            """INSERT INTO sync_category_page_fetches
            (run_id,slug_path,category_id,page_token,attempt,status,product_count,next_page_token,fetched_at_epoch)
            VALUES(?,?,?,?,1,200,?,?,?)""",
            (run, path, cid, token or None, len(page), next_token, received),
        )
        pages += 1
    for pid, url in products.items():
        sync.upsert_basic_product(conn, pid, url=url, run_id=run, current_in_sitemap=1)
        sync.record_discovery(conn, run, pid, "sitemap", url=url)
    sync.apply_current_flags(conn, run)
    sync.apply_category_replacement(conn, run)
    expected = category_ids | products.keys()
    ids = {row[0] for row in raw.execute("SELECT id FROM details")}
    if not category_ids or not expected or ids != expected:
        raise ValueError(
            f"Incomplete detail fetches: {len(expected - ids)} missing, {len(ids - expected)} unexpected"
        )
    extra_fields = Counter()
    for n, (pid, received, sha, blob) in enumerate(raw.execute("SELECT * FROM details ORDER BY id"), 1):
        data = capture.unpack(sha, blob)
        error = capture.detail_error(pid, data)
        if error:
            raise ValueError(f"{pid}: {error}")
        for field in data["bopData"].get("fields") or []:
            title = field.get("title")
            if (
                title != "brand"
                and builder.field_column(title) not in builder.PRODUCT_COLUMNS
                and field.get("content")
            ):
                extra_fields[title] += 1
        fingerprint.update(policy.encoded([pid, received, sha]).encode())
        sync.apply_product_detail(conn, run, pid, data, 200)
        conn.execute("UPDATE product_detail_raw_latest SET fetched_at_epoch=? WHERE product_id=?", (received, pid))
        conn.execute(
            """INSERT INTO product_detail_fetches(run_id,product_id,attempt,status,fetched_at_epoch)
                        VALUES(?,?,1,200,?)""",
            (run, pid, received),
        )
        if n % 5000 == 0:
            print("Normalized", n, "of", len(ids), flush=True)
    if extra_fields:
        raise ValueError(f"Unmapped source fields: {extra_fields}")
    sync.finalize_product_flags(conn, run)
    counts = dict(
        category_count=len(leaves),
        category_pages_succeeded=pages,
        category_products_discovered=len(category_ids),
        sitemap_products_discovered=len(products),
        detail_fetch_succeeded=len(ids),
    )
    for k, v in counts.items():
        sync.record_run_count(conn, run, k, v)
    errors = dict(raw.execute("SELECT stage,count(*) FROM errors GROUP BY stage"))
    sync.record_run_count(conn, run, "category_pages_attempted", pages + errors.get("pages", 0))
    sync.record_run_count(conn, run, "detail_fetch_attempted", len(ids) + errors.get("details", 0))
    started = raw.execute("SELECT min(received) FROM pages").fetchone()[0]
    ended = raw.execute("SELECT max(received) FROM details").fetchone()[0]
    conn.execute("UPDATE sync_runs SET started_at_epoch=? WHERE id=?", (started, run))
    sync.finish_sync_run(conn, run, "completed")
    return ids, dict(
        counts,
        sitemap_hash=binding,
        capture_hash=fingerprint.hexdigest(),
        recovered_attempts=errors,
        started_at_epoch=started,
        last_detail_epoch=ended,
        category_only=len(category_ids - products.keys()),
    )


def define_scope(source, dest, current, released):
    prior = {r[0]: r[1:] for r in source.execute(f"SELECT id,current_on_ocado,{STATE},{PROOF} FROM products")}
    old_current = {pid for pid, row in prior.items() if row[0]}
    if not len(old_current) * 0.8 <= len(current) <= len(old_current) * 1.2:
        raise ValueError("Inspect unexpected membership change")
    counts, changes = Counter(), Counter()
    h = hashlib.sha256()
    for pid in sorted(current | prior.keys()):
        old = prior.get(pid)
        previous = old[1:] if old else None
        before = context(source, pid) if old else None
        after = context(dest, pid) if pid in current else None
        diff = changed_fields(before, after) if before and after else []
        if after:
            action = scope_for(pid, released, previous, diff)
            changes.update(diff)
        else:
            action = "historical"
            dest.execute(
                "INSERT INTO products(id,name,brand,url,current_on_ocado) VALUES(?,?,?,?,0)",
                (pid, *(before["product"].get(k) for k in ("name", "brand", "url"))),
            )
        if action not in REVIEW:
            dest.execute(
                "UPDATE products SET vegan_status=?,vegan_reason=?,vegan_positive_block=? WHERE id=?",
                (*previous[:3], pid),
            )
        row = (
            pid,
            action,
            old[0] if old else None,
            policy.encoded(previous),
            policy.digest(before) if before else None,
            policy.digest(after) if after else None,
            policy.encoded(diff),
            released.get(pid),
        )
        dest.execute("INSERT INTO refresh_scope VALUES(?,?,?,?,?,?,?,?)", row)
        h.update(policy.encoded(row).encode() + b"\n")
        counts[action] += 1
    return dict(
        scope_hash=h.hexdigest(),
        counts=dict(counts),
        changed_field_counts=dict(changes),
        reviewed=sum(counts[k] for k in REVIEW),
        all_known=len(prior.keys() | current),
        previously_current=len(old_current),
        current=len(current),
        removed=len(old_current - current),
        returned=len((current - old_current) & prior.keys()),
    )


def stage(db, root):
    target = root / "fresh.sqlite"
    released = released_labels()
    with closing(readonly(db)) as source, closing(readonly(root / "capture.sqlite")) as raw:
        validate_source(source, released)
        target.touch(exist_ok=False)
        with closing(sqlite3.connect(target)) as dest, dest:
            create_stage(dest)
            current, manifest = load_capture(dest, raw, root)
            manifest.update(define_scope(source, dest, current, released))
            manifest.update(release=RELEASE, script_sha256=SCRIPT_SHA, before_hash=source_binding(source))
            dest.execute("INSERT INTO refresh_manifest(stage_json) VALUES(?)", (policy.encoded(manifest),))
        reviewer.write_json(root / "stage.json", manifest)
        print(json.dumps(manifest, indent=2), flush=True)


def staged_manifest(conn):
    exporter_state = conn.execute("SELECT stage_json,activation_json FROM refresh_manifest").fetchall()
    if len(exporter_state) != 1:
        raise ValueError("Missing or duplicate stage receipt")
    manifest = json.loads(exporter_state[0][0])
    if manifest["script_sha256"] != SCRIPT_SHA or manifest["release"] != RELEASE:
        raise ValueError("Wrong release binding")
    h = hashlib.sha256()
    for row in conn.execute("SELECT * FROM refresh_scope ORDER BY id"):
        h.update(policy.encoded(row).encode() + b"\n")
    if h.hexdigest() != manifest["scope_hash"]:
        raise ValueError("Frozen selection changed")
    if conn.execute("SELECT count(*) FROM products").fetchone()[0] != manifest["all_known"]:
        raise ValueError("Product membership changed")
    return manifest


def bind_sources(conn, evidence):
    """Exact ID/identity matches only. Include sources for independent evaluation, never as decisions."""
    by_id = {}
    for item in evidence:
        if set(item) != {"key", "url", "date", "title", "quote", "scope", "products"}:
            raise ValueError("Incomplete manufacturer source")
        if (
            not item["url"].startswith("https://")
            or not item["products"]
            or not all(
                isinstance(item[k], str) and item[k].strip() for k in ("quote", "date", "scope", "title", "key")
            )
        ):
            raise ValueError("Unbound manufacturer source")
        for pid, identity in item["products"].items():
            row = conn.execute(
                "SELECT name,brand,pack_size,action FROM products JOIN refresh_scope USING(id) WHERE id=?", (pid,)
            ).fetchone()
            if not row or list(row[:3]) != identity or row[3] not in REVIEW:
                raise ValueError(f"Unexpected or stale manufacturer source: {pid}")
            field = "website_" + item["key"]
            claims = by_id.setdefault(pid, {})
            if field in claims:
                raise ValueError(f"Duplicate manufacturer evidence for {pid}")
            claims[field] = {k: v for k, v in item.items() if k != "products"}
    return by_id


def reviewed_context(conn, pid, fresh_hash, sources):
    value = context(conn, pid)
    if policy.digest(value) != fresh_hash:
        raise ValueError(f"Stale fresh product information: {pid}")
    if pid in sources:
        value["manufacturer_websites"] = {}
        for field, source in sources[pid].items():
            value["product"][field] = source["quote"]
            value["manufacturer_websites"][field] = {k: source[k] for k in ("url", "title", "date", "scope")}
    return value


def combined_sources(original, additional):
    """Add newly located manufacturer pages without replacing any of the earlier evidence."""
    if not additional:
        raise ValueError("Missing new manufacturer evidence")
    combined = {}
    for pid, extra in additional.items():
        previous = original.get(pid, {})
        if set(previous) & set(extra) or {s["url"] for s in previous.values()} & {s["url"] for s in extra.values()}:
            raise ValueError(f"Duplicate manufacturer evidence for {pid}")
        combined[pid] = {**previous, **extra}
    return combined


def supplement_directories(root):
    """Find sequential, independently frozen groups of new manufacturer evidence."""
    paths = [p for p in root.glob("supplement*") if p.is_dir()]
    ordered = [root / ("supplement" if i == 1 else f"supplement-{i}") for i in range(1, len(paths) + 1)]
    if set(paths) != set(ordered):
        raise ValueError("Missing or misnamed manufacturer review directory")
    return ordered


def freeze(db, root, evidence, *, supplement=False):
    """Use the independent reading protocol on this refresh's frozen SQLite cohort."""
    with closing(readonly(db)) as source, closing(readonly(root / "fresh.sqlite")) as fresh:
        validate_source(source, released_labels())
        manifest = staged_manifest(fresh)
        if manifest != json.loads((root / "stage.json").read_text()) or manifest["before_hash"] != source_binding(
            source
        ):
            raise ValueError("Catalogue or previous decisions changed after staging")
        if fresh.execute("SELECT 1 FROM refresh_manifest WHERE activation_json IS NOT NULL").fetchone():
            raise ValueError("Already activated")
        sources = bind_sources(fresh, evidence)
        directory = root / "review"
        if supplement:
            earlier = json.loads((directory / "manifest.json").read_text())
            initial = json.loads((directory / "sources.json").read_text())
            if earlier["stage_hash"] != policy.digest(manifest) or earlier["evidence_hash"] != policy.digest(
                initial
            ):
                raise ValueError("Initial evidence changed")
            with closing(readonly(directory / "review.sqlite")) as first:
                if first.execute("SELECT count(result_json) FROM products").fetchone()[0] != manifest["reviewed"]:
                    raise ValueError("Finish initial readings before adding manufacturer evidence")
            sources = combined_sources(bind_sources(fresh, initial), sources)
            groups = supplement_directories(root)
            for group in groups:
                with closing(readonly(group / "review.sqlite")) as prior:
                    for pid, done in prior.execute("SELECT id,result_json IS NOT NULL FROM products"):
                        if pid in sources:
                            raise ValueError(f"Additional evidence already reviewed for {pid}")
                        if not done:
                            raise ValueError("Finish existing manufacturer readings first")
            directory = root / (f"supplement-{len(groups) + 1}" if groups else "supplement")
        directory.mkdir(exist_ok=False)
        with closing(reviewer.connect(directory)) as queue, queue:
            queue.executescript(
                """
              CREATE TABLE products(id TEXT PRIMARY KEY, context_json TEXT NOT NULL, context_hash TEXT NOT NULL,
                                    batch INTEGER NOT NULL, result_json TEXT);
              CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """
            )
            bindings = []
            batch = count = size = 0
            query = """SELECT id,action,fresh_hash,current_on_ocado,vegan_status
                       FROM refresh_scope JOIN products USING(id) ORDER BY id"""
            for pid, action, hashed, current, status in fresh.execute(query):
                if (action == "historical") != (current == 0) or (status is None) != (action in REVIEW):
                    raise ValueError(f"Inconsistent review selection: {pid}")
                if action not in REVIEW or (supplement and pid not in sources):
                    continue
                value = reviewed_context(fresh, pid, hashed, sources)
                raw = policy.encoded(value)
                if count and (count >= 32 or size + len(raw) > 100000):
                    batch += 1
                    count = size = 0
                bound = policy.digest(value)
                queue.execute("INSERT INTO products VALUES(?,?,?,?,NULL)", (pid, raw, bound, batch))
                bindings.append([pid, bound])
                count += 1
                size += len(raw)
            if not bindings or len(bindings) != (len(sources) if supplement else manifest["reviewed"]):
                raise ValueError("Review cohort count mismatch")
            frozen = dict(
                version=reviewer.VERSION,
                created_at_epoch=int(time.time()),
                scope_hash=manifest["scope_hash"],
                capture_hash=manifest["capture_hash"],
                stage_hash=policy.digest(manifest),
                evidence_hash=policy.digest(evidence),
                products_with_website_sources=len(sources),
                cohort=len(bindings),
                cohort_hash=policy.digest(bindings),
                primary=reviewer.PRIMARY,
                arbitration=reviewer.ARBITRATION,
                code_hash=reviewer.code_hash(),
                prompt_hash=policy.digest(reviewer.PROMPT),
                batches=batch + 1,
                status="frozen",
            )
            if supplement:
                frozen["parent"] = policy.digest(earlier)
            queue.executemany(
                "INSERT INTO metadata VALUES(?,?)", [(k, policy.encoded(v)) for k, v in frozen.items()]
            )
            reviewer.write_json(directory / "sources.json", evidence)
            reviewer.write_json(directory / "manifest.json", frozen)
        print(json.dumps(frozen, indent=2), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["stage", "freeze", "supplement"])
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--db", type=Path, default=ROOT / "ocado_products.sqlite")
    p.add_argument("--evidence", type=Path)
    args = p.parse_args()
    if args.command == "stage":
        stage(args.db, args.root)
    else:
        freeze(
            args.db,
            args.root,
            json.loads(args.evidence.read_text()) if args.evidence else [],
            supplement=args.command == "supplement",
        )
