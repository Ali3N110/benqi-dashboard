"""Core lending: every borrower, their collateral and health factor, liquidations, and concentration by market."""
import os
from collections import defaultdict

from . import config as K, series as S
from .evm import addr, enc, logs, multicall, pmap, topic, u, words
from .net import FetchError, http_json
from .store import load, save

BORROW = topic("Borrow(address,uint256,uint256,uint256)")
LIQUIDATE = topic("LiquidateBorrow(address,address,uint256,address,uint256)")
SHOCKS = (0, 5, 10, 20, 30)
BANDS = [(0, 1, "Below 1"), (1, 1.05, "1 to 1.05"), (1.05, 1.1, "1.05 to 1.1"), (1.1, 1.25, "1.1 to 1.25"), (1.25, 1.5, "1.25 to 1.5"),
         (1.5, 2, "1.5 to 2"), (2, 3, "2 to 3"), (3, float("inf"), "Above 3")]


# ---------------------------------------------------------------- borrowers
class Debtors:
    """Every address that ever borrowed, reduced to those that still owe something.

    Debt can only appear through a Borrow event, so (addresses owing before) + (borrowers since) is the full list of debtors."""

    def __init__(self, cache):
        self.path = os.path.join(cache, "lending", "debtors.json")
        j = load(self.path, {"cursor": {}, "debtors": {}})
        self.cursor, self.sets = j["cursor"], {k: set(v) for k, v in j["debtors"].items()}

    def update(self, core, end, log=print):
        self.end = end

        def one(m):
            a, n, new = m["address"], 0, set()
            frm = self.cursor.get(a, K.COMPTROLLER_FIRST_BLOCK - 1) + 1
            if frm <= end:
                for page in logs(a, frm, end, BORROW):
                    new |= {"0x" + r["data"][26:66].lower() for r in page}
                    n += len(page)
            return m, new, n
        for m, new, n in pmap(one, core, 3):
            self.sets.setdefault(m["address"], set()).update(new)
            if n > 5000:
                log(f"  {m['symbol']}: {n} borrow events, {len(new)} borrowers")

    def balances(self, core, block):
        """{market address: {user: debt in raw units}} at the block, with interest accrued."""
        parts = []
        for m in core:                                         # one market per request, so only that market has to be accrued
            x = sorted(self.sets.get(m["address"], ()))
            parts += [[(m["address"], a) for a in x[i:i + 800]] for i in range(0, len(x), 800)]
        out = defaultdict(dict)
        res = pmap(lambda p: multicall([(m, enc("borrowBalanceStored(address)", x)) for m, x in p], block, chunk=800, prefix=[(p[0][0], enc("accrueInterest()"))]), parts, 3)
        for p, r in zip(parts, res):
            for (m, x), v in zip(p, r):
                if v is None:
                    raise FetchError("a borrow balance could not be read")
                if u(v):
                    out[m][x] = u(v)
        return out

    def commit(self, core, debt):
        """Called only after the sum of all debts matched every market total."""
        self.sets = {m["address"]: set(debt.get(m["address"], ())) for m in core}
        self.cursor = {m["address"]: self.end for m in core}
        save(self.path, {"cursor": self.cursor, "debtors": {m: sorted(s) for m, s in self.sets.items()}})


def accounts(core, debt, block, prices, cf):
    """Position of every borrower: collateral counts only in markets the account entered, as the Comptroller does."""
    users = sorted({x for d in debt.values() for x in d})
    pre = [(m["address"], enc("accrueInterest()")) for m in core]
    idx = {m["address"]: i for i, m in enumerate(core)}
    per = 25

    def one(part):
        c = []
        for x in part:
            c += [(K.COMPTROLLER, enc("getAssetsIn(address)", x)), (K.COMPTROLLER, enc("getAccountLiquidity(address)", x))]
            c += [(m["address"], enc("getAccountSnapshot(address)", x)) for m in core]
        return multicall(c, block, chunk=len(c), prefix=pre)
    parts = [users[i:i + per] for i in range(0, len(users), per)]
    out, w = [], len(core) + 2
    for part, r in zip(parts, pmap(one, parts, 4)):
        for j, x in enumerate(part):
            v = r[j * w:(j + 1) * w]
            entered = {addr(v[0], 2 + i) for i in range(u(v[0], 1))}
            coll, owed, supplied = {}, {}, {}
            for m in core:
                s = v[2 + idx[m["address"]]]
                e, sym = 10 ** m["decimals"], m["symbol"]
                sup, bor = u(s, 1) * u(s, 3) / 1e18 / e, u(s, 2) / e
                if sup:
                    supplied[sym] = sup
                    if m["address"] in entered:
                        coll[sym] = sup
                if bor:
                    owed[sym] = bor
            out.append({"address": x, "coll": coll, "debt": owed, "supplied": supplied,
                        "liq": (u(v[1], 1) - u(v[1], 2)) / 1e18, "err": u(v[1], 0)})
    for a in out:
        a.update(health(a, prices, cf))
    return out


def health(a, prices, cf, shock=0.0):
    """Health factor = collateral value times collateral factor, divided by debt. AVAX and sAVAX prices fall together by `shock` percent."""
    k = {s: p * (1 - shock / 100) if s in ("AVAX", "sAVAX") else p for s, p in prices.items()}
    weighted = sum(q * k.get(s, 0) * cf.get(s, 0) for s, q in a["coll"].items())
    owed = sum(q * k.get(s, 0) for s, q in a["debt"].items())
    return {"coll_usd": sum(q * k.get(s, 0) for s, q in a["coll"].items()), "supplied_usd": sum(q * k.get(s, 0) for s, q in a["supplied"].items()),
            "weighted": weighted, "debt_usd": owed, "hf": weighted / owed if owed else None}


def bands(acc):
    out = []
    for lo, hi, name in BANDS:
        x = [a for a in acc if a["debt_usd"] >= 1 and lo <= a["hf"] < hi]
        out.append({"label": name, "debt": sum(a["debt_usd"] for a in x), "collateral": sum(a["coll_usd"] for a in x), "accounts": len(x)})
    return out


def stress(acc, prices, cf):
    """At each AVAX fall: accounts below health factor 1, their debt and their collateral at the lower price. No account reacts."""
    out = []
    for s in SHOCKS:
        h = [health(a, prices, cf, s) for a in acc]
        x = [y for y in h if y["debt_usd"] >= 1 and y["hf"] < 1]
        out.append({"shock": s, "accounts": len(x), "debt": sum(y["debt_usd"] for y in x), "collateral": sum(y["coll_usd"] for y in x),
                    "uncovered": sum(max(0.0, y["debt_usd"] - y["coll_usd"]) for y in x)})
    return out


# ---------------------------------------------------------------- liquidations
class Liquidations:
    """One row per LiquidateBorrow event: block, log, time, debt asset, collateral asset, debt repaid, USD, collateral USD, exact, tx, borrower.

    USD is the debt repaid at BENQI's own oracle price at the block before the liquidation (exact = 1). Small events, below $5,000 when
    older than a year and below $10 otherwise, use the oracle price at the end of their day (exact = 0), which spares thousands of requests."""

    def __init__(self, cache):
        self.dir = os.path.join(cache, "liquidations")
        os.makedirs(self.dir, exist_ok=True)
        self.cursor = load(os.path.join(self.dir, "cursor.json"), {})
        self.rows, self.dirty = [], set()
        for fn in sorted(os.listdir(self.dir)):
            if fn.endswith(".csv"):
                with open(os.path.join(self.dir, fn), encoding="utf-8") as f:
                    for line in f:
                        p = line.rstrip("\n").split(",")
                        self.rows.append([int(p[0]), int(p[1]), int(p[2]), p[3], p[4], float(p[5]), float(p[6]), float(p[7]), int(p[8]), p[9], p[10]])

    def write(self):
        for y in self.dirty:
            p = os.path.join(self.dir, y + ".csv")
            with open(p + ".tmp", "w", encoding="utf-8", newline="\n") as f:
                f.writelines(",".join(map(str, r)) + "\n" for r in self.rows if S.utc_day(r[2])[:4] == y)
            os.replace(p + ".tmp", p)
        self.dirty.clear()
        save(os.path.join(self.dir, "cursor.json"), self.cursor)

    def update(self, core, end, day_price, last_day, log=print, batch=300):
        """day_price(day, symbol) gives the end-of-day oracle price from the state archive."""
        by, year = {m["address"]: m for m in core}, S.add_days(last_day, -365)

        def fetch(m):
            frm = self.cursor.get(m["address"], K.COMPTROLLER_FIRST_BLOCK - 1) + 1
            return [(m, r) for page in logs(m["address"], frm, end, LIQUIDATE) for r in page] if frm <= end else []
        have = {(r[0], r[1]) for r in self.rows}
        new = [x for part in pmap(fetch, core, 2) for x in part if x[1]["_k"] not in have]
        new.sort(key=lambda x: x[1]["_k"])
        oracle = {"a": None}

        def value(x):
            m, r = x
            w, day = words(r["data"]), S.utc_day(r["_ts"])
            c, b = by["0x" + format(w[3], "040x")], r["_k"][0] - 1
            repay, px = w[2] / 10 ** m["decimals"], day_price(day, m["symbol"])
            row = [r["_k"][0], r["_k"][1], r["_ts"], m["symbol"], c["symbol"], float(f"{repay:.10g}")]
            tail = [r["transactionHash"], "0x" + format(w[1], "040x")]
            if px and repay * px < (5000 if day <= year else 10):
                return row + [round(repay * px, 4), 0.0, 0] + tail
            for _ in range(3):
                o = oracle["a"] or addr(multicall([(K.COMPTROLLER, enc("oracle()"))], b)[0])
                v = multicall([(K.COMPTROLLER, enc("oracle()")), (o, enc("getUnderlyingPrice(address)", m["address"])), (o, enc("getUnderlyingPrice(address)", c["address"])),
                               (c["address"], enc("exchangeRateStored()"))], b, prefix=[(c["address"], enc("accrueInterest()"))])
                oracle["a"] = addr(v[0])
                if o == addr(v[0]):
                    break
            else:
                raise FetchError("oracle address keeps changing")
            seized = w[4] * u(v[3]) / 1e18 / 10 ** c["decimals"]
            return row + [round(repay * (u(v[1]) or 0) / 10 ** (36 - m["decimals"]), 4), round(seized * (u(v[2]) or 0) / 10 ** (36 - c["decimals"]), 4), 1] + tail
        for i in range(0, len(new), batch):
            got = pmap(value, new[i:i + batch], 6)
            self.rows += got
            self.rows.sort(key=lambda r: (r[0], r[1]))
            self.dirty |= {S.utc_day(r[2])[:4] for r in got}
            self.write()                                      # the cursor stays put until all are priced; known rows are skipped on a rerun
            log(f"  liquidations: {min(i + batch, len(new))}/{len(new)} priced")
        self.cursor = {m["address"]: end for m in core}
        self.write()


# ---------------------------------------------------------------- suppliers
def suppliers(core, block, top=100):
    """Largest suppliers by market. Routescan's holder list gives the candidates; every balance is then read from the contract at the block."""
    out = {}
    for m in core:
        j = http_json(f"{K.ROUTESCAN}?module=token&action=tokenholderlist&contractaddress={m['address']}&page=1&offset={top}", kind="routescan", timeout=90)
        a = sorted({x["TokenHolderAddress"].lower() for x in j["result"]})
        if not a:
            raise FetchError(f"no holders returned for {m['qi']}")
        r = multicall([(m["address"], enc("balanceOf(address)", x)) for x in a] + [(m["address"], enc("totalSupply()"))], block)
        tot = u(r[-1])
        rows = sorted(((u(v), x) for x, v in zip(a, r)), reverse=True)
        out[m["symbol"]] = {"rows": [(x, v / tot) for v, x in rows[:10]] if tot else [], "sum": sum(v for v, _ in rows) / tot if tot else 0}
    return out


def top_share(values, n):
    v = sorted(values, reverse=True)
    t = sum(v)
    return sum(v[:n]) / t * 100 if t else None
