# Ocado Vegan Filter 1.9.0 browser review

On 12 December 2026 we compared the [local script](../../ocado-vegan-filter.user.js) at `a323304` with the [catalogue update](../catalogue-1.9.0/README.md) at `fcf801c`. Both identify themselves as 1.9.0. The metadata, licence and five ID declarations are byte-for-byte identical. This work shortened the script by 129 lines and reduced the time spent filtering product grids.

## What changed

- Ocado creates empty placeholders as the customer scrolls. The filter now waits for product content before classifying them. A single queue deduplicates cards discovered through both wrappers and their children.
- The filter reads Ocado’s full product records from `__INITIAL_STATE__.data.products.productEntities` when available. It treats that table as authoritative within the catalogue, avoiding unrelated categories and campaign entries that repeat product IDs without their attributes. It still searches the other page state and falls back to a cycle-safe traversal for older layouts.
- A batch of changes builds an index only if an unrecognised card needs page data. When Ocado replaces or deletes a product record, the next edit to that card triggers a fresh lookup. As before, page changes need a DOM mutation to wake the observer.
- Buttons and images share one lookup per card. A shared handler manages hover and keyboard focus. Native click handlers, names, quantity controls and responsive image sources remain under Ocado’s control. The filter saves only conflicting inline `!important` values.
- Initial card discovery now counts towards the 8 ms frame budget. The budget is checked between cards, so a busy frame can still exceed it.

Temporary Firefox fixtures reproduced three problems before the change. A wrapper could keep fading a newly inserted vegan card, the filter could overwrite a recycled quantity control’s `+` when its accessible name still started with “Add”, and replaced product records could keep a stale label. The [browser tests](../../tests/test_ocado_vegan_filter.py) also cover late state replacement, campaigns, SVG links and changes to vegan badges.

## Timings

Values are medians in milliseconds of the time spent in the script’s scheduled filtering calls, summed per trial. The [trial data](timings.csv) records setup and observer callback time separately. Product indexing is included in filtering time. These measurements describe JavaScript work on this machine. Network, painting, userscript manager overhead and total page-load time are outside the measurement.

### Identical local grids

The [saved Ocado pages and images](../../benchmarks/firefox-2026-09-04.zip) were loaded into a clean browser with external requests blocked. The builds alternated order for each repetition. Container counts include empty placeholders. Each stress grid repeats the original eight times.

| Grid | Containers | Rendered | Runs per build | Firefox 162 | Chromium 156 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Offers | 74 | 37 | 8 | 8 → 4.5 | 3.85 → 2.2 |
| Milk | 75 | 24 | 8 | 6 → 3 | 2.95 → 1.45 |
| Offers, stress | 592 | 296 | 6 | 36 → 21 | 24.3 → 14.05 |
| Milk, stress | 600 | 192 | 6 | 29.5 → 15 | 19.6 → 8.3 |

Median initial filtering time fell by 42–58% across the eight comparisons. Every rendered card matched the starting build’s muted state, button text and disabled state on every repetition.

Twenty unrelated header mutations caused zero filtering calls. Twenty edits to one rendered card processed exactly twenty cards. The cost of those individual edits varied. For example, on the large offers grid the median total for all twenty rose from 4 to 6 ms in Firefox and from 3.65 to 4 ms in Chromium. The main gains came from grid updates and scrolling.

### Live Ocado

Each build loaded each page three times in a fresh browser session per benchmark invocation. We measured the initial grid and then eight scrolls of 650 CSS pixels with 400 ms between movements. Firefox measured the earlier build first in a separate invocation. Chromium alternated build order in one session. The site controls the number of products and when they appear.

| Page | Firefox initial | Firefox scrolling | Chromium initial | Chromium scrolling |
| --- | ---: | ---: | ---: | ---: |
| [Offers](https://www.ocado.com/promotions) | 7 → 3 | 32 → 10 | 5.3 → 1.3 | 19.7 → 6.1 |
| [Milk](https://www.ocado.com/search?q=milk) | 5 → 3 | 12 → 11 | 2 → 1.2 | 6.8 → 3.7 |
| [Toiletries](https://www.ocado.com/search?q=toiletries) | 10 → 3 | 59 → 14 | 4.5 → 1.3 | 18.2 → 7.2 |

The Firefox toiletries search spent a median 40 ms indexing page data during scrolling before the change and 2 ms afterwards. Milk rarely needed this lookup. Setup time varied between runs and did not consistently fall.

The first Chromium offers run of the new build had one rendered card at the initial reading. The other five runs had ten. The table includes all trials. Restricting that comparison to the two pairs with matching card counts gives 6.1 → 1.25 ms initially. All six runs had 21 rendered cards after scrolling. Use the identical local grids for a controlled comparison.

## Browser checks

We injected the local script in disposable headless Firefox 162.0 and Chromium 156.0.8078.149 profiles. All 206 tests passed in each browser with live checks enabled and no skips. The test logs also contained pre-existing Python warnings about unclosed SQLite connections. No shopping controls were clicked on live pages. The installed browser profiles and userscript managers were left untouched.

- [Layout checks](layouts.csv) covered milk, vegan cheese and offers at 390, 768 and 1,440 CSS pixels, before and after scrolling. All 36 checks passed. We verified button labels, text fit, enabled state, image appearance and whether a pointer at the centre reaches the expected product link or native button.
- [Automatic startup](startup.csv) used WebDriver BiDi to run the exact source once per page at either `DOMContentLoaded` or `load`. All 36 checks passed across initial rendering, scrolling down and returning to the top. On the milk page both browsers had 50 linked cards at `DOMContentLoaded`. Ocado kept just 11 in Firefox and 9 in Chromium after rendering. The script followed the changes with a single stylesheet.
- [Ten product searches](products.csv) in each browser agreed with the earlier catalogue review. For example, Canderel retained “Not vegan” and Skittles retained “Unknown vegan” despite visible vegan icons. Hover, pointer exit, native control identity, accessible name, original link and responsive image attributes were checked.
- A floating Ocado promotion intercepted button and image checks. Pointer traces in both browsers identified the banner image where a target should have been. The checks ran again after closing the banner, including five consecutive successful hovers in Chromium. Only the test profiles dismissed offers. The userscript leaves these overlays alone.
- [Additional checks](checks.json) followed four searches, a product link and Back in each browser with a single injection. A local fixture cycled all 41,072 embedded IDs through 115 batches of reused cards, including conflicting positive signals for every known non-vegan and blocked ID. The expected 25,239 normal, 15,823 “Not vegan” and 10 blocked “Unknown vegan” labels matched in both browsers.
- [Catalogue verification](verification.json) reproduced the tested build using the published 1.8.0 metadata and ID sets, the portable review records and the exact runtime identified by SHA-256. The exporter dry run reported zero additions and removals across all five groups.

## Reproduction

From the repository root with the development environment active, select either `firefox` or `chromium` for `browser`. The local replays and the live layouts use the same source file. The live comparison below alternates the builds. To repeat the original Firefox timing order, run `--live` separately with `--userscript "$results/before.user.js"` and then the default userscript, with different output paths.

```sh
browser=firefox
results=$(mktemp -d)
git show fcf801c:ocado-vegan-filter.user.js > "$results/before.user.js"
node --check ocado-vegan-filter.user.js
OCADO_TEST_BROWSER="$browser" OCADO_LIVE_TESTS=1 python -m unittest discover -s tests
python tools/check_ocado_userscript_scenarios.py --browser "$browser" --output "$results/layouts.json"
python tools/benchmark_ocado_userscript.py --browser "$browser" --baseline "$results/before.user.js" --repeats 8 --output "$results/replay.json"
python tools/benchmark_ocado_userscript.py --browser "$browser" --baseline "$results/before.user.js" --repeats 6 --stress --output "$results/stress.json"
python tools/benchmark_ocado_userscript.py --browser "$browser" --baseline "$results/before.user.js" --repeats 3 --live --output "$results/live.json"
python tools/verify_catalogue_candidate.py
python tools/update_userscript_allowlists.py --dry-run
```

The exporter needs the local reviewed database. The portable verification uses the repository and the 1.8.0 tag. Neither command writes catalogue data.
