"""Open the site in headless Chrome and confirm every chart, table and block draws, for every range.

Serves the repo on localhost, loads index.html with ?render=all (no lazy loading) for each
view, and reads the rendered DOM. Fails if any chart card shows an error or never draws.
No dependencies beyond Python and a Chrome/Chromium/Edge binary.

Usage: python scripts/check_render.py [--browser PATH]
"""
import argparse
import functools
import http.server
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VIEWS = [("all days", "range=0"), ("1 year, USD", "range=365&unit=usd"), ("90 days, AVAX", "range=90&unit=avax"), ("30 days", "range=30"), ("7 days", "range=7")]
CANDIDATES = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome", "msedge",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]


def find_browser(explicit):
    for c in ([explicit] if explicit else []) + CANDIDATES:
        p = shutil.which(c) or (c if os.path.isfile(c) else None)
        if p:
            return p
    sys.exit("no Chrome/Chromium/Edge found; pass --browser")


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def dump(browser, url):
    with tempfile.TemporaryDirectory() as prof:
        r = subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run",
                            f"--user-data-dir={prof}", "--window-size=1280,900",
                            "--virtual-time-budget=30000", "--dump-dom", url],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    return r.stdout


# Blocks that must be filled from the data.
BLOCKS = [("kpis", r'id="kpis"[^>]*>\s*<div class="kpi">'), ("findings", r'id="findings"[^>]*>\s*<li>'), ("split", r'id="split"[^>]*>.*?<td>Net flows</td>')] + [
    (t, rf'id="{t}"[^>]*>\s*<div class="card"><div class="scroll"><table>') for t in
    ("t-tvl", "t-events", "t-queue", "t-queue-now", "t-share", "t-split", "t-nodes", "t-pools", "t-groups", "t-holders", "t-peg", "t-markets", "t-bands", "t-stress", "t-bad",
     "t-liqsum", "t-pairs", "t-liqtop", "t-conc", "t-borrowers", "t-legacy", "t-power", "t-stakers", "t-ignite", "t-ignite-m", "checks")]

_last_dom = [""]


def check(dom):
    _last_dom[0] = dom
    cards = re.findall(r'<article class="card[^"]*" id="c-(\w+)">(.*?)</article>', dom, re.S)
    drawn, nodata, failed, stuck = [], [], [], []
    for cid, html in cards:
        if "chart-error" in html:
            failed.append(cid)
        elif 'class="uplot' in html:
            drawn.append(cid)
        elif "Daily record since" in html and "<b>" in html:       # an archive with a single day shows its value and says when it started
            drawn.append(cid)
        elif "No data in this range" in html:
            nodata.append(cid)
        else:
            stuck.append(cid)
    return cards, drawn, nodata, failed, stuck


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--browser")
    args = ap.parse_args()
    browser = find_browser(args.browser)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=ROOT))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port, bad = srv.server_address[1], False
    try:
        for name, q in VIEWS:
            cards, drawn, nodata, failed, stuck = check(dump(browser, f"http://127.0.0.1:{port}/?render=all&{q}"))
            dom = _last_dom[0]
            empty = [b for b, pat in BLOCKS if not re.search(pat, dom, re.S)]
            broken = sorted(set(re.findall(r">([^<>]*(?:undefined|NaN|Infinity)[^<>]*)<", re.sub(r"<script.*?</script>", "", dom, flags=re.S))))
            ok = cards and not failed and not stuck and not empty and not broken
            bad |= not ok
            if broken:
                print("      broken values:", broken[:5])
            if empty:
                print(f"      empty blocks: {', '.join(empty)}")
            print(f"{'PASS' if ok else 'FAIL'}  {name:12} {len(drawn)}/{len(cards)} drawn"
                  + (f", no data in range: {','.join(nodata)}" if nodata else "")
                  + (f", ERROR: {','.join(failed)}" if failed else "")
                  + (f", never drew: {','.join(stuck)}" if stuck else "")
                  + ("" if cards else " (page did not build any chart card)"))
    finally:
        srv.shutdown()
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
