"""The published JSON must hold every column the page reads, day by day, and the parts must add up to the totals.

Also: every chart placed in index.html is defined, every defined chart is placed, and no long dashes reach the page."""
import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return f.read()


def data(name):
    return json.loads(read("data", name + ".json"))


def charts():
    src = read("assets", "charts.js")
    return json.loads(src[src.index("window.CHARTS =") + len("window.CHARTS ="):].strip().rstrip(";"))


def block(f, c, v):
    p = v.get("path") or c.get("path")
    return f.get(p) if p else f


class FrontendContract(unittest.TestCase):
    def test_every_column_exists_and_has_every_day(self):
        problems, cache = [], {}
        for cid, c in charts().items():
            f = cache.setdefault(c["file"], data(c["file"]))
            for v in c["views"]:
                blocks = [(o["id"], f.get(o["id"])) for o in f["options"]] if c.get("select") else [(v.get("id", ""), block(f, c, v))]
                self.assertTrue(blocks, cid)
                keys = {s[0] for s in v["series"]} | ({v["total"]} if v.get("total") else set())
                for name, b in blocks:
                    if not b or "dates" not in b:
                        problems.append(f"{cid}: block '{name}' missing")
                        continue
                    problems += [f"{cid}/{name}: column '{k}' missing or wrong length" for k in keys if len(b.get(k, [])) != len(b["dates"])]
        self.assertEqual(problems, [], "\n" + "\n".join(problems))

    def test_stacks_add_up_to_their_total(self):
        cache = {}
        for cid, c in charts().items():
            for v in c["views"]:
                if v["type"] not in ("stack", "sbar"):
                    continue
                b = block(cache.setdefault(c["file"], data(c["file"])), c, v)
                for i, d in enumerate(b["dates"]):
                    t = b[v["total"]][i] or 0
                    s = sum(b[k[0]][i] or 0 for k in v["series"])
                    self.assertAlmostEqual(s, t, delta=max(1.0, abs(t) * 1e-5), msg=f"{cid} {v.get('id', '')} {d}")

    def test_page_places_every_chart_once(self):
        placed = re.findall(r'data-chart="(\w+)"', read("index.html"))
        self.assertEqual(len(placed), len(set(placed)))
        self.assertEqual(set(placed), set(charts()))

    def test_every_block_the_script_fills_exists(self):
        ids = set(re.findall(r'id="([\w-]+)"', read("index.html")))
        used = set(re.findall(r"box\('([\w-]+)'", read("assets", "app.js"))) | set(re.findall(r"sortable\('([\w-]+)'", read("assets", "app.js")))
        self.assertEqual(used - ids, set())

    def test_all_files_cover_the_same_days(self):
        m = data("meta")
        for n in ("staking", "where", "peg", "lending", "liquidations", "qi"):
            d = data(n)["dates"]
            self.assertEqual((d[0], d[-1]), (m["start"], m["last_complete_day"]), n)

    def test_plain_text(self):
        text = "".join(read(*p) for p in (("index.html",), ("assets", "app.js"), ("assets", "charts.js"), ("README.md",), ("docs", "DECISIONS.md"))) + json.dumps([data("overview"), data("validation")], ensure_ascii=False)
        self.assertNotRegex(text, "[\u2013\u2014]")

    def test_overview(self):
        o = data("overview")
        self.assertGreaterEqual(len(o["findings"]), 3)
        self.assertEqual([c["days"] for c in o["changes"]], [7, 30, 90, 365])
        for c in o["changes"]:
            self.assertAlmostEqual(c["usd0"] + c["price"] + c["flows"] + c["rewards"], c["usd1"], delta=100)
            self.assertAlmostEqual(c["avax0"] + c["flows_avax"] + c["rewards_avax"], c["avax1"], delta=5)
        t = o["tvl"]
        self.assertAlmostEqual(t["with"] - t["overlap"], t["without"], delta=10)


if __name__ == "__main__":
    unittest.main()
