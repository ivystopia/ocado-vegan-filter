# Working in this repository

Read [AGENTS.md](../AGENTS.md) first. The [1.9.0 testing candidate](../audit/catalogue-1.9.0/README.md) starts from public 1.8.0. It uses a separate refreshed database for the new, unknown and changed products. The original database still contains the previous snapshot. The [earlier additive review](../audit/current-unknown-review/README.md) and its [classifier design](vegan-classifier-design.md) document the foundation of 1.8.0.

## Code map

- `ocado-vegan-filter.user.js` is the self-contained local 1.9.0 candidate. The [runtime review](../audit/runtime-1.9.0/README.md) covers card updates, shopping controls and before-and-after measurements in Firefox and Chromium.
- `tools/capture_ocado_catalogue.py` and `tools/prepare_catalogue_review.py` collect full details in temporary Chromium, compare the SQLite snapshots and freeze the review inputs.
- `tools/apply_catalogue_review.py` checks the independent readings, exact evidence and preview before writing to the isolated database. `tools/verify_catalogue_candidate.py` reconstructs the five groups from the 1.8.0 Git tag and portable records. It accepts the original catalogue update and the exact browser-tested runtime candidate. Further runtime edits need fresh verification before updating the tested script hash.
- `tools/review_current_unknowns.py`: frozen complete current-Unknown queue, fresh independent readings, per-product outcomes and guarded additive activation.
- `tools/report_unknown_review.py`: read-only reconciliation of complete cohort coverage, independent reading provenance, attempts, token usage and tag/animal contradictions.
- `tools/codex_evidence.py`: isolated included-plan model calls, admission guards and retained token usage.
- `tools/published_baseline.py`: protected restoration, source-bound reviews and audit writes; previews by default.
- `tools/reviewed_safety.py`: source-reviewed safety findings for unblocked Unknown products, with previous-decision preservation and strict export linkage. See `audit/tag-safety-1.8.0/` for the two reviewed tag cases.
- `tools/update_userscript_allowlists.py`: validates canonical decisions and regenerates sets while preserving retained ID placement.
- `tools/refresh_catalogue_membership.py`: isolated complete discovery and new-product detail capture, followed by guarded membership import; existing classifications and detailed evidence remain intact.
- `audit/published-baseline-restart/`: verified release manifest, reviewed source snapshots and completion report.
- `audit/current-unknown-review/`: complete fresh-review accounting, applied additions, every product outcome, protected-label verification and separately assessed tag conflicts.
- `tools/sync_ocado_database.py`: release-era scraper; use only an isolated database for future refresh work.
- `tools/classify_ocado_vegan.py`, `tools/research_ocado_manufacturers.py`: release-era bulk tools; not the active canonical writers. The classifier CLI rejects the protected database. Do not use the restored historical model default.
- `tools/build_ocado_database.py`: historical importer, destructive to its target. Never use against the source-of-truth database for setup or inspection.
- `tests/` includes temporary browser fixtures. Set `OCADO_TEST_BROWSER=chromium` for Chromium. The optional live test is separately gated.

## Inspect without changing data

Use `ocado_products.sqlite` read-only, not the historical JSONL files or the legacy classifier status command:

```sh
sqlite3 -readonly ocado_products.sqlite "SELECT vegan_status, vegan_reason, COUNT(*) AS all_known, SUM(current_on_ocado = 1) AS current FROM products GROUP BY 1,2;"
git status --short --branch
git log -5 --oneline
```

Keep all-known/current counts separate. Existing detailed records and raw SQLite evidence are retained. Current decisions live in products; previous audit rows are history. A restored decision does not mean that its modern source fields were freshly reclassified. A membership refresh discovers new and removed products while retaining existing detailed records; it does not claim to detect recipe changes on every existing product.

## Earlier additive reviews

The following workflow applies to the previous database. The 1.9.0 candidate uses the [full refresh workflow](../audit/catalogue-1.9.0/README.md). The exporter selects the local candidate by its application receipt when the repository script is at 1.9.0.

1. Select unknown candidates and inspect full relevant SQLite fields, flags and categories. Select by name/category only to find candidates, never as automatic proof. Retain exact source snapshots, quotations, scope and rationale in a JSON review file using the existing produce review as its schema example.
2. Confirm that each accepted item is outside every published set, has unambiguous product identity/composition and no evidenced material concern. Do not confuse a selected batch with completion of the full current-Unknown queue. Record manufacturer precedence if applicable.
3. Preview and apply the review, then export:

```sh
.venv/bin/python tools/published_baseline.py --reviews audit/published-baseline-restart/produce-reviews.json
.venv/bin/python tools/published_baseline.py --reviews audit/published-baseline-restart/produce-reviews.json --apply
.venv/bin/python tools/update_userscript_allowlists.py --dry-run
.venv/bin/python tools/update_userscript_allowlists.py
```

An already applied review is not a reusable queue: application refuses it. Create a new review file for each subsequent batch. Existing reviews are validated during every export. A changed source requires an attributed review, not editing its stored hash to bypass the check. Baseline removals/demotions are outside this additive command.

The initial restoration is one-time and refuses to overwrite subsequent reviews. Its verified pre-change classification snapshot and existing complete recovery archives remain on local NVMe. `.whole-product-work/` and `.rollback-work/` are ignored recovery data, not instructions to resume the cancelled migration. Never use mounted drives.

## Verification

```sh
.venv/bin/python -m unittest discover -s tests
OCADO_TEST_BROWSER=chromium .venv/bin/python -m unittest discover -s tests
node --check ocado-vegan-filter.user.js
.venv/bin/python tools/verify_catalogue_candidate.py
.venv/bin/python tools/update_userscript_allowlists.py --dry-run
```

The suite defaults to temporary headless Firefox if the browser variable is omitted. `OCADO_LIVE_TESTS=1` enables live Ocado checks. Report skipped live checks. Script injection in a temporary profile leaves the installed userscript manager untested. The layout and performance tools take `--browser firefox` or `--browser chromium`. Pass an earlier script to the benchmark with `--baseline` for alternating comparisons. The export dry run needs the local reviewed database. The portable verifier runs without any local databases.

Browser behaviour tests must preserve clickable native Add buttons and links, responsive images and host DOM changes. Reproduce a runtime bug before editing; measure performance changes with `tools/benchmark_ocado_userscript.py`. The 1.8.0 safety precedence change is deliberately narrow; no catalogue review or model benchmark is repeated for it.

## Recovery

- Preserve audit history and compressed decision backups. Apply repairs transactionally; do not regenerate the database with the historical importer.
- An unfinished latest sync or retained `sync_context_baseline` blocks export. Investigate and complete the interrupted sync in its isolated work area; never delete the baseline or select an older successful run to evade the check.
- Inspect actual processes before assuming a job survived a restart. No previous whole-product coordinator should be resumed after this user-requested rollback.
- Preserve Git history with rollback commits. Do not reset shared branches or force push. Use unsigned local dev commits if GPG is unavailable; release tags still require signatures.
- Keep this development work local. No release tag, main advancement, push, publication or installed FireMonkey update until requested.

## Complete current-Unknown review

Run `tools/review_current_unknowns.py freeze --root .rollback-work/current-unknown-review-YYYY-MM-DD`, then `run` with the same root. Use `status` to inspect exact reviewed/remaining counts. The coordinator holds a lock; each complete pass is retained independently. A STOP file means admissions halted: inspect its error and attempt journals, resolve the actual cause, then resume without discarding completed work. Do not change prompt/schema/model/source bindings mid-run.

After every frozen product has a valid final review, use `finalize` without `--apply` to write the complete outcomes and proposed additions under `audit/current-unknown-review/`. Inspect the report and additions, then use `finalize --apply` to record the outcomes and add supported positives transactionally. It rejects concurrent changes to the cohort, its source evidence or protected decisions. A completed activation is not rerunnable as a new queue.
