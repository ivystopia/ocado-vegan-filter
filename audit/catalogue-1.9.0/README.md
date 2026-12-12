# Ocado Vegan Filter 1.9.0 testing candidate

The [userscript](../../ocado-vegan-filter.user.js) contains **25,239 vegan IDs**, up 1,095 from public 1.8.0. Of these, 22,075 appeared in the fresh catalogue. The catalogue update at `fcf801c` changed the version, description, counts and five ID sets. The [subsequent runtime review](../runtime-1.9.0/README.md) kept those five sets byte-for-byte intact.

Use [script-delta.csv](script-delta.csv) to see the 4,015 IDs whose embedded group changed, including changes between vegan evidence groups. [decisions.csv](decisions.csv) gives the final result, rationale, source hash and Ocado link for every reviewed product. `public_group` describes 1.8.0 and `previous_status` describes the prior SQLite snapshot. An empty public group means the ID had no embedded classification. A blocked Unknown stays muted even if Ocado displays a vegan claim.

## Coverage

On 11 December 2026 between 20:25 and 20:55 UTC, the capture used Ocado’s [public sitemap index](https://www.ocado.com/sitemaps/sitemap_index.xml), both product parts, the category part and a temporary Chromium profile. The 5,123 leaf categories yielded 6,719 pages and 51,111 distinct products. All were present in the product sitemaps. A further 655 came from the sitemaps alone. The capture retrieved and validated the details for all **51,766** IDs with no missing or failed products. This is a public catalogue snapshot. Availability can vary by time and delivery area.

There were 1,857 new IDs, 197 returning IDs and 2,283 departures from the previous current selection of 51,995. Departures remain in the history. Of the previously known current products, 7,498 had changed information, including 1,340 changed ingredient fields. The comparison covers product text, nutrition, allergens, ingredients, packaging and dietary flags. It excludes price, offers, ratings, navigation and URL-only changes.

| Review group | Vegan | Nonvegan | Unknown | Total |
| --- | ---: | ---: | ---: | ---: |
| New IDs | 663 | 337 | 857 | 1,857 |
| Previously unknown | 621 | 1,576 | 14,556 | 16,753 |
| Previously classified with changed information | 2,891 | 2,431 | 230 | 5,552 |
| **Reviewed** | **4,175** | **4,344** | **15,643** | **24,162** |
| Unchanged classifications carried forward | 17,900 | 9,704 | 0 | 27,604 |
| **Current catalogue** | **22,075** | **14,048** | **15,643** | **51,766** |
| Historical | 3,164 | 1,775 | 5,074 | 10,013 |
| **All known IDs** | **25,239** | **15,823** | **20,717** | **61,779** |

The unknown group includes 1,946 products with changed information, counted once. It covers all 16,284 current IDs previously unknown in SQLite plus 469 with local seasonal decisions absent from public 1.8.0. All 1,044 current products in the earlier seasonal capture received fresh readings. The remaining 52 are historical. Of these, [17 earlier nonvegan findings](historical-safety.json) were absent from 1.8.0. Their original evidence and audit links were checked and carried forward. They are the only changes outside the current selection relative to 1.8.0.

## Review and evidence

Each product received two fresh independent GPT-6-Luna/high readings. A status or reason disagreement triggered two blind GPT-6.1-Sol/medium readings. The initial round had 1,056 disagreements. Two disjoint groups of 98 and 78 products then received fresh readings with newly located manufacturer evidence, with 11 and one disagreements respectively. All 50,812 accepted readings were checked against their source fields and distinct sessions. Rejected attempts are counted separately. Quotation repairs were limited to invalid responses and retained accepted readings. The work used the included ChatGPT plan.

Manufacturer research was targeted. The review inputs include 212 distinct source URLs for 583 IDs. [Additional checks](additional-checks.json) preserve corroborating and conflicting findings. Across both kinds of evidence, 727 IDs have documented external checks. Unverified products remain Unknown. The judgements are evidence-based assessments and do not guarantee a manufacturer’s current formulation.

Relative to 1.8.0, 1,302 IDs gained a vegan label, supported by composition for 669, manufacturer information for 593 and Ocado tags for 40. This includes 18 previously marked nonvegan. Of the prior vegan IDs, 200 became Unknown and seven became nonvegan. A further 543 changed vegan evidence group. Ten unresolved conflicts are blocked, including one carried forward from 1.8.0.

- [Kleenex Ultra Soft Cube, 313619011](https://www.ocado.com/products/313619011) remains **Unknown vegan**. The [UK product page](https://www.kleenex.co.uk/products/nose/ultra-soft-tissues) describes softness and [Kleenex’s sourcing statement](https://www.kleenex.co.uk/sustainability) addresses fibres. Neither establishes the full materials and processing for this 48-tissue box. There was also no affirmative evidence of animal content.
- [Who Gives A Crap bamboo tissues, 709615011](https://www.ocado.com/products/709615011) gained a vegan label. The [UK manufacturer](https://support.whogivesacrap.org/hc/en-gb/articles/11902182808217-Are-your-products-vegan) addresses animal-derived ingredients and the glue.
- [Nairn’s chocolate biscuit breaks, 247519011](https://www.ocado.com/products/247519011) now have a vegan declaration and a changed recipe. The [manufacturer’s shop](https://shop.nairns-oatcakes.com/products/nairns-gluten-free-chocolate-chip-12-box) matches the 54% oats and sunflower lecithin. Milk is a precautionary warning in this recipe.
- [Canderel, 11260011](https://www.ocado.com/products/11260011) lists lactose from milk despite the vegan tag. [7th Heaven Dead Sea Mud Pac, 573040011](https://www.ocado.com/products/573040011) identifies milk-origin lactoperoxidase despite a broader brand statement. Both are marked nonvegan.
- [Purato rosé, 486078011](https://www.ocado.com/products/486078011) is blocked. Ocado’s 2025 listing declares a trace of egg under Contains. [Purato](https://www.puratowines.com/responsible-business) excludes animal products from vinification. The cause of that discrepancy remains unclear.

## Audit and reproduction

- [Stage](stage.json), [sitemap checksums](sitemap-captures.json) and [selection](scope.jsonl.gz) bind the source snapshot, previous decisions and exact changed fields. [Transitions](transitions.json) compare the script groups with the public release. [Preview](preview.json) and [application](application.json) compare decisions with the SQLite baseline.
- [Readings](readings.jsonl.gz) preserves per-ID decisions, supporting quotes and call references, including the earlier readings where evidence was supplemented. [Holds](holds.json) explains 209 conservative decisions. [Confirmations](confirmations.json) records 59 manually checked exclusions of animal ingredients supported by both deciding readings.
- [Initial accounting](accounting.json), [first supplement](supplement/accounting.json) and [second supplement](supplement-2/accounting.json) record coverage, disagreements and attempts. The adjacent `sources.json` files preserve dates, exact quotations, scope and product bindings. Each `vegan-candidates.csv` contains preliminary model outcomes. Use [decisions.csv](decisions.csv) for final labels.
- [Contradictory statements](contradictory-statements.csv) pairs 18 product claims with contrary Ocado evidence. [Live claims and blocks](live-claim-conflicts.csv) lists all ten blocks and seven nonvegan IDs with a positive live signal. No reports were sent.

From the repository root, the portable check starts from the existing 1.8.0 Git tag, verifies the frozen selection and review receipts, and requires an exact reconstruction of the candidate. It also checks for duplicates and overlapping sets. The [catalogue-only receipt](verification.json) and [tested runtime receipt](../runtime-1.9.0/verification.json) identify the two builds by SHA-256.

```sh
.venv/bin/python tools/verify_catalogue_candidate.py
node --check ocado-vegan-filter.user.js
OCADO_TEST_BROWSER=chromium OCADO_LIVE_TESTS=1 .venv/bin/python -m unittest discover -s tests
```

The original `ocado_products.sqlite` was opened read-only. The ignored local directory `.rollback-work/refresh-1.9.0-2026-12-11/` holds the capture, independent review databases, `before-activation.sqlite` and the applied `fresh.sqlite`. The [recovery receipt](raw-evidence-receipt.json) identifies the locally retained archive of source captures and attempt records. Every decompressed member was checked against its source.

The local export used `tools/update_userscript_allowlists.py --db .rollback-work/refresh-1.9.0-2026-12-11/fresh.sqlite --version 1.9.0` with `--dry-run` first. The subsequent default dry run selected the database by receipt and reported zero changes in all five groups.

All 199 tests passed on 12 December, including the live gherkins search and 21 rendered promotion cards. A [separate comparison](chromium-search-checks.csv) loaded ten live searches with each version in temporary Chromium. All ten candidate labels matched the review and the original links and enabled buttons remained intact. The Canderel card showed a live vegan icon but correctly displayed `Not vegan`. Clicks were tested only on local fixtures. These checks leave the installed userscript and browser profile untouched.
