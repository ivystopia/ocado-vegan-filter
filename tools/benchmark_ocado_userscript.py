#!/usr/bin/env python3
"""Benchmark the userscript in clean browsers using retained Ocado DOMs and images.

Use --baseline for alternating comparisons against an earlier userscript.
The other variants are diagnostic ablations for historical releases.
Replay pages block external resources with CSP. --live measures public Ocado pages
without using shopping controls or changing the installed userscript.
"""

import argparse
import hashlib
import json
import platform
import tempfile
import threading
import time
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from userscript_browser import BROWSERS, decline_advertising_cookies, headless_browser, wait_for_products

ROOT = Path(__file__).resolve().parents[1]
OUT = None

INSTRUMENT = """
  const audit = window.__audit = {runs: [], queues: [], processCards:0, hydration:[], canvas:[], classScans:0, pending:()=>scheduled};
  if (typeof queueMutations === 'function') {
    const originalQueue = queueMutations;
    queueMutations = function(records) {const start=performance.now(); try{return originalQueue(records);}finally{audit.queues.push(performance.now()-start);}};
  }
  const originalRun = run;
  run = function() {const start=performance.now(); try{return originalRun();}finally{audit.runs.push(performance.now()-start);}};
  const originalProcessCard = processCard;
  processCard = function(card) {audit.processCards++; return originalProcessCard(card);};
  const originalIndex = indexHydrationProducts;
  indexHydrationProducts = function(roots) {const start=performance.now(); try{return originalIndex(roots);}finally{audit.hydration.push(performance.now()-start);}};
  if (typeof grayscaleImageDataUrl === 'function') {
    const originalGrayscale = grayscaleImageDataUrl;
    grayscaleImageDataUrl = function(...args) {const start=performance.now(); try{return originalGrayscale(...args);}finally{audit.canvas.push(performance.now()-start);}};
  }
  if (typeof firstDocumentClassMatching === 'function') {
    const originalClassScan = firstDocumentClassMatching;
    firstDocumentClassMatching = function(...args) {audit.classScans++; return originalClassScan(...args);};
  }
"""

SCOPED_OBSERVER = """new MutationObserver((records) => {
    if(records.some(record => {
      const el=record.target.nodeType===1 ? record.target : record.target.parentElement;
      return el?.closest(CARD_SELECTOR) || [...record.addedNodes].some(n => n.nodeType===1 && (n.matches(CARD_SELECTOR) || n.querySelector(CARD_SELECTOR)));
    })) scheduleRun();
  })"""


def source_for(variant, source):
    if "no_canvas" in variant:
        assert source.count("      replaceWithGrayscaleImage(image);") == 1
        source = source.replace("      replaceWithGrayscaleImage(image);", "")
    if "no_animation" in variant:
        animation_loop = "      for (const animation of image.getAnimations()) {\n        animation.cancel();\n      }"
        assert source.count(animation_loop) == 1
        source = source.replace(animation_loop, "")
    if "scoped" in variant:
        assert source.count("new MutationObserver(scheduleRun)") == 1
        source = source.replace("new MutationObserver(scheduleRun)", SCOPED_OBSERVER)
    assert source.count("  let scheduled = false;") == 1
    return source.replace("  let scheduled = false;", INSTRUMENT + "\n  let scheduled = false;")


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def start_server():
    handler = partial(QuietHandler, directory=str(OUT))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


def prepare():
    fixtures = {name: json.loads((OUT / f"{name}.json").read_text()) for name in ["promotions", "milk"]}
    mapping = json.loads((OUT / "image-map.json").read_text())
    for name, fixture in fixtures.items():
        html = "<!doctype html><html><head><meta charset=\"utf-8\"><meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src 'self' data: blob:; style-src 'unsafe-inline'; script-src 'unsafe-inline'\">"
        html += (
            "<style>"
            + fixture["css"]
            + "</style><style>body{margin:0}#grid{display:grid;grid-template-columns:repeat(5,250px);gap:16px}.audit-wrapper{min-width:0}#unrelated{position:fixed;right:0;top:0}</style></head><body>"
        )
        html += (
            '<header id="unrelated">Header</header>'
            + fixture["template"]
            + '<main id="grid">'
            + "".join('<div class="audit-wrapper">' + c + "</div>" for c in fixture["cards"])
            + "</main></body></html>"
        )
        (OUT / f"{name}.html").write_text(html)
    return fixtures, mapping


def load_case(driver, base, name, fixture, mapping, multiplier=1):
    driver.get(base + "/" + name + ".html")
    driver.execute_async_script(
        """
      const mapping=arguments[0], products=arguments[1], multiplier=arguments[2], done=arguments[3];
      window.__INITIAL_STATE__={data:{products}};
      const grid=document.querySelector('#grid'), initial=Array.from(grid.children);
      for(let n=1;n<multiplier;n++) for(const child of initial) grid.append(child.cloneNode(true));
      document.querySelectorAll('a').forEach(a=>a.addEventListener('click', e=>e.preventDefault()));
      Promise.all([...document.images].map(image=>new Promise(resolve=>{
        const original=image.src;
        image.removeAttribute('srcset'); image.removeAttribute('sizes'); image.loading='eager';
        image.onload=resolve; image.onerror=resolve;
        if(!mapping[original]) throw new Error('Missing image mapping');
        image.src=mapping[original]; image.srcset=mapping[original]+' 200w'; image.sizes='175px';
        if(image.complete) resolve();
      }))).then(()=>requestAnimationFrame(()=>requestAnimationFrame(done)));
    """,
        mapping,
        fixture["products"],
        multiplier,
    )


def read_metrics(driver):
    return driver.execute_script("""
      const {pending, ...a}=window.__audit;
      return {...a, muted:document.querySelectorAll('.ocado-vegan-filter-muted').length,
        loadedImages:[...document.images].filter(i=>i.complete && i.naturalWidth).length,
        converted:document.querySelectorAll('[data-ocado-vegan-filter-grayscale-source]').length,
        failed:document.querySelectorAll('[data-ocado-vegan-filter-grayscale-failed-source]').length,
        dataUrlCharacters:[...document.images].reduce((n,i)=>n+(i.src.startsWith('data:')?i.src.length:0),0),
        states:[...document.querySelectorAll('.product-card-container')].map(c=>({
          rendered:!!c.querySelector('a[href*="/products/"]'),
          muted:c.classList.contains('ocado-vegan-filter-muted'),
          button:c.querySelector('[data-test="counter-button"]')?.textContent,
          disabled:c.querySelector('[data-test="counter-button"]')?.disabled
        }))};
    """)


def reset_metrics(driver):
    driver.execute_script("""
      Object.assign(window.__audit, {runs: [], queues: [], processCards: 0, hydration: [], canvas: [], classScans: 0});
    """)


def mutation_phase(driver, target, iterations=20):
    reset_metrics(driver)
    return driver.execute_async_script(
        """
      const target=arguments[0], iterations=arguments[1], done=arguments[2]; let n=0;
      const el=target==='unrelated' ? document.querySelector('#unrelated')
        : document.querySelector('.product-card-container a[href*="/products/"]').closest('.product-card-container');
      const ticks=[];let previous=performance.now();
      function step() {
        if(n===iterations) {const {pending, ...audit}=window.__audit;done({...audit,ticks});return;}
        el.classList.toggle('audit-mutation');n++;
        requestAnimationFrame(()=>requestAnimationFrame(()=>{
          const now=performance.now();ticks.push(now-previous);previous=now;step();
        }));
      }
      step();
    """,
        target,
        iterations,
    )


def run():
    global OUT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", choices=BROWSERS, default="firefox")
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--stress", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument(
        "--variants",
        nargs="+",
        choices=["current", "no_canvas", "no_animation", "no_canvas_no_animation_scoped"],
        default=["current"],
    )
    parser.add_argument("--fixture", type=Path, default=ROOT / "benchmarks/firefox-2026-09-04.zip")
    parser.add_argument("--userscript", type=Path, default=ROOT / "ocado-vegan-filter.user.js")
    parser.add_argument("--baseline", type=Path, help="Compare a second file in the same browser, alternating run order")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    source = args.userscript.read_text()
    scripts = {variant: source_for(variant, source) for variant in args.variants}
    if args.baseline:
        if args.variants != ["current"]:
            parser.error("--baseline cannot be combined with historical ablations")
        baseline = args.baseline.read_text()
        scripts["baseline"] = source_for("baseline", baseline)
    with tempfile.TemporaryDirectory(prefix="ocado-benchmark-") as temporary:
        OUT = Path(temporary)
        with headless_browser(args.browser) as driver:
            driver.set_window_size(1440, 1000)
            driver.set_script_timeout(90)
            report = {
                "browser_name": args.browser,
                "browser": driver.capabilities["browserVersion"],
                "platform": platform.platform(),
                "userscript_sha256": hashlib.sha256(source.encode()).hexdigest(),
                "results": [],
            }
            if args.baseline:
                report["baseline_sha256"] = hashlib.sha256(baseline.encode()).hexdigest()
            if args.live:
                run_live(driver, args, report, scripts)
            else:
                with zipfile.ZipFile(args.fixture) as archive:
                    archive.extractall(OUT)
                run_benchmark(driver, args, report, scripts)


def run_benchmark(driver, args, results, scripts):
    fixtures, mapping = prepare()
    server, base = start_server()
    variants = list(scripts)
    try:
        for repetition in range(args.repeats):
            for name, fixture in fixtures.items():
                offset = repetition % len(variants)
                for variant in variants[offset:] + variants[:offset]:
                    multiplier = 8 if args.stress else 1
                    load_case(driver, base, name, fixture, mapping, multiplier)
                    compile_ms = driver.execute_script(
                        "const t=performance.now();(0,eval)(arguments[0]);return performance.now()-t;",
                        scripts[variant],
                    )
                    driver.execute_async_script("""
                      const done=arguments[0];
                      function settled() {
                        if(window.__audit.pending()) requestAnimationFrame(settled);
                        else requestAnimationFrame(()=>setTimeout(done,100));
                      }
                      requestAnimationFrame(settled);
                    """)
                    initial = read_metrics(driver)
                    assert initial["loadedImages"] == len(fixture["images"]) * multiplier, initial["loadedImages"]
                    unrelated = mutation_phase(driver, "unrelated")
                    single = mutation_phase(driver, "single")
                    row = {
                        "page": name,
                        "cards": len(fixture["cards"]) * multiplier,
                        "variant": variant,
                        "repetition": repetition,
                        "compile_and_init_ms": compile_ms,
                        "initial": initial,
                        "unrelated": unrelated,
                        "single": single,
                    }
                    results["results"].append(row)
                    print(
                        json.dumps(
                            {
                                "page": name,
                                "variant": variant,
                                "rep": repetition,
                                "first": initial["runs"],
                                "initialCanvasMs": sum(initial["canvas"]),
                                "unrelatedMs": sum(unrelated["runs"]),
                                "oneCardMs": sum(single["runs"]),
                            }
                        ),
                        flush=True,
                    )
                    args.output.parent.mkdir(parents=True, exist_ok=True)
                    args.output.write_text(json.dumps(results, indent=2) + "\n")
    finally:
        server.shutdown()
        server.server_close()


def run_live(driver, args, report, scripts):
    results = report["results"]
    driver.set_page_load_timeout(60)
    for rep in range(args.repeats):
        for page, url in [
            ("promotions", "https://www.ocado.com/promotions"),
            ("milk", "https://www.ocado.com/search?q=milk"),
            ("toiletries", "https://www.ocado.com/search?q=toiletries"),
        ]:
            for variant in scripts if rep % 2 == 0 else reversed(scripts):
                driver.get(url)
                wait_for_products(driver)
                if not results:
                    decline_advertising_cookies(driver)
                time.sleep(2)
                assert not driver.execute_script('return Boolean(document.querySelector("#ocado-vegan-filter-style"))')
                before = driver.execute_script("""return {cards:document.querySelectorAll('.product-card-container').length,
                  elements:document.querySelectorAll('*').length, images:[...document.querySelectorAll('.product-card-container img')].map(i=>({loaded:i.complete && i.naturalWidth>0,w:i.naturalWidth,h:i.naturalHeight}))};""")
                init = driver.execute_script(
                    "const t=performance.now();(0,eval)(arguments[0]);return performance.now()-t;", scripts[variant]
                )
                time.sleep(1)
                initial = read_metrics(driver)
                reset_metrics(driver)
                for _ in range(8):
                    driver.execute_script("window.scrollBy(0,650);")
                    time.sleep(0.4)
                time.sleep(0.5)
                scrolled = read_metrics(driver)
                offset = driver.execute_script("return window.scrollY;")
                if offset <= 0:
                    raise RuntimeError(f"{page}: page did not scroll")
                row = {
                    "rep": rep,
                    "page": page,
                    "variant": variant,
                    "before": before,
                    "compile_and_init_ms": init,
                    "initial": initial,
                    "scrolled": scrolled,
                    "scroll_y": offset,
                }
                results.append(row)
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(report, indent=2) + "\n")
                print(
                    json.dumps(
                        {
                            "rep": rep,
                            "page": page,
                            "variant": variant,
                            "cards": before["cards"],
                            "initial": initial["runs"],
                            "canvasMs": sum(initial["canvas"]),
                            "scrollRuns": len(scrolled["runs"]),
                            "scrollMs": sum(scrolled["runs"]),
                            "maxScrollMs": max(scrolled["runs"], default=0),
                        }
                    ),
                    flush=True,
                )


if __name__ == "__main__":
    run()
