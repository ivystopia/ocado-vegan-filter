"""Reconstruct the testing userscript from 1.8.0 and the portable review records, without local databases."""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

import apply_catalogue_review as app
import prepare_catalogue_review as prep
import published_baseline as policy
import update_userscript_allowlists as exporter

VERSION = "1.9.0"
# Only this browser-tested build may supply a new runtime. The catalogue-only
# candidate is still reconstructed from the published 1.8.0 script verbatim.
TESTED_SCRIPT_SHA = "5d02700dfa14586c3d38849d8da9207c59a381a37f8e5ae97d1c87a791305cba"
GROUPS = {
    ("vegan", "tagged", 0): "OFFICIAL_VEGAN_PRODUCT_IDS",
    ("vegan", "manufacturer", 0): "MANUFACTURER_OR_NAME_VEGAN_PRODUCT_IDS",
    ("vegan", "name", 0): "MANUFACTURER_OR_NAME_VEGAN_PRODUCT_IDS",
    ("vegan", "ingredients", 0): "INGREDIENTS_VEGAN_PRODUCT_IDS",
    ("nonvegan", None, 0): "KNOWN_NON_VEGAN_PRODUCT_IDS",
    ("unknown", None, 1): "BLOCKED_UNKNOWN_PRODUCT_IDS",
    ("unknown", None, 0): None,
}


def with_tested_runtime(original, script):
    """Keep the published metadata, counts and ordered ID blocks as the export inputs."""
    if hashlib.sha256(script.encode()).hexdigest() != TESTED_SCRIPT_SHA:
        return original

    def parts(source):
        code = source.index("(function () {")
        ids = source.index("  // Products Ocado officially tagged vegan.", code)
        tail = source.index("  function addStyles()", ids)
        return source[:code], source[code:ids], source[ids:tail], source[tail:]

    header, _, ids, _ = parts(original)
    _, setup, _, runtime = parts(script)
    return header + setup + ids + runtime


def check_script(original, script, expected):
    if hashlib.sha256(original.encode()).hexdigest() != prep.SCRIPT_SHA:
        raise ValueError("Incorrect starting script")
    template = with_tested_runtime(original, script)
    if script != exporter.regenerate(template, expected, VERSION):
        raise ValueError("Script differs from the exact reviewed upgrade")
    if re.findall(r"^// @version\s+(\S+)$", script, re.M) != [VERSION]:
        raise ValueError("Version metadata mismatch")
    stats, seen = {}, set()
    for group, items in expected.items():
        before = exporter.extract_set(original, group)
        body = script.split(f"const {group} = new Set(", 1)[1].split("`", 2)[1]
        ids = body.split()
        current = set(ids)
        if len(current) != len(ids) or seen & current or current != set(items) or len(current) != len(items):
            raise ValueError(f"Duplicate, overlapping or mismatched IDs in {group}")
        seen.update(current)
        stats[group] = dict(
            before=len(before), after=len(current), added=len(current - before), removed=len(before - current)
        )
    return stats, template == original


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def review_contract(directory, bindings):
    manifest = read_json(directory / "manifest.json")
    accounting = read_json(directory / "accounting.json")
    if (
        not accounting["complete"]
        or accounting["cohort"] != len(bindings)
        or manifest["cohort"] != len(bindings)
        or manifest["evidence_hash"] != policy.digest(read_json(directory / "sources.json"))
        or manifest["cohort_hash"] != policy.digest(bindings)
        or accounting["cohort_hash"] != manifest["cohort_hash"]
        or accounting["traceable_fresh_readings"] != 2 * (len(bindings) + accounting["arbitrated_products"])
    ):
        raise ValueError("Incomplete review or changed source bindings")
    return manifest


def verify(audit, userscript):
    stage = read_json(audit / "stage.json")
    receipt = read_json(audit / "application.json")
    if receipt["stage_hash"] != policy.digest(stage) or read_json(audit / "preview.json") != {
        k: v for k, v in receipt.items() if k != "run"
    }:
        raise ValueError("Unmatched activation and preview")
    released = prep.released_labels()
    expected = {group: [] for group in (*exporter.SET_QUERIES, "BLOCKED_UNKNOWN_PRODUCT_IDS")}
    scope, reviews, all_known, current = Counter(), Counter(), Counter(), Counter()
    seen, primary, supplement = set(), [], []
    holds, confirmations = {}, {}
    selection = hashlib.sha256()
    ledger = hashlib.sha256()
    with (
        gzip.open(audit / "scope.jsonl.gz", "rb") as entries,
        gzip.open(audit / "readings.jsonl.gz", "rt", encoding="utf-8") as readings,
        (audit / "decisions.csv").open(newline="", encoding="utf-8") as summaries,
    ):
        summary = csv.DictReader(summaries)
        for line in entries:
            selection.update(line)
            pid, action, _, previous_json, _, fresh, changed, public = json.loads(line)
            previous = json.loads(previous_json)
            if pid in seen or public != released.get(pid) or not re.fullmatch("[0-9]+", pid):
                raise ValueError(f"Invalid ID or release binding: {pid}")
            seen.add(pid)
            if public and GROUPS[tuple(previous[:3])] != public:
                raise ValueError(f"Lost previous decision: {pid}")
            if action != (
                "historical" if fresh is None else prep.scope_for(pid, released, previous, json.loads(changed))
            ):
                raise ValueError(f"Unexpected selection: {pid}")
            scope[action] += 1
            if action in prep.REVIEW:
                item = json.loads(next(readings))
                row = next(summary)
                final = item.pop("final")
                source = item.pop("source", None)
                binding = item["context_hash"]
                prior_status, prior_reason = previous[:2] if previous else ("new", None)
                if (
                    item.pop("id") != pid
                    or row["id"] != pid
                    or row["url"] != f"https://www.ocado.com/products/{pid}"
                    or row["public_group"] != (public or "")
                    or row["previous_status"] != prior_status
                    or row["previous_reason"] != (prior_reason or "")
                    or row["arbitrated"] != str(int(bool(item["readings"]["arbitration"])))
                    or row["supplement"] != str(int(item["initial"] is not None))
                    or (source is not None and row["name"] != source["product"]["name"])
                    or row["source_sha256"] != binding
                    or item["previous"] != previous
                    or item["fresh_hash"] != fresh
                    or row["scope"] != action
                    or item["scope"] != action
                    or row["changed_fields"] != ",".join(json.loads(changed))
                    or row["rationale"] != final["rationale"]
                ):
                    raise ValueError(f"Unmatched decision: {pid}")
                state = (final["status"], final["reason"], final["block"])
                if state != (row["status"], row["reason"] or None, int(row["block"])):
                    raise ValueError(f"Summary differs from final decision: {pid}")
                if source is not None and (
                    policy.digest(source) != binding
                    or app.proposed(source, item["readings"], previous, item["override"], item["confirmation"])
                    != final
                ):
                    raise ValueError(f"Unmatched reviewed source: {pid}")
                if (state[0] == "vegan" or item["override"] or item["initial"]) and source is None:
                    raise ValueError(f"Missing positive or supervisory source: {pid}")
                if state[0] == "nonvegan" or state[2]:
                    safety = item["safety"]
                    if (safety["product_id"], safety["status"], safety["context_hash"]) != (
                        pid,
                        state[0],
                        policy.digest(safety["context"]),
                    ):
                        raise ValueError(f"Missing safety review: {pid}")
                if item["override"]:
                    holds[pid] = item["override"]
                if item["confirmation"]:
                    confirmations[pid] = item["confirmation"]
                primary.append([pid, (item["initial"] or item)["context_hash"]])
                if item["initial"]:
                    supplement.append([pid, binding])
                app.update_digest(ledger, pid, final, item)
                reviews[state[0]] += 1
                if state[2]:
                    reviews["blocks"] += 1
            else:
                state = tuple(previous[:3])
            group = GROUPS[state]
            if group:
                expected[group].append(pid)
            all_known[state[0]] += 1
            if fresh is not None:
                current[state[0]] += 1
        if next(summary, None) or next(readings, None):
            raise ValueError("Unexpected extra decisions")
    if (
        not released.keys() <= seen
        or scope != stage["counts"]
        or selection.hexdigest() != stage["scope_hash"]
        or len(seen) != stage["all_known"]
        or sum(current.values()) != stage["current"]
        or reviews != receipt["decisions"]
        or ledger.hexdigest() != receipt["decisions_hash"]
        or policy.digest(holds) != receipt["holds"]
        or holds != read_json(audit / "holds.json")
        or policy.digest(confirmations) != receipt["confirmations"]
        or confirmations != read_json(audit / "confirmations.json")
    ):
        raise ValueError("Incomplete membership, altered evidence or differing decisions")
    initial = review_contract(audit, primary)
    if initial["stage_hash"] != receipt["stage_hash"] or initial["cohort_hash"] != receipt["cohort_hash"]:
        raise ValueError("Incorrect initial review")
    extra_hashes, pending = {}, dict(supplement)
    for directory in prep.supplement_directories(audit):
        ids = {pid for page in read_json(directory / "sources.json") for pid in page["products"]}
        if not ids or not ids <= pending.keys():
            raise ValueError("Overlapping or unknown manufacturer evidence")
        extra = review_contract(directory, [[pid, pending.pop(pid)] for pid in sorted(ids)])
        if extra["parent"] != policy.digest(initial):
            raise ValueError("Incorrect additional review")
        extra_hashes[directory.name] = policy.digest(extra)
    if pending or extra_hashes != receipt["supplement"]:
        raise ValueError("Missing or mismatched additional review")
    original = subprocess.check_output(["git", "show", prep.RELEASE + ":ocado-vegan-filter.user.js"], cwd=prep.ROOT)
    script = userscript.read_bytes()
    groups, runtime_unchanged = check_script(original.decode(), script.decode(), expected)
    return dict(
        version=VERSION,
        script_sha256=hashlib.sha256(script).hexdigest(),
        sets=groups,
        all_known=dict(all_known),
        current=dict(current),
        reviewed=len(primary),
        additional_manufacturer_readings_for=len(supplement),
        holds=len(holds),
        exact_regeneration=True,
        runtime_unchanged=runtime_unchanged,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", type=Path, default=prep.ROOT / "audit" / ("catalogue-" + VERSION))
    parser.add_argument("--userscript", type=Path, default=exporter.DEFAULT_USERSCRIPT)
    args = parser.parse_args()
    print(json.dumps(verify(args.audit, args.userscript), indent=2))
