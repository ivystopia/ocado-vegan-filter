"""Preview, verify and activate a catalogue review in the isolated candidate database."""

from __future__ import annotations

import argparse
import csv
import fcntl
import gzip
import hashlib
import json
import re
import shutil
import sqlite3
from collections import Counter
from contextlib import ExitStack, closing
from datetime import UTC, datetime
from pathlib import Path

import codex_evidence
import prepare_catalogue_review as prep
import published_baseline as policy
import report_unknown_review as reporting
import review_current_unknowns as reviewer
import reviewed_safety

VERSION = "catalogue-review-1.9.0"
ROLES = {
    "primary-1": reviewer.PRIMARY,
    "primary-2": reviewer.PRIMARY,
    "arbitration-1": reviewer.ARBITRATION,
    "arbitration-2": reviewer.ARBITRATION,
}


def check_attempts(root, threads=None):
    """Check role, model, isolation, quota and retained response for every attempt."""
    finished = {}
    if threads is None:
        threads = set()
    admissions = {}
    for path in (root / "passes").glob("*/*.admissions.jsonl"):
        for line in path.read_text().splitlines():
            row = json.loads(line)
            if row["call_id"] in admissions or path.name != f"{row['stage']}.attempts.admissions.jsonl":
                raise ValueError("Duplicate or misattributed admission")
            admissions[row["call_id"]] = path.parent, row
    for path in (root / "passes").glob("*/*.attempts.jsonl"):
        for line in path.read_text().splitlines():
            record = json.loads(line)
            role = record["stage"]
            if role not in ROLES or ROLES[role] != (record["model"], record["reasoning_effort"]):
                raise ValueError("Unexpected classifier or reasoning effort")
            if record["call_id"] in finished or path.name != f"{role}.attempts.jsonl":
                raise ValueError("Duplicate or misattributed attempt")
            finished[record["call_id"]] = record["started_at_epoch"] + record.get("duration_seconds", 0)
            if not record["invocation_started"]:
                continue
            parent, admission = admissions.pop(record["call_id"], (None, {}))
            fields = (
                "model",
                "reasoning_effort",
                "stage",
                "product_ids",
                "context_hash",
                "isolation_version",
                "prompt_version",
                "started_at_epoch",
            )
            if parent != path.parent or any(admission[k] != record[k] for k in fields):
                raise ValueError("Missing or mismatched invocation admission")
            codex_evidence.require_included_allowance(record["quota_before"])
            if (
                record["isolation_version"] != codex_evidence.ISOLATION_VERSION
                or record["prompt_version"] != reviewer.VERSION
                or record["service_tier"] != "standard"
            ):
                raise ValueError("Incorrect isolation contract")
            started = [e["thread_id"] for e in record["events"] if e["type"] == "thread.started"]
            if len(started) != 1 or not started[0] or started[0] in threads:
                raise ValueError("Missing or repeated independent session")
            threads.add(started[0])
            if "parsed_response" in record and json.loads(record["raw_response"]) != record["parsed_response"]:
                raise ValueError("Raw reading changed")
    if admissions:
        raise ValueError("Unaccounted invocation admissions")
    return finished


def validate_result(value, result):
    primary, arbitration = result["primary"], result["arbitration"]
    if (
        len(primary) != 2
        or len(set(result["call_ids"])) != len(result["call_ids"])
        or len(result["call_ids"]) < (4 if arbitration else 2)
    ):
        raise ValueError("Non-independent primary passes")
    disagreement = len({(d["status"], d["reason"]) for d in primary}) == 2
    if disagreement != (arbitration is not None) or (disagreement and len(arbitration) != 2):
        raise ValueError("Incorrect arbitration")
    for reading in primary + (arbitration or []):
        reviewer.validate_payload({"decisions": [reading]}, [value])
    if result["decision"] != reviewer.merge(primary, arbitration):
        raise ValueError("Changed merge")


def selection(db):
    query = """SELECT id,action,fresh_hash,previous_json,changed_fields,release_group
               FROM refresh_scope WHERE action IN ('new','unknown','changed') ORDER BY id"""
    return {row[0]: row[1:] for row in db.execute(query)}


def check_scope(conn, manifest, *, applied):
    """Require all previous IDs, exact retained labels and a current, complete capture."""
    if conn.execute("SELECT status FROM sync_runs ORDER BY id DESC LIMIT 1").fetchone() != ("completed",):
        raise ValueError("Incomplete catalogue sync")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='sync_context_baseline'").fetchone():
        raise ValueError("Unresolved sync baseline")
    query = f"""SELECT id,action,current_on_ocado,has_full_product_detail,last_detail_fetch_status,
                previous_json,fresh_hash,{prep.STATE} FROM products JOIN refresh_scope USING(id) ORDER BY id"""
    counts = Counter()
    for pid, action, current, full, status, raw, hashed, *actual in conn.execute(query):
        counts[action] += 1
        if current != int(action != "historical"):
            raise ValueError(f"Membership mismatch: {pid}")
        if current:
            if (full, status) != (1, 200) or policy.digest(prep.context(conn, pid)) != hashed:
                raise ValueError(f"Stale or missing product details: {pid}")
        if action not in prep.REVIEW:
            if actual != json.loads(raw)[:3]:
                raise ValueError(f"Out-of-scope decision changed: {pid}")
        elif not applied and actual != [None, None, 0]:
            raise ValueError(f"Unexpected preliminary decision: {pid}")
    if counts != manifest["counts"] or sum(counts.values()) != manifest["all_known"]:
        raise ValueError("Scope does not match stage")


def confirmed_exclusion(value, confirmation, readings):
    """Check a manually scoped animal-free statement against both reviewers' quotations."""
    field = confirmation.get("field")
    quote = confirmation.get("quote")
    text = value["product"].get(field)
    if (
        len(readings) != 2
        or not isinstance(text, str)
        or not isinstance(quote, str)
        or "animal" not in quote.lower()
    ):
        return False
    if field in value.get("manufacturer_websites", {}):
        if (
            text != quote
            or not re.search(
                r"\b(?:(?:no|without|non)[ -]animal|animal[ -]free|"
                r"(?:free (?:of|from)|none of our products|do(?:es)? not (?:use|contain)|don['’]t use)"
                r"[^.!?]{0,65}\banimals?)\b",
                quote,
                re.I,
            )
            or not re.search(
                r"\b(?:animal[ -](?:(?:by[ -]?)?products?|derived|free)|derived from animals?|"
                r"ingredients derived from animal|non[ -]animal|"
                r"does not contain any ingredients from animal origin(?=\.?$))\b",
                quote,
                re.I,
            )
            or re.search(r"\b(?:not animal[ -]free|(?:may|could) (?:also )?contain)\b", quote, re.I)
        ):
            return False
    elif field in ("features", "detailed_description", "brand_marketing", "further_description"):
        # Product information can carry the supplier's own explicit exclusion.
        # Keep the full sentence or feature, including any qualifications.
        if quote not in re.split(r"(?<=[.!?])\s+", text):
            return False
        # A standalone footnote can spell out what the formula claim covers.
        explicit_denial = re.fullmatch(
            r"[*†‡ ]*(?:does|do) not contain (?:any )?(?:animal or )?animal[ -]derived (?:products|ingredients)\.?",
            quote,
            re.I,
        )
        if not explicit_denial and (
            not re.search(
                r"\b(?:(?:no |without |only non-|free from (?:[\w -]+, )*)"
                r"animal[ -]derived ingredients|animal[ -]free)\b",
                quote,
                re.I,
            )
            or re.search(r"\b(?:not|except|unless|only some|may contain)\b", quote, re.I)
        ):
            return False
    else:
        return False
    return all(
        any(
            q["field"] == field and "animal" in q["quote"].lower() and (q["quote"] in quote or quote in q["quote"])
            for q in reading["support"]
        )
        for reading in readings
    )


def proposed(value, result, previous, correction=None, confirmation=None):
    """Supervisory holds may withhold a label but can never create a positive."""
    validate_result(value, result)
    d = result["decision"]
    chosen = result["arbitration"] or result["primary"]
    pid = value["product"]["id"]
    status, reason, block = d["status"], d["reason"], 0
    rationale = d["rationale"]
    basis_issue = next((issue for r in chosen if (issue := reviewer.positive_basis_issue(r))), None)
    # Some manufacturers explicitly exclude animal ingredients without using
    # the word vegan. Require an individual review of the entire quoted
    # statement and its scope, in addition to both independent readings.
    if confirmation is not None:
        if (
            set(confirmation) != {"context_hash", "field", "quote", "rationale"}
            or correction is not None
            or not basis_issue
            or (status, reason) != ("vegan", "manufacturer")
            or confirmation["context_hash"] != policy.digest(value)
            or not confirmation["rationale"].strip()
            or not confirmed_exclusion(value, confirmation, chosen)
        ):
            raise ValueError(f"Invalid manufacturer confirmation: {pid}")
        rationale = confirmation["rationale"]
    elif status == "vegan" and basis_issue:
        status, reason, rationale = "unknown", None, basis_issue
    if correction is not None:
        if (
            set(correction) != {"context_hash", "status", "block", "rationale", "support"}
            or correction["status"] != "unknown"
            or correction["block"] not in (0, 1)
            or correction["context_hash"] != policy.digest(value)
            or not correction["rationale"].strip()
            or not correction["support"]
        ):
            raise ValueError(f"Invalid review hold: {pid}")
        for q in correction["support"]:
            text = value["product"].get(q["field"])
            if (
                set(q) != {"field", "quote"}
                or not isinstance(text, str)
                or not q["quote"].strip()
                or q["quote"] not in text
            ):
                raise ValueError(f"Invalid hold quotation: {pid}")
        status, reason, block, rationale = "unknown", None, correction["block"], correction["rationale"]
    if status == "unknown" and previous and previous[2]:
        block = 1
    if (
        status == "unknown"
        and not block
        and (
            value["product"]["official_vegan"]
            or "vegan" in value["flags"]
            or re.search(r"\bvegan\b", value["product"]["name"], re.I | re.ASCII)
        )
    ):
        raise ValueError(f"Inspect unresolved live vegan claim: {pid}")
    return {"status": status, "reason": reason, "block": block, "rationale": rationale}


def safety_finding(conn, pid, final, result, hold, completed):
    """Keep reviewed animal content and unresolved conflicts tied to current Ocado fields."""
    if final["status"] != "nonvegan" and not final["block"]:
        return None
    context = policy.source_context(conn, pid)
    support = []
    readings = result["arbitration"] or result["primary"]
    for reading in [hold] if hold else readings:
        for q in reading["support"]:
            if isinstance(context["product"].get(q["field"]), str) and q not in support:
                support.append(q)
    if final["block"]:
        finding = "unresolved_evidence_conflict"
    else:
        finding = "confirmed_animal_content"
    stamp = max(completed[cid] for cid in result["call_ids"])
    record = dict(
        product_id=pid,
        status=final["status"],
        finding=finding,
        support=support,
        context=context,
        context_hash=policy.digest(context),
        rationale=final["rationale"],
        reviewed_on=datetime.fromtimestamp(stamp, UTC).date().isoformat(),
        reviewed_by="Independent Ocado review" if not hold else "Supervisory source review",
        scope=reviewer.SCOPE,
    )
    try:
        reviewed_safety.validate_review(conn, record)
    except ValueError as exc:
        raise ValueError(f"Inspect safety evidence for {pid}: {exc}") from exc
    return record


def check_selection(fresh, review, root, manifest, parent=None):
    frozen = json.loads((root / "manifest.json").read_text())
    evidence = json.loads((root / "sources.json").read_text())
    metadata = {k: json.loads(v) for k, v in review.execute("SELECT key,value FROM metadata")}
    if (
        metadata != frozen
        or frozen["stage_hash"] != policy.digest(manifest)
        or frozen["evidence_hash"] != policy.digest(evidence)
        or frozen["code_hash"] != reviewer.code_hash()
        or frozen["prompt_hash"] != policy.digest(reviewer.PROMPT)
        or tuple(frozen["primary"]) != reviewer.PRIMARY
        or tuple(frozen["arbitration"]) != reviewer.ARBITRATION
    ):
        raise ValueError("Frozen review contract changed")
    expected = selection(fresh)
    sources = prep.bind_sources(fresh, evidence)
    if parent is not None:
        if frozen.get("parent") != policy.digest(parent):
            raise ValueError("Mismatched manufacturer review parent")
        expected = {pid: v for pid, v in expected.items() if pid in sources}
    elif len(expected) != manifest["reviewed"] or "parent" in frozen:
        raise ValueError("Wrong initial cohort")
    bindings = [list(r) for r in review.execute("SELECT id,context_hash FROM products ORDER BY id")]
    if (
        [pid for pid, _ in bindings] != list(expected)
        or policy.digest(bindings) != frozen["cohort_hash"]
        or len(bindings) != frozen["cohort"]
    ):
        raise ValueError("Incomplete or changed review cohort")
    return expected, sources, frozen


def additional_readings(fresh, directory, manifest, sources, parent):
    """Use every result from the additional evidence cohort. Preserve the initial readings."""
    with closing(prep.readonly(directory / "review.sqlite")) as db:
        cohort, extra, frozen = check_selection(fresh, db, directory, manifest, parent)
        combined = prep.combined_sources(sources, extra)
        answers = {}
        for pid, raw, bound, result in db.execute("SELECT id,context_json,context_hash,result_json FROM products"):
            value = prep.reviewed_context(fresh, pid, cohort[pid][1], combined)
            if value != json.loads(raw) or policy.digest(value) != bound or not result:
                raise ValueError(f"Stale or incomplete new evidence: {pid}")
            answers[pid] = value, bound, json.loads(result), combined[pid], set(extra[pid])
    return answers, policy.digest(frozen)


def update_digest(hasher, pid, final, evidence):
    hasher.update(policy.encoded([pid, final, evidence]).encode() + b"\n")


def validate_activation(conn):
    """Exporter gate for the standalone candidate, distinct from the historical baseline."""
    manifest = prep.staged_manifest(conn)
    raw = conn.execute("SELECT activation_json FROM refresh_manifest").fetchone()[0]
    if not raw:
        raise ValueError("Candidate review has not been applied")
    receipt = json.loads(raw)
    if receipt["stage_hash"] != policy.digest(manifest):
        raise ValueError("Stale stage receipt")
    check_scope(conn, manifest, applied=True)
    run = receipt["run"]
    if (
        conn.execute(
            """SELECT status,classifier_version,total_products,llm_classified
                       FROM vegan_classification_runs WHERE id=?""",
            (run,),
        ).fetchone()
        != ("completed", VERSION, manifest["reviewed"], manifest["reviewed"])
    ):
        raise ValueError("Incomplete review audit")
    h = hashlib.sha256()
    linked = 0
    for row in conn.execute(
        """SELECT p.id,p.vegan_status,p.vegan_reason,p.vegan_positive_block,
            p.vegan_evidence_hash,a.product_id,a.vegan_status,a.vegan_reason,a.context_hash,a.summary,a.evidence_json
            FROM products p JOIN product_vegan_classification_audit a ON a.id=p.vegan_audit_id
            JOIN refresh_scope q ON q.id=p.id
            WHERE q.action IN ('new','unknown','changed') AND a.run_id=? AND a.source='codex'
            AND a.classifier_version=? AND p.vegan_classifier_version=? ORDER BY p.id""",
        (run, VERSION, VERSION),
    ):
        pid, status, reason, block, binding, aid, astatus, areason, abinding, rationale, raw = row
        evidence = json.loads(raw)
        if (pid, status, reason, binding) != (aid, astatus, areason, abinding) or binding != evidence[
            "context_hash"
        ]:
            raise ValueError(f"Broken review audit: {pid}")
        final = dict(status=status, reason=reason, block=block, rationale=rationale)
        update_digest(h, pid, final, evidence)
        linked += 1
    if linked != manifest["reviewed"] or h.hexdigest() != receipt["decisions_hash"]:
        raise ValueError("Missing, changed or unlinked decisions")


def write_candidates(root, output, fresh, review, manifest, apply, completed):
    cohort, sources, frozen = check_selection(fresh, review, root, manifest)
    additions, supplement = {}, {}
    for directory in prep.supplement_directories(root.parent):
        results, stamp = additional_readings(fresh, directory, manifest, sources, frozen)
        if results.keys() & additions.keys():
            raise ValueError("Overlapping manufacturer reviews")
        additions.update(results)
        supplement[directory.name] = stamp
    holds = json.loads((root / "holds.json").read_text()) if (root / "holds.json").exists() else {}
    if set(holds) - cohort.keys():
        raise ValueError("Hold outside cohort")
    path = root / "confirmations.json"
    confirmations = json.loads(path.read_text()) if path.exists() else {}
    if set(confirmations) - cohort.keys():
        raise ValueError("Confirmation outside cohort")
    h = hashlib.sha256()
    counts, changes, reasons = Counter(), Counter(), Counter()
    run = policy.new_run(fresh, "catalogue-review", len(cohort), classifier_version=VERSION) if apply else None
    with (
        (output / "decisions.csv").open("w", newline="") as stream,
        gzip.GzipFile(filename=str(output / "readings.jsonl.gz"), mode="wb", mtime=0) as archive,
    ):
        w = csv.writer(stream, lineterminator="\n")
        w.writerow(
            "id name scope changed_fields public_group previous_status previous_reason status reason block arbitrated supplement rationale source_sha256 url".split()
        )
        for pid, raw, bound, result_raw in review.execute(
            "SELECT id,context_json,context_hash,result_json FROM products ORDER BY id"
        ):
            action, fresh_hash, before, diff, group = cohort[pid]
            previous = json.loads(before)
            value = prep.reviewed_context(fresh, pid, fresh_hash, sources)
            if value != json.loads(raw) or policy.digest(value) != bound or result_raw is None:
                raise ValueError(f"Stale or unfinished outcome: {pid}")
            result = json.loads(result_raw)
            initial = None
            manufacturer = sources.get(pid, {})
            if pid in additions:
                validate_result(value, result)
                initial = dict(context_hash=bound, readings=result, manufacturer_sources=manufacturer)
                value, bound, result, manufacturer, new_fields = additions[pid]
            final = proposed(value, result, previous, holds.get(pid), confirmations.get(pid))
            if initial and final["status"] == "vegan":
                original = initial["readings"]["decision"]
                if (final["status"], final["reason"]) != (original["status"], original["reason"]) and (
                    final["reason"] != "manufacturer"
                    or not all(
                        any(q["field"] in new_fields for q in r["support"])
                        for r in result["arbitration"] or result["primary"]
                    )
                ):
                    raise ValueError(f"New positive lacks fresh manufacturer support: {pid}")
            evidence = {
                "context_hash": bound,
                "fresh_hash": fresh_hash,
                "previous": previous,
                "readings": result,
                "override": holds.get(pid),
                "confirmation": confirmations.get(pid),
                "scope": action,
                "manufacturer_sources": manufacturer,
                "initial": initial,
                "safety": safety_finding(fresh, pid, final, result, holds.get(pid), completed),
            }
            update_digest(h, pid, final, evidence)
            # Retain the complete input for approvals and conservatively withheld
            # cases. Safety records already include the underlying Ocado fields.
            retained = {"id": pid, "final": final, **evidence}
            if final["status"] == "vegan" or pid in holds or initial:
                retained["source"] = value
            archive.write(policy.encoded(retained).encode() + b"\n")
            status, reason, block = final["status"], final["reason"], final["block"]
            prior = previous[:2] if previous else ["new", None]
            counts[status] += 1
            changes[prior[0] + " to " + status] += 1
            if reason:
                reasons[reason] += 1
            if block:
                counts["blocks"] += 1
            w.writerow(
                [
                    pid,
                    value["product"]["name"],
                    action,
                    ",".join(json.loads(diff)),
                    group,
                    *prior,
                    status,
                    reason,
                    block,
                    int(bool(result["arbitration"])),
                    int(initial is not None),
                    final["rationale"],
                    bound,
                    "https://www.ocado.com/products/" + pid,
                ]
            )
            if apply:
                policy.write_decision(
                    fresh,
                    run,
                    pid,
                    status,
                    reason,
                    evidence,
                    final["rationale"],
                    source="codex",
                    classifier_version=VERSION,
                )
                if block:
                    fresh.execute("UPDATE products SET vegan_positive_block=1 WHERE id=?", (pid,))
    receipt = dict(
        stage_hash=policy.digest(manifest),
        cohort_hash=frozen["cohort_hash"],
        decisions_hash=h.hexdigest(),
        holds=policy.digest(holds),
        confirmations=policy.digest(confirmations),
        supplement=supplement,
        decisions=dict(counts),
        reasons=dict(reasons),
        transitions=dict(changes),
    )
    if apply:
        if json.loads((output / "preview.json").read_text()) != receipt:
            raise ValueError("Outcome differs from preview")
        policy.finish_run(fresh, run, len(cohort), source="codex")
        receipt["run"] = run
        fresh.execute("UPDATE refresh_manifest SET activation_json=?", (policy.encoded(receipt),))
        validate_activation(fresh)
    return receipt


def review_directories(root, output):
    yield root / "review", output
    for directory in prep.supplement_directories(root):
        yield directory, output / directory.name


def portable_records(root, output, fresh):
    """Retain the selection and public evidence without local capture databases or provider logs."""
    with gzip.GzipFile(filename=str(output / "scope.jsonl.gz"), mode="wb", mtime=0) as stream:
        for row in fresh.execute("SELECT * FROM refresh_scope ORDER BY id"):
            stream.write(policy.encoded(row).encode() + b"\n")
    for name in ("stage.json", "sitemap-captures.json"):
        if (root / name).exists():
            shutil.copyfile(root / name, output / name)
    for path, dest in review_directories(root, output):
        for name in ("manifest.json", "sources.json"):
            shutil.copyfile(path / name, dest / name)
    for name in ("holds.json", "confirmations.json"):
        path = root / "review" / name
        reviewer.write_json(output / name, json.loads(path.read_text()) if path.exists() else {})


def activate(db, root, output, apply=False):
    directory = root / "review"
    output.mkdir(parents=True, exist_ok=True)
    if apply and not (output / "preview.json").is_file():
        raise ValueError("Preview required before activation")
    with ExitStack() as stack:
        completed, threads = {}, set()
        for work, report in review_directories(root, output):
            lock = stack.enter_context((work / "coordinator.lock").open("a"))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if (work / "STOP").exists():
                raise ValueError("Review is stopped")
            calls = check_attempts(work, threads)
            if not calls or completed.keys() & calls.keys():
                raise ValueError("Missing or duplicate attempt journals")
            completed.update(calls)
            if not reporting.report(work, report)["complete"]:
                raise ValueError("Unfinished or unaccounted readings")
        stage = root / "fresh.sqlite"
        with closing(prep.readonly(db)) as source, closing(prep.readonly(directory / "review.sqlite")) as review:
            prep.validate_source(source, prep.released_labels())
            before = prep.source_binding(source)
            if apply:
                backup = root / "before-activation.sqlite"
                backup.touch(exist_ok=False)
                with closing(prep.readonly(stage)) as src, closing(sqlite3.connect(backup)) as dst:
                    src.backup(dst)
                    if dst.execute("PRAGMA quick_check").fetchall() != [("ok",)] or prep.staged_manifest(
                        dst
                    ) != prep.staged_manifest(src):
                        raise ValueError("Backup verification failed")
            mode = "rw" if apply else "ro"
            with closing(sqlite3.connect(stage.resolve().as_uri() + "?mode=" + mode, uri=True)) as fresh, fresh:
                fresh.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
                manifest = prep.staged_manifest(fresh)
                if (
                    manifest != json.loads((root / "stage.json").read_text())
                    or manifest["before_hash"] != before
                    or fresh.execute("SELECT 1 FROM refresh_manifest WHERE activation_json IS NOT NULL").fetchone()
                ):
                    raise ValueError("Already activated or catalogue changed")
                check_scope(fresh, manifest, applied=False)
                receipt = write_candidates(directory, output, fresh, review, manifest, apply, completed)
                portable_records(root, output, fresh)
        reviewer.write_json(output / ("application.json" if apply else "preview.json"), receipt)
        print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, default=prep.ROOT / "ocado_products.sqlite")
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--apply", action="store_true")
    args = p.parse_args()
    activate(args.db, args.root, args.output, args.apply)
