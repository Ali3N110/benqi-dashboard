#!/usr/bin/env python3
"""Recompute every KPI and the numbers behind the findings from raw sources, by a path that shares no code with scripts/benqi.

- Contracts: one plain eth_call per value (no Multicall). Lending uses exchangeRateCurrent() and totalBorrowsCurrent(), which add
  interest themselves, where the pipeline runs accrueInterest() first and reads the stored values.
- AVAX price: DefiLlama for the same second, where the pipeline uses the Chainlink feed.
- P-Chain: delegations summed again from the node. This is a live reading, so it can differ slightly from the published one.
- Fees and revenue: DefiLlama, where the pipeline uses reward events and borrow indexes.
Usage: python scripts/verify_headlines.py [URL of the live site]   (default: the local data folder)
"""
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RPCS = ["https://avalanche-mainnet.gateway.tenderly.co", "https://avalanche.api.onfinality.io/public/ext/bc/C/rpc", "https://api.avax.network/ext/bc/C/rpc"]
PRPC = "https://avalanche-p-chain-rpc.publicnode.com"
SAVAX, COMP, WAVAX = "0x2b2c81e08f1af8835a78bb2a90ae924ace0ea4be", "0x486af39519b4dc9a7fccd318217352830e8ad9b4", "0xb31f66aa3c1e785363f0875a1b74e27b85fd66c7"
OWNER = "P-avax19zfygxaf59stehzedhxjesads0p5jdvfeedal0"
UA = {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0 (compatible; verify/1.0)"}
# function selectors (first four bytes of the keccak hash of the signature)
SEL = {"totalPooledAvax()": "629e8056", "getPooledAvaxByShares(uint256)": "4a36d6c1", "getAllMarkets()": "b0772d0b", "oracle()": "7dc0d1d0", "getCash()": "3b1d21a2", "totalReserves()": "8f840ddd",
       "totalBorrowsCurrent()": "73acee98", "exchangeRateCurrent()": "bd6d894d", "totalSupply()": "18160ddd", "getUnderlyingPrice(address)": "fc57d4df", "balanceOf(address)": "70a08231"}


def ask(url, body=None, tries=6):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode() if body else None, UA), timeout=40) as r:
                return json.loads(r.read())
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1 + 2 * i + random.random())
    raise SystemExit(f"{url.split('?')[0]}: {last}")


def rpc(method, params, tries=12):
    last = None
    for i in range(tries):
        u = RPCS[(i + random.randrange(2)) % len(RPCS)]
        try:
            with urllib.request.urlopen(urllib.request.Request(u, json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(), UA), timeout=30) as r:
                j = json.loads(r.read())
            if j.get("result") is not None:
                return j["result"]
            last = j.get("error")
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(0.5 + 0.7 * i)
    raise SystemExit(f"{method}: {str(last)[:200]}")


def call(to, sig, *args, block):
    return rpc("eth_call", [{"to": to, "data": "0x" + SEL[sig] + "".join((f"{a:x}" if isinstance(a, int) else a[2:]).rjust(64, "0") for a in args)}, hex(block)])


def num(x):
    return int(x[2:66], 16)


def block_at(ts, hi, hi_ts):
    """Last block before ts, by interpolation on block timestamps."""
    t = lambda n: int(rpc("eth_getBlockByNumber", [hex(n), False])["timestamp"], 16)   # noqa: E731
    lo, lo_ts = hi - 4_000_000, None
    lo_ts = t(lo)
    while hi - lo > 1:
        mid = min(hi - 1, max(lo + 1, lo + int((ts - lo_ts) / max(1, hi_ts - lo_ts) * (hi - lo))))
        a = t(mid)
        if a < ts:
            lo, lo_ts = mid, a
            step = min(hi, lo + 64)
            if step < hi:
                b = t(step)
                if b >= ts:
                    hi, hi_ts = step, b
        else:
            hi, hi_ts = mid, a
            step = max(lo, hi - 64)
            if step > lo:
                b = t(step)
                if b < ts:
                    lo, lo_ts = step, b
    return lo


def lending(block):
    r = call(COMP, "getAllMarkets()", block=block)
    mk = ["0x" + r[2 + 64 * (2 + i) + 24:2 + 64 * (3 + i)] for i in range(int(r[66:130], 16))]
    oracle = "0x" + call(COMP, "oracle()", block=block)[26:66]

    def one(m):
        rate, sup, bor, px = (num(call(m, "exchangeRateCurrent()", block=block)), num(call(m, "totalSupply()", block=block)), num(call(m, "totalBorrowsCurrent()", block=block)),
                              num(call(oracle, "getUnderlyingPrice(address)", m, block=block)))
        return sup * rate / 1e18 * px / 1e36, bor * px / 1e36           # the oracle price carries 36 minus the token's decimals
    with ThreadPoolExecutor(3) as ex:
        v = list(ex.map(one, mk))
    return sum(x[0] for x in v), sum(x[1] for x in v)


def pchain():
    q = lambda p: ask(PRPC, {"jsonrpc": "2.0", "id": 1, "method": "platform.getCurrentValidators", "params": p})["result"]["validators"]   # noqa: E731
    vs = q({})
    ids = [v["nodeID"] for v in vs if int(v.get("delegatorCount") or 0)]
    with ThreadPoolExecutor(3) as ex:
        full = [x[0] for x in ex.map(lambda n: q({"nodeIDs": [n]}), ids)]
    ds = [d for v in full for d in v.get("delegators") or []]
    mine = sum(int(d["weight"]) for d in ds if OWNER in d["rewardOwner"]["addresses"])
    return mine / 1e9, sum(int(v.get("delegatorWeight") or 0) for v in vs) / 1e9


def llama(slug, kind, last):
    j = ask(f"https://api.llama.fi/summary/fees/{slug}" + (f"?dataType={kind}" if kind else ""))
    d1 = datetime.fromisoformat(last).replace(tzinfo=timezone.utc)
    lo, hi = (d1 - timedelta(days=29)).timestamp(), d1.timestamp()
    v = [x for t, x in j["totalDataChart"] if lo <= t <= hi]
    if len(v) != 30:
        raise SystemExit(f"DefiLlama {slug}: {len(v)} of 30 days")
    return sum(v)


def main():
    base = sys.argv[1].rstrip("/") + "/" if len(sys.argv) > 1 else None

    def data(n):
        if base:
            return ask(f"{base}data/{n}.json?t={int(time.time())}")
        with open(os.path.join(ROOT, "data", n + ".json"), encoding="utf-8") as f:
            return json.load(f)
    o, m, st = data("overview"), data("meta"), data("staking")
    k, b, day = o["kpis"], m["block"], m["last_complete_day"]
    end = int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()) + 86400
    t0, t1 = (int(rpc("eth_getBlockByNumber", [hex(x), False])["timestamp"], 16) for x in (b, b + 1))
    if not t0 < end <= t1:
        raise SystemExit(f"block {b} is not the last one of {day}")
    rate = lambda x: num(call(SAVAX, "getPooledAvaxByShares(uint256)", 10 ** 18, block=x)) / 1e18   # noqa: E731
    pooled, r = num(call(SAVAX, "totalPooledAvax()", block=b)) / 1e18, rate(b)
    held = num(call(SAVAX, "totalSupply()", block=b)) / 1e18
    dep, bor = lending(b)
    # 30-day yield from 31 fresh readings of the rate
    blocks, hi, hts = [b], b, t0
    for i in range(1, 31):
        n = block_at(end - 86400 * i, hi, hts)
        blocks.append(n)
        hi, hts = n, end - 86400 * i
    blocks.reverse()
    with ThreadPoolExecutor(3) as ex:
        rs = list(ex.map(rate, blocks))
    g = [y / x - 1 for x, y in zip(rs, rs[1:])]
    med = sorted(g)[len(g) // 2 - 1:len(g) // 2 + 1]
    keep = [x for x in g if x <= 3 * sum(med) / 2]
    prod = 1.0
    for x in keep:
        prod *= 1 + x
    y = (prod ** (365 / len(keep)) - 1) * 100
    px = ask(f"https://coins.llama.fi/prices/historical/{end}/avax:{WAVAX}?searchWidth=2h")["coins"][f"avax:{WAVAX}"]["price"]
    mine, alld = pchain()
    fs, fl, rs_, rl = llama("benqi-staked-avax", None, day), llama("benqi-lending", None, day), llama("benqi-staked-avax", "dailyRevenue", day), llama("benqi-lending", "dailyRevenue", day)
    c30 = next(c for c in o["changes"] if c["days"] == 30)
    rows = [("AVAX staked", k["staked"]["value"], pooled, 0.01), ("AVAX staked, supply times rate", k["staked"]["value"], held * r, 0.01), ("AVAX per sAVAX", k["rate"]["value"], r, 0.0001), ("Staking yield, 30-day window (%)", k["yield"]["value"], y, 0.1),
            ("Share of delegated AVAX (%), live", k["share"]["value"], mine / alld * 100, 2.0), ("Lending deposits (USD)", k["deposits"]["value"], dep, 0.05), ("Active loans (USD)", k["loans"]["value"], bor, 0.05),
            ("Fees, 30 days (USD)", k["fees"]["value"], fs + fl, 5.0), ("Revenue, 30 days (USD)", k["revenue"]["value"], rs_ + rl, 7.0),
            ("Value of the stake (USD)", c30["usd1"], pooled * px, 1.5), ("sAVAX supply", st["supply"][-1], held, 0.0001)]
    print(f"{base or 'local data'}, day {day}, block {b}\n{'Figure':42}{'page':>20}{'recomputed':>20}{'difference':>13}{'allowed':>10}")
    bad = 0
    for n, p, c, tol in rows:
        d = abs(p / c - 1) * 100
        bad += d > tol
        print(f"{n:42}{p:>20,.5f}{c:>20,.5f}{d:>12.4f}%{tol:>9}% {'OK' if d <= tol else 'MISMATCH'}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
