"""Recover exhausted quotation failures without repeating an accepted assessment.

A failed pass is still unfinished. The extra request uses the original prompt,
evidence, model, response fields and validator. A description on the quote field
reminds the model how to copy an exact substring. No earlier answer is supplied.
For persistent transcription failures, --literal-quotes presents every field
and its sentences as exact choices. The normal coordinator then reads the
original and additional attempts together.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from pathlib import Path

import apply_catalogue_review as app
import codex_evidence
import prepare_catalogue_review as prep
import published_baseline as policy
import review_current_unknowns as runner

ERROR = re.compile(
    r"Exhausted isolated failed attempts for batch (\d+) (primary-[12]|arbitration-[12]); repair required"
)
HELP = (
    "Use a short verbatim substring copied from the named field. Preserve the source's exact "
    "capitalisation, spelling and punctuation. Keep material qualifications and negations. "
    "Avoid retyping whole paragraphs. Omit unnecessary duplicate quotations."
)


def source_literals(value):
    """Offer the original text without filtering for any outcome or topic."""
    product = value["product"]
    literals = [str(product["official_vegan"]), *value["flags"]]
    for field in product.values():
        if isinstance(field, str) and field.strip():
            literals.append(field)
            literals.extend(part for part in re.split(r"(?<=[.!?])\s+|\n+", field) if part.strip())
    return sorted(set(literals))


def quote_schema(value=None):
    schema = deepcopy(runner.SCHEMA)
    props = schema["properties"]["decisions"]["items"]["properties"]["support"]["items"]["properties"]
    # The original schema shares STRING across fields. Replace just this one.
    props["quote"] = dict(props["quote"], description=HELP)
    if value is not None:
        props["quote"]["enum"] = source_literals(value)
    return schema


def eligible(records, value, role):
    """Require three failed singleton attempts and no usable answer in this pass."""
    pid = value["product"]["id"]
    attempts = []
    for record in records:
        if record["stage"] != role or (record["model"], record["reasoning_effort"]) != app.ROLES[role]:
            raise ValueError("Mismatched model or pass")
        if pid not in record["product_ids"] or not record["invocation_started"]:
            continue
        if not record.get("usage") or record["exit_status"] != 0:
            raise ValueError("Investigate the transport failure separately")
        payload = record.get("parsed_response") or {}
        for reading in payload.get("decisions", []):
            if reading.get("product_id") == pid:
                try:
                    runner.validate_payload({"decisions": [reading]}, [value])
                except (ValueError, TypeError):
                    continue
                return False
        if record["product_ids"] == [pid]:
            attempts.append(record)
    return len(attempts) >= 3 and all(
        r.get("error") == f"Quotation not found in supplied source for {pid}" for r in attempts[-3:]
    )


def pending(root):
    errors = json.loads((root / "batch-errors.json").read_text())
    with closing(prep.readonly(root / "review.sqlite")) as db:
        manifest = json.loads((root / "manifest.json").read_text())
        metadata = {k: json.loads(v) for k, v in db.execute("SELECT key,value FROM metadata")}
        bindings = [list(row) for row in db.execute("SELECT id,context_hash FROM products ORDER BY id")]
        if (
            metadata != manifest
            or manifest["code_hash"] != runner.code_hash()
            or manifest["prompt_hash"] != policy.digest(runner.PROMPT)
            or manifest["cohort_hash"] != policy.digest(bindings)
        ):
            raise ValueError("Changed frozen review")
        seen = set()
        for item in errors:
            match = ERROR.fullmatch(item["error"])
            if not match:
                continue
            batch, role = int(match[1]), match[2]
            if batch != item["batch"] or batch in seen:
                raise ValueError("Misattributed or duplicate failed batch")
            seen.add(batch)
            folder = root / "passes" / f"{batch:05d}"
            if (folder / f"{role}.json").exists():
                continue
            journal = folder / f"{role}.attempts.jsonl"
            records = [json.loads(line) for line in journal.read_text().splitlines()]
            rows = db.execute(
                "SELECT id,context_json,context_hash,result_json FROM products WHERE batch=? ORDER BY id", (batch,)
            ).fetchall()
            contexts = {pid: json.loads(raw) for pid, raw, _, _ in rows}
            if any(policy.digest(contexts[pid]) != bound for pid, _, bound, _ in rows):
                raise ValueError("Stale product context")
            model, effort = app.ROLES[role]
            for record in records:
                subset = [contexts[pid] for pid in record["product_ids"]]
                expected = policy.digest(
                    dict(
                        version=runner.VERSION,
                        prompt=runner.PROMPT + policy.encoded(subset),
                        model=model,
                        effort=effort,
                    )
                )
                if record["context_hash"] != expected:
                    raise ValueError("Stale attempt binding")
            for pid, _, _, done in rows:
                value = contexts[pid]
                if done is not None or not eligible(records, value, role):
                    continue
                if role.startswith("arbitration"):
                    primary = []
                    for stage in ("primary-1", "primary-2"):
                        saved = json.loads((folder / f"{stage}.json").read_text())
                        d = runner.validate_payload(saved["payload"], list(contexts.values()))[pid]
                        primary.append((d["status"], d["reason"]))
                    if primary[0] == primary[1]:
                        raise ValueError("No reason or status disagreement")
                yield journal, role, value


def repair(task, *, literal_quotes=False):
    journal, role, value = task
    pid = value["product"]["id"]
    prompt = runner.PROMPT + policy.encoded([value])
    model, effort = app.ROLES[role]
    binding = policy.digest(dict(version=runner.VERSION, prompt=prompt, model=model, effort=effort))
    schema = quote_schema(value if literal_quotes else None)
    calls = []
    usage = codex_evidence.USAGE_JOURNAL.set(journal)
    logged = codex_evidence.CALL_RECORDS.set(calls)
    try:
        codex_evidence.run(
            prompt,
            schema,
            model=model,
            effort=effort,
            codex_bin=shutil.which("codex"),
            stage=role,
            product_ids=[pid],
            prompt_version=runner.VERSION,
            context_hash=binding,
            validator=lambda data: runner.validate_payload(data, [value]),
        )
        return True
    except (codex_evidence.UsageLimitError, codex_evidence.IsolationViolationError) as exc:
        if codex_evidence.STOP_FILE:
            runner.write_json(
                codex_evidence.STOP_FILE, {"product_id": pid, "type": type(exc).__name__, "error": str(exc)}
            )
        raise
    except ValueError:
        # Remains pending. Never convert a bad quotation into an Unknown decision.
        return False
    finally:
        codex_evidence.CALL_RECORDS.reset(logged)
        codex_evidence.USAGE_JOURNAL.reset(usage)
        for record in calls:
            runner.write_json(
                journal.parent / f"{record['call_id']}.quote-repair.json",
                dict(
                    call_id=record["call_id"],
                    product_id=pid,
                    stage=role,
                    context_hash=binding,
                    schema_hash=policy.digest(schema),
                    description=HELP,
                    literal_quotes=literal_quotes,
                    accepted=record.get("error") is None,
                ),
            )


def recover(root, apply, workers, limit, literal_quotes=False):
    if not apply:
        tasks = list(pending(root))
        print("Exhausted quotations:", len(tasks))
        for _, role, value in tasks[:20]:
            print(role, value["product"]["id"])
        return
    with (root / "coordinator.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        codex_evidence.STOP_FILE = root / "STOP"
        if codex_evidence.STOP_FILE.exists():
            raise ValueError("Stopped review")
        app.check_attempts(root)
        tasks = list(pending(root))
        if limit:
            tasks = tasks[:limit]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for n, success in enumerate(
                pool.map(lambda task: repair(task, literal_quotes=literal_quotes), tasks), 1
            ):
                print(n, len(tasks), "accepted" if success else "still invalid", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=1, choices=range(1, 9))
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--literal-quotes", action="store_true")
    args = parser.parse_args()
    recover(args.root, args.apply, args.workers, args.limit, args.literal_quotes)
