"""Resumable, isolated full catalogue capture. Never opens the canonical database."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import sqlite3
import time
import zlib
from collections import deque
from contextlib import closing
from pathlib import Path

import requests

import refresh_catalogue_membership as membership
import sync_ocado_database as sync
from ocado_chromium import chromium
from published_baseline import digest, encoded


def sitemap_index(root):
    """Freeze once, then always verify the original XML, index and every advertised part."""
    path = root / "sitemap-captures.json"
    if not path.exists():

        def read_xml(url, timeout):
            response = requests.get(url, timeout=timeout)
            response.raise_for_status()
            return response.content.decode("utf-8")

        membership.discovery_urls(root, fetch_text=read_xml)
    captures = json.loads(path.read_text())
    urls = [membership.INDEX]
    products, categories = {}, {}
    for i, entry in enumerate(captures):
        raw = (root / f"sitemap-{i}.xml").read_bytes()
        if entry["file"] != f"sitemap-{i}.xml" or hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            raise ValueError("Sitemap capture mismatch")
        items = membership.locations(raw)
        if not items:
            raise ValueError("Empty sitemap")
        if not i:
            urls.extend(u for u in items if "/sitemap-categories-" in u or "/sitemap-products-" in u)
            continue
        for url in items:
            if url.startswith("https://www.ocado.com/categories/"):
                slug, cid = url.removeprefix("https://www.ocado.com/categories/").rsplit("/", 1)
                categories[slug, cid] = None
            elif url.startswith("https://www.ocado.com/products/"):
                pid = sync.product_id_from_url(url)
                if not pid:
                    raise ValueError("Unrecognized product URL")
                products[pid] = url
    if not categories or not products or urls != [c["url"] for c in captures]:
        raise ValueError("Incomplete sitemap capture")
    parents = set()
    for slug, _ in categories:
        while "/" in slug:
            slug = slug.rsplit("/", 1)[0]
            parents.add(slug)
    # A path can occur under two different category IDs. Keep both crawl keys.
    leaves = {f"{slug}/{cid}": cid for slug, cid in sorted(categories) if slug not in parents}
    return digest(captures), leaves, products


def initialize(conn, binding):
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS binding(hash TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS pages(slug TEXT, token TEXT, next_token TEXT, received INTEGER,
          sha TEXT, payload BLOB, PRIMARY KEY(slug, token));
        CREATE TABLE IF NOT EXISTS details(id TEXT PRIMARY KEY, received INTEGER, sha TEXT, payload BLOB);
        CREATE TABLE IF NOT EXISTS errors(stage TEXT, item TEXT, received INTEGER, status INTEGER, message TEXT);
    """
    )
    with conn:
        if not conn.execute("SELECT 1 FROM binding").fetchone():
            conn.execute("INSERT INTO binding VALUES(?)", (binding,))
        if conn.execute("SELECT hash FROM binding").fetchall() != [(binding,)]:
            raise ValueError("Sitemaps differ from the original capture")


def pack(payload):
    raw = encoded(payload).encode()
    return hashlib.sha256(raw).hexdigest(), zlib.compress(raw, 3)


def unpack(sha, blob):
    raw = zlib.decompress(blob)
    if hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError("Data differs from captured source")
    return json.loads(raw)


def page_queue(conn, leaves):
    pages = {(s, t): n for s, t, n in conn.execute("SELECT slug,token,next_token FROM pages")}
    pending = deque()
    for slug in leaves:
        token = ""
        visited = set()
        while token is not None:
            if token in visited:
                raise ValueError(f"Repeated next page token for {slug}")
            visited.add(token)
            if (slug, token) not in pages:
                pending.append((slug, token))
                break
            token = pages.pop((slug, token))
    if pages:
        raise ValueError("Orphan category pages")
    return pending


def category_ids(products):
    ids = {str(p.get("retailerProductId") or "") for p in products}
    if any(not pid.isascii() or not pid.isdigit() for pid in ids):
        raise ValueError("Missing or invalid category product ID")
    return ids


def detail_error(pid, data):
    product = (data or {}).get("product") or {}
    if str(product.get("retailerProductId")) != pid or not product.get("name"):
        return "Missing or mismatched product"
    if not isinstance(data.get("bopData"), dict):
        return "No product detail section"


def collect(conn, browser, leaves, products, stage, concurrency):
    is_page = stage == "pages"
    if is_page:
        pending = page_queue(conn, leaves)
    else:
        ids = set(products)
        for sha, blob in conn.execute("SELECT sha,payload FROM pages"):
            ids.update(category_ids(unpack(sha, blob)))
        known = {row[0] for row in conn.execute("SELECT id FROM details")}
        if known - ids:
            raise ValueError("Unexpected detail IDs")
        pending = deque(sorted(ids - known))
    completed = conn.execute(f"SELECT count(*) FROM {stage}").fetchone()[0]
    initial = completed
    start = time.monotonic()
    print(stage, "captured", completed, "pending", len(pending), flush=True)
    retries = {}
    exhausted = []
    while pending:
        batch = [pending.popleft() for _ in range(min(len(pending), 40))]
        if is_page:
            items = [{"slugPath": s, "categoryId": leaves[s], "pageToken": t or None} for s, t in batch]
            rows = sync.browser_fetch_category_batch(browser, items, concurrency)
            results = {(r["slugPath"], r.get("pageToken") or ""): r for r in rows}
        else:
            rows = sync.browser_fetch_bop_batch(browser, batch, concurrency)
            results = {r["retailerProductId"]: r for r in rows}
        if len(rows) != len(batch) or set(batch) != set(results):
            raise ValueError("Invalid batch coverage")
        failed = 0
        with conn:
            for item, row in results.items():
                status = row.get("status")
                err = "Failed request" if row.get("error") or status != 200 else None
                if not err and not is_page:
                    err = detail_error(item, row.get("data"))
                if err:
                    failed += 1
                    conn.execute(
                        "INSERT INTO errors VALUES(?,?,?,?,?)",
                        (stage, encoded(item), int(time.time()), status, err),
                    )
                    retries[item] = retries.get(item, 0) + 1
                    if retries[item] < 3:
                        pending.append(item)
                    else:
                        exhausted.append(item)
                    continue
                if is_page:
                    slug, token = item
                    next_token = row.get("nextPageToken") or None
                    if next_token:
                        if (
                            next_token == token
                            or conn.execute(
                                "SELECT 1 FROM pages WHERE slug=? AND token=?", (slug, next_token)
                            ).fetchone()
                        ):
                            raise ValueError(f"Pagination loop for {slug}")
                        pending.append((slug, next_token))
                    category_ids(row["products"])
                    conn.execute(
                        "INSERT INTO pages VALUES(?,?,?,?,?,?)",
                        (slug, token, next_token, int(time.time()), *pack(row["products"])),
                    )
                else:
                    conn.execute(
                        "INSERT INTO details VALUES(?,?,?,?)", (item, int(time.time()), *pack(row["data"]))
                    )
                completed += 1
        if completed - initial == len(batch) or completed % 400 < len(batch) or not pending or failed:
            print(
                stage,
                completed,
                "pending",
                len(pending),
                "errors this batch",
                failed,
                "rate",
                round((completed - initial) / (time.monotonic() - start), 1),
                "/s",
                flush=True,
            )
        if failed and failed == len(batch) and len(batch) >= 10:
            raise RuntimeError(f"Paused on a full failed batch in {stage}, inspect errors before resuming")
        time.sleep(5 if failed else 0.25)
    if exhausted:
        raise RuntimeError(f"{len(exhausted)} unresolved {stage}, inspect errors before resuming")


def capture(root, concurrency):
    root.mkdir(parents=True, exist_ok=True)
    with (root / "capture.lock").open("a") as lock, closing(sqlite3.connect(root / "capture.sqlite")) as conn:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        binding, leaves, products = sitemap_index(root)
        initialize(conn, binding)
        with chromium() as browser:
            browser.get("https://www.ocado.com/")
            collect(conn, browser, leaves, products, "pages", concurrency)
            if page_queue(conn, leaves):
                raise ValueError("Incomplete category crawl")
            collect(conn, browser, leaves, products, "details", concurrency)
        print("Finished full capture", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--concurrency", type=int, default=4, choices=range(1, 9))
    args = parser.parse_args()
    capture(args.root, args.concurrency)
