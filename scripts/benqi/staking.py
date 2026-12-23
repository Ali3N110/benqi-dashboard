"""sAVAX events: stakes, unstake requests, claims, lapsed requests, rewards, and the exact waits in the unstaking queue.

Two systems exist. Until 24 Nov 2026 a request moved sAVAX into the contract, became claimable after 15 days and lapsed after
2 more days. Since the upgrade a request burns the sAVAX at once, fixes its AVAX amount and joins a first-in first-out queue."""
import gzip
import os
from bisect import bisect_left, bisect_right
from collections import defaultdict

from . import config as K, series as S
from .evm import logs, topic, words
from .store import load, save

# code: (event, first block). Amounts are stored as exact integers in wei; addresses are not stored except for large events.
EV = {"S": ("Submitted(address,uint256,uint256)", K.SAVAX_FIRST_BLOCK),                 # avax, shares
      "U": ("UnlockRequested(address,uint256)", K.SAVAX_FIRST_BLOCK),                   # shares
      "R": ("Redeem(address,uint256,uint256,uint256)", K.SAVAX_FIRST_BLOCK),            # requested at, shares, avax
      "O": ("RedeemOverdueShares(address,uint256)", K.SAVAX_FIRST_BLOCK),               # shares
      "X": ("UnlockCancelled(address,uint256,uint256)", K.SAVAX_FIRST_BLOCK),           # requested at, shares
      "A": ("AccrueRewards(uint256,uint256)", K.SAVAX_FIRST_BLOCK),                     # to holders, to protocol
      "B": ("AccrueRewards(uint256)", K.SAVAX_FIRST_BLOCK),                             # to holders (before the protocol share existed)
      "W": ("Withdraw(address,uint256)", K.SAVAX_FIRST_BLOCK),                          # avax sent out for delegation
      "D": ("Deposit(address,uint256)", K.SAVAX_FIRST_BLOCK),                           # avax brought back
      "Q": ("WithdrawalRequested(address,uint256,uint256,uint256,uint256)", K.UPGRADE_BLOCK),   # started at, shares, avax, queue position end
      "C": ("WithdrawalRedeemed(address,uint256,uint256)", K.UPGRADE_BLOCK)}            # queue position end, avax
LIFE = K.OLD_COOLDOWN + 172800                                # old system: 15 days of waiting plus a 2-day claim window
BIG = 5000 * 10 ** 18                                         # single events of 5,000 or more keep their address and transaction


class Archive:
    def __init__(self, cache):
        self.dir = os.path.join(cache, "staking")
        os.makedirs(self.dir, exist_ok=True)
        self.cursor = load(os.path.join(self.dir, "cursor.json"), {})
        self.big = load(os.path.join(self.dir, "large_events.json"), [])
        self.rows, self.dirty = [], set()
        for fn in sorted(os.listdir(self.dir)):
            if fn.endswith((".csv", ".csv.gz")):
                with (gzip.open if fn.endswith(".gz") else open)(os.path.join(self.dir, fn), "rt", encoding="utf-8") as f:
                    for line in f:
                        p = line.rstrip("\n").split(",")
                        self.rows.append((int(p[1]), int(p[2]), int(p[3]), p[0], tuple(int(x) for x in p[4:])))

    def update(self, end, log=print):
        """Fetch new logs. Nothing is written until commit(), which runs only after the totals matched the contract."""
        self.end = end
        for code, (sig, first) in EV.items():
            frm, n = self.cursor.get(code, first - 1) + 1, 0
            if frm > end:
                continue
            for page in logs(K.SAVAX, frm, end, topic(sig)):
                for r in page:
                    w = words(r["data"])
                    if len(r["topics"]) > 2:                  # indexed queue position
                        w = [int(x, 16) for x in r["topics"][2:]] + w
                    self.rows.append((r["_k"][0], r["_k"][1], r["_ts"], code, tuple(w)))
                    self.dirty.add(S.utc_day(r["_ts"])[:7])
                    amount = {"S": lambda: w[0], "U": lambda: w[0], "R": lambda: w[2], "Q": lambda: w[2]}.get(code, lambda: 0)()
                    if amount >= BIG:
                        self.big.append({"type": code, "ts": r["_ts"], "amount": round(amount / 1e18, 4), "tx": r["transactionHash"],
                                         "address": "0x" + r["topics"][1][-40:].lower()})
                    n += 1
            if n:
                log(f"  sAVAX {sig.split('(')[0]}: {n} new events")
        self.rows.sort(key=lambda r: (r[0], r[1]))
        self.big.sort(key=lambda r: r["ts"])

    def commit(self):
        by = defaultdict(list)
        for r in self.rows:
            m = S.utc_day(r[2])[:7]
            if m in self.dirty:
                by[m].append(r)
        for m, rows in by.items():
            p, text = os.path.join(self.dir, m + ".csv"), "".join(",".join([r[3], str(r[0]), str(r[1]), str(r[2]), *map(str, r[4])]) + "\n" for r in rows)
            closed = m < S.utc_day(max(r[2] for r in self.rows))[:7]     # finished months are compressed; the current one stays plain for small diffs
            with open(p + ".tmp", "wb") as f:
                f.write(gzip.compress(text.encode(), 9, mtime=0) if closed else text.encode())
            os.replace(p + ".tmp", p + ".gz" if closed else p)
            if closed and os.path.exists(p):
                os.remove(p)
        save(os.path.join(self.dir, "large_events.json"), self.big, indent=0)
        save(os.path.join(self.dir, "cursor.json"), {c: self.end for c in EV})
        self.dirty.clear()

    def of(self, code, upto=None):
        return [r for r in self.rows if r[3] == code and (upto is None or r[0] <= upto)]


def totals(ar, block):
    """Shares and pooled AVAX rebuilt from events alone, plus what the upgrade removed (its burn has no event of its own)."""
    s = lambda c, i: sum(r[4][i] for r in ar.of(c, block))   # noqa: E731
    old = [r for r in ar.of("R", block) if r[0] < K.UPGRADE_BLOCK]
    return {"shares": s("S", 1) - sum(r[4][1] for r in old) - s("Q", 1),
            "pooled": s("S", 0) + s("A", 0) + s("B", 0) - sum(r[4][2] for r in old) - s("Q", 2)}


def live_requests(ar, points):
    """Old system: sAVAX inside requests that could still be claimed, at each (block, timestamp).

    A request made at time s is live from s until it is claimed or cancelled, or until s + 17 days, when it lapses and counts as staked again."""
    req = [(r[2], r[0], r[4][0]) for r in ar.of("U") if r[0] < K.UPGRADE_BLOCK]
    red = [(r[4][0], r[0], r[4][1]) for r in ar.of("R") + ar.of("X") if r[0] < K.UPGRADE_BLOCK]
    red.sort()
    rts, rts2 = [x[0] for x in req], [x[0] for x in red]
    out = []
    for b, t in points:
        if b >= K.UPGRADE_BLOCK:
            out.append(0)
            continue
        lo = t - LIFE
        a = sum(x[2] for x in req[bisect_left(rts, lo):bisect_right(rts, t)] if x[1] <= b)
        c = sum(x[2] for x in red[bisect_left(rts2, lo):bisect_right(rts2, t)] if x[1] <= b)
        out.append(a - c)
    return out


def funding(ar, balance0):
    """Queue funding boundary over time since the upgrade: [(ts, cumulative AVAX funded)], rebuilt from every AVAX movement of the contract.

    funded = claimed so far + min(contract balance, AVAX still owed). A request can be claimed once funded >= its end position."""
    bal, req, claimed = balance0["avax"], balance0["requested"], 0
    out = [(balance0["ts"], min(bal, req))]
    for b, _, ts, c, v in ar.rows:
        if b <= K.UPGRADE_BLOCK:
            continue
        if c == "S":
            bal += v[0]
        elif c in "AB":
            bal += v[0]
        elif c == "D":
            bal += v[0]
        elif c == "W":
            bal -= v[0]
        elif c == "Q":
            req += v[2]
        elif c == "C":
            bal -= v[1]
            claimed += v[1]
        else:
            continue
        out.append((ts, claimed + min(bal, req - claimed)))
    return out, {"avax": bal, "requested": req, "claimed": claimed}


def queue(ar, fund):
    """Every request since the upgrade: when it was made, its AVAX, when it could first be claimed and when it was claimed."""
    claimed_at = {r[4][0]: r[2] for r in ar.of("C") if r[4][0]}
    ts, lvl, top = [], [], 0
    for t, f in fund:
        if f > top:                                           # the boundary only matters when it reaches a new high
            top = f
            ts.append(t)
            lvl.append(f)
    out = []
    for r in ar.of("Q"):
        start, _, avax, end = r[4]
        i = bisect_left(lvl, end)
        funded = ts[i] if i < len(ts) else None
        out.append({"ts": start, "avax": avax / 1e18, "ready": None if funded is None else max(funded, start + K.NEW_COOLDOWN), "claimed": claimed_at.get(end)})
    return out


def wquantile(pairs, q):
    """Weighted quantile of [(value, weight)]."""
    pairs = sorted(pairs)
    tot, acc = sum(w for _, w in pairs), 0.0
    for v, w in pairs:
        acc += w
        if acc >= q * tot:
            return v
    return pairs[-1][0] if pairs else None
