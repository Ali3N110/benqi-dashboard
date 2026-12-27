"""Offline unit tests: hashing and decoding, staking replay, queue waits, the price split, yield, health factors, wording and publishing."""
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from benqi import build as B, config as K, derive as X, evm, findings as F, lending as L, net, series as S, staking as T, state as ST  # noqa: E402
from benqi.store import Daily, load  # noqa: E402
from benqi.validate import Report  # noqa: E402

E18 = 10 ** 18


def word(*xs):
    return "0x" + "".join(evm.pad(x) for x in xs)


class Evm(unittest.TestCase):
    def test_keccak_known_values(self):
        self.assertEqual(evm.keccak(b"").hex(), "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470")
        self.assertEqual(evm.sel("totalSupply()"), "18160ddd")
        self.assertEqual(evm.sel("balanceOf(address)"), "70a08231")
        self.assertEqual(evm.topic("Transfer(address,address,uint256)"), "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef")

    def test_reverted_and_short_results(self):
        self.assertIsNone(evm.u(None))
        self.assertIsNone(evm.u("0x"))
        self.assertIsNone(evm.u(word(7), 1))
        self.assertEqual(evm.u(word(7, 9), 1), 9)
        self.assertEqual(evm.addr(word(0xABC)), "0x" + "abc".rjust(40, "0"))

    def test_logs_paging_has_no_gaps_or_duplicates(self):
        chain = [{"blockNumber": hex(b), "logIndex": hex(i) if i else "0x", "timeStamp": hex(b), "n": (b, i)} for b in range(10, 30) for i in range(3)]
        old = evm.http_json

        def fake(url, **k):
            q = dict(p.split("=") for p in url.split("?")[1].split("&"))
            hit = [dict(r) for r in chain if int(q["fromBlock"]) <= int(r["blockNumber"], 16) <= int(q["toBlock"])]
            return {"status": "1", "result": hit[:int(q["offset"])]}
        evm.http_json = fake
        try:
            got = evm._routescan_logs("0x" + "0" * 40, 10, 29, ["0xaa"], page=7)
        finally:
            evm.http_json = old
        self.assertEqual([r["n"] for r in got], [r["n"] for r in chain])

    def test_pool_prices(self):
        self.assertAlmostEqual(ST.pool_price("cl", word(int(1.3 ** 0.5 * 2 ** 96)), None, None, None), 1.3, places=9)
        self.assertAlmostEqual(ST.pool_price("v2", None, word(100 * E18, 130 * E18, 0), None, None), 1.3)
        self.assertAlmostEqual(ST.pool_price("lb", None, None, word(2 ** 23 + 100), word(5)), 1.0005 ** 100)
        self.assertIsNone(ST.pool_price("cl", None, None, None, None))


class RateLimit(unittest.TestCase):
    def run_with(self, retry_after):
        sent, old = [], (net.urllib.request.urlopen, net._reserve, net._pause)
        waits = []

        def fake(req, timeout=0):
            sent.append(req)
            if len(sent) == 1:
                raise net.urllib.error.HTTPError("https://x", 429, "slow down", {"Retry-After": retry_after}, None)
            return io.BytesIO(b'{"ok": 1}')
        net.urllib.request.urlopen, net._reserve, net._pause = fake, lambda *a: None, lambda k, s: waits.append(s)
        try:
            try:
                return net.http_json("https://x?q=1"), len(sent), waits
            except net.FetchError as e:
                return str(e), len(sent), waits
        finally:
            net.urllib.request.urlopen, net._reserve, net._pause = old

    def test_short_wait_is_respected_and_long_wait_stops(self):
        self.assertEqual(self.run_with("60"), ({"ok": 1}, 2, [60]))
        res, sent, _ = self.run_with("3392")
        self.assertIn("rate limited for 3392 s", res)
        self.assertEqual(sent, 1)


class Staking(unittest.TestCase):
    def archive(self, rows):
        a = T.Archive.__new__(T.Archive)
        a.rows = rows
        return a

    def test_totals_before_and_after_the_upgrade(self):
        u = K.UPGRADE_BLOCK
        a = self.archive([(1, 0, 10, "S", (100, 100)), (2, 0, 20, "A", (10, 1)), (3, 0, 30, "R", (5, 20, 22)), (u + 5, 0, 99, "Q", (99, 10, 11, 11)), (u + 9, 0, 120, "C", (11, 11))])
        self.assertEqual(T.totals(a, 3), {"shares": 80, "pooled": 88})
        self.assertEqual(T.totals(a, u + 9), {"shares": 70, "pooled": 77})      # a claim after the upgrade changes neither

    def test_live_requests_lapse_after_17_days(self):
        d = 86400
        a = self.archive([(1, 0, 0, "U", (50,)), (2, 0, 1 * d, "U", (30,)), (3, 0, 16 * d, "R", (0, 50, 55))])
        self.assertEqual(T.live_requests(a, [(2, 2 * d), (3, 16 * d), (4, 17 * d + 1), (5, 18 * d + 1), (K.UPGRADE_BLOCK, 18 * d)]), [80, 30, 30, 0, 0])

    def test_queue_is_first_in_first_out_and_never_faster_than_two_days(self):
        d, u = 86400, K.UPGRADE_BLOCK
        a = self.archive([(u + 1, 0, 0, "Q", (0, 1, 10 * E18, 10 * E18)), (u + 2, 0, 1 * d, "Q", (1 * d, 1, 20 * E18, 30 * E18)), (u + 3, 0, 1 * d + 9, "S", (15 * E18, 1)),
                          (u + 4, 0, 5 * d, "D", (20 * E18,)), (u + 5, 0, 6 * d, "C", (10 * E18, 10 * E18))])
        fund, bal = T.funding(a, {"ts": 0, "avax": 0, "requested": 0})
        q = T.queue(a, fund)
        self.assertEqual([x["ready"] for x in q], [2 * d, 5 * d])               # the first is funded early but waits 2 days
        self.assertEqual([x["claimed"] for x in q], [6 * d, None])
        self.assertEqual(bal["avax"], 25 * E18)

    def test_split_adds_up_exactly(self):
        path = [(100.0, 1.0, 10.0), (90.0, 1.1, 12.0), (120.0, 1.1, 6.0)]
        r = X.decompose(path)
        self.assertAlmostEqual(r["price"] + r["flows"] + r["rewards"], 120 * 1.1 * 6 - 1000)
        self.assertAlmostEqual(r["flows_avax"] + r["rewards_avax"], 132 - 100)
        still = X.decompose([(100.0, 1.0, 10.0), (100.0, 1.0, 5.0)])
        self.assertEqual((still["price"], still["flows"], still["rewards"]), (-500.0, 0.0, 0.0))

    def test_yield_leaves_out_lumps(self):
        ds = S.day_range("2026-01-01", "2026-01-31")
        r, v = {}, 1.0
        for i, d in enumerate(ds):
            v *= 1.0001 if i != 10 else 1.002
            r[d] = v
        y, raw, odd = X.staking_yield(r, "2026-01-31")
        self.assertEqual(odd, ["2026-01-11"])
        self.assertAlmostEqual(y, (1.0001 ** 365 - 1) * 100, places=6)
        self.assertGreater(raw, y)
        self.assertEqual(X.staking_yield({"2026-01-31": 1}, "2026-01-31"), (None, None, []))


class Derive(unittest.TestCase):
    def test_interest_and_apy(self):
        self.assertAlmostEqual(X.interest(1000, 1.0, 1010, 1.01), 10)            # nobody borrowed or repaid
        self.assertEqual(X.interest(1000, 0, 5, 1), 0.0)
        self.assertAlmostEqual(X.apy(0.05 / 365 / 86400), ((1 + 0.05 / 365) ** 365 - 1) * 100)

    def test_deepest_pool_ignores_thin_pools(self):
        self.assertEqual(X.deepest_pool({"a": [10, 10, 9.9], "b": [30000, 20000, 1.3]}, 25000), ("b", 1.3, 59000.0))
        self.assertIsNone(X.deepest_pool({"a": [10, 10, 9.9]}, 25000))
        # July 21, 2026: 104,764 AVAX against 0.85 sAVAX, price 6.9% above redemption
        self.assertEqual(X.deepest_pool({"cl": [0.849, 104764.45, 1.36483], "v2": [10423.4, 13232.2, 1.26948]}, 25000)[0], "v2")

    def test_only_complete_months(self):
        s = {d: 1.0 for d in S.day_range("2026-01-01", "2026-03-15")}
        self.assertEqual(X.monthly(s, "2026-03-15"), {"2026-01": 31.0, "2026-02": 28.0})
        del s["2026-02-03"]
        self.assertEqual(X.monthly(s, "2026-03-15"), {"2026-01": 31.0})

    def test_rolling_sum_needs_every_day(self):
        self.assertEqual(X.rolling_sum({"a": 1, "b": 2, "c": None}, ["a", "b", "c"], 2), {"a": None, "b": 3, "c": None})


class Lending(unittest.TestCase):
    px, cf = {"AVAX": 10.0, "sAVAX": 13.0, "USDC": 1.0}, {"AVAX": 0.5, "sAVAX": 0.6, "USDC": 0.8}

    def acc(self, coll, debt):
        a = {"address": "0x1", "coll": coll, "debt": debt, "supplied": coll}
        a.update(L.health(a, self.px, self.cf))
        return a

    def test_health_and_shock(self):
        a = self.acc({"AVAX": 100}, {"USDC": 400})
        self.assertAlmostEqual(a["hf"], 1.25)
        self.assertAlmostEqual(L.health(a, self.px, self.cf, 20)["hf"], 1.0)
        b = self.acc({"USDC": 1000}, {"AVAX": 70})                               # an AVAX borrower gets safer when AVAX falls
        self.assertGreater(L.health(b, self.px, self.cf, 10)["hf"], b["hf"])

    def test_stress_and_bands_cover_everyone(self):
        acc = [self.acc({"AVAX": 100}, {"USDC": 400}), self.acc({"USDC": 1000}, {"USDC": 100}), self.acc({"AVAX": 1}, {"USDC": 20}), self.acc({"AVAX": 1}, {"USDC": 0.5})]
        s = L.stress(acc, self.px, self.cf)
        self.assertEqual([x["accounts"] for x in s], [1, 1, 1, 1, 2])
        self.assertAlmostEqual(s[0]["uncovered"], 10)
        self.assertEqual(sum(b["accounts"] for b in L.bands(acc)), 3)            # the one below $1 is left out
        self.assertEqual([hi for _, hi, _ in L.BANDS][:-1], [lo for lo, _, _ in L.BANDS][1:])


class Wording(unittest.TestCase):
    def ctx(self, fy=-2e6, fq=-0.5e6, **k):
        def c(n, f):
            a0 = 24e6
            a1 = a0 + f + 1e6
            return dict(days=n, avax0=a0, avax1=a1, usd0=a0 * 12, usd1=a1 * 6, price=-150e6, flows=f * 9, rewards=9e6, flows_avax=f, rewards_avax=1e6, dep_const=-20.0, loans_const=-30.0, dep_usd=-60.0)
        x = dict(changes=[c(7, fq / 4), c(30, fq), c(90, fq * 2), c(365, fy)], share_d=51.8, share_t=9.1, validators=110, top10=40.0, stake=23e6, day="2026-12-23", peak="2025-11-11", peak_v=25e6, debt=26e6,
                 top_loan=55.4, fees30=7e5, fees30_prev=8e5, rev30=8e4, queue={"waiting": 60000, "after": {"ready": {"n": 2500, "median": 3.2, "p90": 8.0, "max": 13.9}}})
        x.update(k)
        return x

    def test_verdict_follows_net_flows(self):
        self.assertEqual(F.answer(self.ctx())[0], "Shrinking, even without price")
        self.assertEqual(F.answer(self.ctx(2e6, 1e6))[0], "Growing without price")
        self.assertEqual(F.answer(self.ctx(1e4, 1e4))[0], "Flat without price")
        self.assertEqual(F.answer(self.ctx(-2e6, 1e6))[0], "Smaller than a year ago, growing again in the last 30 days")
        self.assertIn("unstake requests exceeded new stakes by 2.00M AVAX (8.3%", F.answer(self.ctx())[1])
        self.assertIn("new stakes exceeded unstake requests by 2.00M AVAX (8.3%", F.answer(self.ctx(2e6))[1])

    def test_findings_follow_the_data(self):
        t = lambda **k: " ".join(f["title"] + ". " + f["text"] for f in F.build(self.ctx(**k)))   # noqa: E731
        self.assertIn("Net outflow of 500K AVAX", t())
        self.assertIn("Net inflow of 500K AVAX", t(fq=5e5))
        self.assertIn("Lending deposits fell 20%", t())
        self.assertIn("its highest day so far", t(peak="2026-12-23"))
        self.assertNotIn("wait to unstake", t(queue={"waiting": 1, "after": {"ready": None}}))

    def test_queue_text_when_every_request_took_the_minimum(self):
        q = {"waiting": 71000, "after": {"ready": {"n": 947, "median": 2.0, "p90": 2.0, "max": 2.0}}}
        x = next(f for f in F.build(self.ctx(queue=q)) if f["id"] == "queue")
        self.assertIn("All 947 requests", x["text"])
        self.assertIn("2 days", x["title"])

    def test_no_causes_owners_or_long_dashes(self):
        t = json.dumps([F.answer(self.ctx()), F.build(self.ctx())], ensure_ascii=False)
        for bad in ("because", "due to", "sold", "controls", "\u2014", "\u2013"):
            self.assertNotIn(bad, t)


class ValidateAndPublish(unittest.TestCase):
    def test_tolerance_and_missing(self):
        r = Report("2026-01-02")
        r.compare_series("x", "x", {"a": 100, "b": 100}, {"a": 100.5, "b": 102}, ["a", "b"], tol_pct=1.0)
        r.compare_series("y", "y", {"a": 1}, {}, ["a"], tol_pct=1.0)
        r.compare_series("z", "z", {"a": 100}, {"a": 200}, ["a"], tol_pct=1.0, hard=False)
        self.assertEqual([c["status"] for c in r.checks], ["fail", "fail", "warn"])
        self.assertTrue(r.failed())

    def test_failure_keeps_last_good_data(self):
        class Store:
            def __init__(self):
                self.n = 0

            def commit(self, *a):
                self.n += 1
            write = commit
        with tempfile.TemporaryDirectory() as t:
            old = B.DATA, B.CACHE, B.build
            B.DATA, B.CACHE = t, os.path.join(t, "cache")
            s = Store()

            def result(v, ok):
                rep = Report("2026-01-01")
                rep.require("a", "a", ok, "broken")
                out = {n: {"v": v} for n in B.FILES + ("meta",)}
                out["meta"] = {"last_complete_day": "2026-01-01"}
                return lambda: (out, rep, (s, s, {}, [], s, s))
            try:
                B.build = result(1, True)
                self.assertEqual(B.main(), 0)
                done = s.n
                B.build = result(2, False)
                self.assertEqual(B.main(), 2)
                self.assertEqual(s.n, done)                       # event positions do not move after a failed check
                self.assertEqual(load(os.path.join(t, "staking.json")), {"v": 1})
                h = load(os.path.join(t, "health.json"))
                self.assertEqual((h["status"], h["last_good_day"], len(h["failed_checks"])), ("failed", "2026-01-01", 1))

                def boom():
                    raise RuntimeError("source down")
                B.build = boom
                err, sys.stderr = sys.stderr, io.StringIO()
                try:
                    self.assertEqual(B.main(), 1)
                finally:
                    sys.stderr = err
                self.assertEqual(load(os.path.join(t, "health.json"))["status"], "error")
                B.build = result(3, True)
                self.assertEqual(B.main(), 0)
                self.assertEqual(load(os.path.join(t, "health.json"))["status"], "ok")
            finally:
                B.DATA, B.CACHE, B.build = old

    def test_daily_store_round_trip(self):
        with tempfile.TemporaryDirectory() as t:
            d = Daily(t, "x")
            d.put("2025-12-31", {"v": 1})
            d.put("2026-01-01", {"v": 2})
            d.write()
            self.assertEqual(sorted(os.listdir(os.path.join(t, "x"))), ["2025.jsonl", "2026.jsonl"])
            self.assertEqual(Daily(t, "x").rows["2026-01-01"]["v"], 2)

    def test_config_sane(self):
        self.assertEqual(datetime.fromtimestamp(K.UPGRADE_TS, timezone.utc).date().isoformat(), K.UPGRADE_DAY)
        self.assertTrue(all(a == a.lower() and len(a) == 42 for a in (K.SAVAX, K.COMPTROLLER, K.QISAVAX, K.QI, K.VEQI, K.IGNITE, K.ISO_COMPTROLLER, *ST.POOLS)))


class NodeLogs(unittest.TestCase):
    def test_windows_cover_the_range_once_and_a_failure_uses_the_second_source(self):
        asked, old = [], (evm._node_logs, evm._routescan_logs)

        def node(a, start, end, topics):
            asked.append((start, end))
            if start == 60:
                raise net.FetchError("down")
            return [{"_k": (start, 0)}]
        evm._node_logs, evm._routescan_logs = node, lambda a, s_, e, t: [{"_k": (s_, 99)}]
        try:
            got = [r["_k"] for pg in evm.logs("0x" + "1" * 40, 10, 129, "0xaa", step=50) for r in pg]
        finally:
            evm._node_logs, evm._routescan_logs = old
        self.assertEqual(asked, [(10, 59), (60, 109), (110, 129)])
        self.assertEqual(got, [(10, 0), (60, 99), (110, 0)])


class IdleStake(unittest.TestCase):
    def utxo(self, amount, kind=7, asset=K.AVAX_ASSET):
        inner = (b"\0" * 8 + (7).to_bytes(4, "big")) if kind == 22 else b""
        return "0x" + (b"\0" * 38 + bytes.fromhex(asset) + kind.to_bytes(4, "big") + inner + amount.to_bytes(8, "big") + b"\0" * 40).hex()

    def test_amounts_of_plain_locked_and_foreign_outputs(self):
        from benqi import other
        self.assertEqual(other.utxo_navax(self.utxo(325649903783961)), 325649903783961)
        self.assertEqual(other.utxo_navax(self.utxo(5, 22)), 5)
        self.assertEqual(other.utxo_navax(self.utxo(5, asset="ab" * 32)), 0)
        with self.assertRaises(net.FetchError):
            other.utxo_navax(self.utxo(5, 9))

    def test_transfers_in_both_directions_count_and_a_silent_host_does_not_stop_the_run(self):
        from unittest import mock
        from benqi import other
        x = lambda n: {"utxos": [self.utxo(n * 10**9)], "endIndex": {}}      # noqa: E731
        p = lambda m, q: x(3 if q.get("sourceChain") == "C" else 100)       # noqa: E731
        with mock.patch.object(other, "prpc", p), mock.patch.object(other, "rpc", lambda *a, **k: x(40)):
            self.assertEqual(other.staking_wallet(), (100.0, 43.0))
        with mock.patch.object(other, "prpc", p), mock.patch.object(other, "rpc", side_effect=net.FetchError("down")):
            self.assertEqual(other.staking_wallet(), (100.0, 3.0))

    def test_a_reading_that_is_off_is_taken_once_more(self):
        from unittest import mock
        from benqi import other
        r = lambda idle: {"benqi": 80, "funded": 10, "idle": idle, "moving": 1, "free": 1, "backing": 100}   # noqa: E731
        for readings, idle, calls in (([r(8)], 8, 1), ([r(5), r(8)], 8, 2), ([r(5), r(4)], 4, 2)):
            with mock.patch.object(other, "pchain", side_effect=readings) as m:
                self.assertEqual((other.settled_pchain("2026-12-26")["idle"], m.call_count), (idle, calls))


class CancelledRequests(unittest.TestCase):
    def test_a_cancelled_request_is_not_open_any_more(self):
        with tempfile.TemporaryDirectory() as d:
            a = T.Archive(d)
            a.rows = [(100, 0, 1000, "U", (50,)), (101, 0, 1100, "U", (70,)), (102, 0, 1200, "X", (1000, 50))]
            self.assertEqual(T.live_requests(a, [(101, 1100), (102, 1200), (103, 1100 + T.LIFE + 1)]), [120, 70, 0])


class ArchiveFiles(unittest.TestCase):
    def test_round_trip_keeps_exact_integers_and_compresses_finished_months(self):
        with tempfile.TemporaryDirectory() as d:
            a = T.Archive(d)
            a.end = 200
            a.rows = [(100, 1, 1793491200, "S", (10 ** 24 + 1, 7)), (150, 2, 1797984000, "Q", (1, 2, 3, 4))]      # Nov 1 and Dec 23, 2026
            a.dirty = {"2026-11", "2026-12"}
            a.commit()
            self.assertEqual(sorted(f for f in os.listdir(a.dir) if "csv" in f), ["2026-11.csv.gz", "2026-12.csv"])
            b = T.Archive(d)
            self.assertEqual(b.rows, a.rows)
            self.assertEqual(b.cursor["S"], 200)


if __name__ == "__main__":
    unittest.main()
