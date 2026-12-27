"""Fetch what is new, derive every published figure, check it, and publish only when every hard check passed.

Exit codes: 0 published or nothing new, 1 a source failed, 2 a check failed. On 1 and 2 the last good data stays in place."""
import json
import os
import shutil
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from statistics import median

from . import config as K, derive as X, findings as F, lending as L, other as O, series as S, staking as T, state as ST
from .evm import block_ts, enc, last_block_before, multicall, u
from .net import FetchError, stats
from .store import Daily, load, save
from .validate import Report

DATA, CACHE = K.DATA, K.CACHE
FILES = ("overview", "staking", "queue", "validators", "where", "peg", "lending", "lending_tokens", "risk", "liquidations", "concentration", "fees", "qi", "legacy")
STABLE = {"USDC", "USDT", "USDC.e", "USDT.e", "DAI.e", "AUSD", "BUSD.e", "EURC"}
GROUPS = [("savax", "sAVAX"), ("avax", "AVAX"), ("usdc", "USDC"), ("usdt", "USDT"), ("btcb", "BTC.b"), ("weth", "WETH.e")]
MIN_POOL = 25000                                              # AVAX of value a pool needs before its price is used
key = lambda s: s.lower().replace(".", "_")                   # noqa: E731


def log(*a):
    print(*a, flush=True)


def _iso(t):
    return t.isoformat(timespec="seconds").replace("+00:00", "Z")


def build(now=None):
    now = now or datetime.now(timezone.utc)
    lcd = S.last_complete_day(now)
    rep, out = Report(lcd), {}
    r6 = lambda v: X.r(v, 8)                                  # noqa: E731

    # ================================================================ fetch
    log(f"data through {lcd}")
    end = last_block_before(S.day_start_ts(S.add_days(lcd, 1)))
    reg = ST.registry(CACHE, end)
    core = reg["core"]
    sym = [m["symbol"] for m in core]
    st = ST.update(CACHE, core, lcd, log=log).rows
    days = S.day_range(K.START, lcd)
    rep.require("days", "Every UTC day since the start has one state row", all(d in st for d in days), f"missing={[d for d in days if d not in st][:5]}")
    rep.require("block", "The last block used is the final one before midnight UTC", st[lcd]["b"] == end and st[lcd]["t"] < S.day_start_ts(S.add_days(lcd, 1)), f"{st[lcd]['b']} vs {end}")
    ar = T.Archive(CACHE)
    ar.update(end, log=log)

    # ================================================================ sAVAX: supply, backing, like-for-like stake
    rate = {d: st[d]["s"][1] / st[d]["s"][0] for d in days}
    price = {d: st[d]["fx"] for d in days}
    m0 = multicall([(K.SAVAX, enc(f)) for f in ("totalShares()", "totalPooledAvax()", "outstandingWithdrawalAvax()")] + [("0xca11bde05977b3631167028862be2a173976ca11", enc("getEthBalance(address)", K.SAVAX))], K.UPGRADE_BLOCK)
    before = multicall([(K.SAVAX, enc("totalShares()")), (K.SAVAX, enc("totalPooledAvax()"))], K.UPGRADE_BLOCK - 1)
    up_ts = block_ts(K.UPGRADE_BLOCK)
    ev0 = T.totals(ar, K.UPGRADE_BLOCK - 1)
    rep.require("supply_before", "sAVAX supply before the upgrade equals mints minus burns, to the wei", ev0["shares"] == u(before[0]), f"events {ev0['shares']} contract {u(before[0])}")
    rep.reconcile("backing_before", "AVAX backing before the upgrade equals stakes plus rewards minus claims", ev0["pooled"] / 1e18, u(before[1]) / 1e18, tol_pct=0.0001)
    burn, reserve = u(before[0]) - u(m0[0]), u(m0[2])
    live0 = T.live_requests(ar, [(K.UPGRADE_BLOCK - 1, up_ts)])[0]
    rep.require("migration", "sAVAX burned by the upgrade equals the open unstake requests rebuilt from events, to the wei", burn == live0, f"burned {burn} rebuilt {live0}")
    ev = T.totals(ar, end)
    sh, pooled = st[lcd]["s"][0], st[lcd]["s"][1]
    rep.require("supply", f"sAVAX supply at the end of {lcd} equals mints minus burns, to the wei", ev["shares"] - burn == sh, f"events {ev['shares'] - burn} contract {sh}")
    rep.reconcile("backing", "AVAX backing sAVAX equals stakes plus rewards minus requests and claims", (ev["pooled"] - reserve) / 1e18, pooled / 1e18, tol_pct=0.0001)
    live = dict(zip(days, T.live_requests(ar, [(st[d]["b"], st[d]["t"]) for d in days])))
    held = min(days, key=lambda d: st[d]["s"][2] - live[d])
    rep.require("live_requests", "Open unstake requests never exceed the sAVAX held by the contract", all(live[d] >= 0 and live[d] <= st[d]["s"][2] * 1.0001 for d in days), f"tightest day {held}")
    active = {d: (st[d]["s"][0] - live[d]) / 1e18 for d in days}          # sAVAX that is staked and not on its way out
    stake = {d: active[d] * rate[d] for d in days}
    back = {d: st[d]["s"][1] / 1e18 for d in days}
    waiting = {d: live[d] / 1e18 * rate[d] if st[d]["s"][4] is None else st[d]["s"][4] / 1e18 for d in days}
    usd = {d: stake[d] * price[d] for d in days}
    ora = [(d, st[d]["p"]["sAVAX"] / st[d]["p"]["AVAX"], rate[d]) for d in days[-30:]]
    w = max(ora, key=lambda x: abs(x[1] / x[2] - 1))
    rep.reconcile("rate", "Redemption rate vs the sAVAX/AVAX ratio in BENQI's lending oracle, worst of the last 30 days", w[2], w[1], tol_pct=0.1)

    f = {k: defaultdict(float) for k in ("stakes", "requests", "claims", "rewards", "protocol")}
    nreq = defaultdict(int)
    for b, _, ts, c, v in ar.rows:
        d = S.utc_day(ts)
        if c == "S":
            f["stakes"][d] += v[0] / 1e18
        elif c == "R":
            f["claims"][d] += v[2] / 1e18
        elif c == "U" and b < K.UPGRADE_BLOCK and d in rate:
            f["requests"][d] += v[0] / 1e18 * rate[d]
            nreq[d] += 1
        elif c == "Q":
            f["requests"][d] += v[2] / 1e18
            nreq[d] += 1
        elif c in "AB":
            f["rewards"][d] += v[0] / 1e18
            f["protocol"][d] += v[1] / 1e18 if c == "A" else 0.0
    full = lambda m: {d: float(m.get(d, 0.0)) for d in days}  # noqa: E731
    f = {k: full(v) for k, v in f.items()}
    prev = {b: a for a, b in zip(days, days[1:])}
    net = {d: (active[d] - active[prev[d]]) * rate[d] for d in days[1:]}
    accr = {d: active[prev[d]] * (rate[d] - rate[prev[d]]) for d in days[1:]}
    lapsed = {d: net[d] - f["stakes"][d] + f["requests"][d] for d in days[1:]}       # old requests that were cancelled or expired and count as staked again
    late = [d for d in days[1:] if d > S.add_days(K.UPGRADE_DAY, 0)]
    if late:
        g = max(late, key=lambda d: abs(lapsed[d]))
        rep.require("flow_identity", "Since the new queue, stakes minus requests equals the change in sAVAX supply every day", abs(lapsed[g]) <= max(50.0, 0.002 * f["requests"][g]), f"largest gap {lapsed[g]:.2f} AVAX on {g}")
    y = {d: X.staking_yield(rate, d)[0] for d in days if d >= S.add_days(K.START, 60)}
    y_now, y_all, odd = X.staking_yield(rate, lcd)
    out["staking"] = X.cols({"staked": stake, "backing": back, "waiting": waiting, "supply": {d: st[d]["s"][0] / 1e18 for d in days}, "rate": rate, "price": price, "usd": usd,
                             "stakes": f["stakes"], "requests": {d: -v for d, v in f["requests"].items()}, "claims": f["claims"], "lapsed": lapsed, "net": net, "rewards": accr,
                             "yield": y}, days, 8)
    big = sorted((e for e in ar.big if e["ts"] >= S.day_start_ts(S.add_days(lcd, -364)) and e["type"] in ("S", "U", "R")), key=lambda e: -e["amount"] * (rate[S.utc_day(e["ts"])] if e["type"] == "U" else 1))
    names = {"S": "Stake", "U": "Unstake request", "R": "Claim"}
    top = []
    for t in "SUR":
        top += [{"kind": names[t], "ts": e["ts"], "avax": r6(e["amount"] * (rate[S.utc_day(e["ts"])] if t == "U" else 1)), "tx": e["tx"], "address": e["address"]} for e in big if e["type"] == t][:8]
    out["staking"]["top"] = sorted(top, key=lambda e: -e["avax"])

    # ================================================================ queue
    fund, bal = T.funding(ar, {"ts": up_ts, "avax": u(m0[3]) / 1, "requested": reserve})
    s = st[lcd]["s"]
    rep.reconcile("queue_owed", "AVAX owed to unstakers: rebuilt from events vs the contract", (bal["requested"] - bal["claimed"]) / 1e18, s[4] / 1e18, tol_pct=0.0001)
    rep.reconcile("queue_balance", "AVAX in the sAVAX contract: rebuilt from events vs the chain", bal["avax"] / 1e18, s[3] / 1e18, tol_pct=0.01)
    q = T.queue(ar, fund)
    end_ts = st[lcd]["t"]
    q2 = [x for x in q if S.utc_day(x["ts"]) > K.UPGRADE_DAY]
    ready = [x for x in q2 if x["ready"] and x["ready"] <= end_ts]
    cut = min([x["ts"] for x in q2 if not (x["ready"] and x["ready"] <= end_ts)] or [end_ts + 1])
    cohort = [x for x in ready if x["ts"] < cut]              # only requests older than the oldest open one, so slow ones are not left out
    old = [(r[2], r[4][0], r[4][2] / 1e18) for r in ar.of("R") if r[4][0] < up_ts and S.add_days(K.UPGRADE_DAY, -60) <= S.utc_day(r[2]) < K.UPGRADE_DAY]
    new_claim = [(x["claimed"], x["ts"], x["avax"]) for x in q2 if x["claimed"]]
    dd = lambda a, b: (a - b) / 86400                         # noqa: E731

    def waits(pairs):
        v = sorted(p[0] for p in pairs)
        n = len(v)
        return None if not n else {"n": n, "avax": r6(sum(p[1] for p in pairs)), "median": round(median(v), 2), "p90": round(v[min(n - 1, int(0.9 * n))], 2), "min": round(v[0], 2), "max": round(v[-1], 2),
                                   "avax_median": round(T.wquantile(pairs, 0.5), 2)}
    old_req = len([1 for r in ar.of("U") if S.add_days(K.UPGRADE_DAY, -77) <= S.utc_day(r[2]) < S.add_days(K.UPGRADE_DAY, -17)])
    old_red = len([1 for r in ar.of("R") if S.add_days(K.UPGRADE_DAY, -77) <= S.utc_day(r[4][0]) < S.add_days(K.UPGRADE_DAY, -17)])
    by_day = defaultdict(list)
    for x in ready:
        by_day[S.utc_day(x["ts"])].append((dd(x["ready"], x["ts"]), x["avax"]))
    asked = defaultdict(int)
    for x in q2:
        asked[S.utc_day(x["ts"])] += 1
    qd = [d for d in S.day_range(S.add_days(K.UPGRADE_DAY, 1), lcd)]
    done = {d: len(by_day[d]) == asked[d] and asked[d] > 0 for d in qd}   # a day is drawn only once every request made on it can be claimed
    out["queue"] = {"waiting": r6(waiting[lcd]), "funded": r6(min(s[3], s[4]) / 1e18), "open": sum(1 for x in q if x["claimed"] is None), "open_ready": sum(1 for x in q if x["claimed"] is None and x["ready"] and x["ready"] <= end_ts),
                    "before": {"claim": waits([(dd(a, b), c) for a, b, c in old]), "ready": 15.0, "from": S.add_days(K.UPGRADE_DAY, -60), "to": S.add_days(K.UPGRADE_DAY, -1), "requests": old_req, "claimed": old_red},
                    "after": {"claim": waits([(dd(a, b), c) for a, b, c in new_claim]), "ready": waits([(dd(x["ready"], x["ts"]), x["avax"]) for x in cohort]), "from": S.add_days(K.UPGRADE_DAY, 1), "to": lcd,
                              "requests": len(q2), "ready_n": len(ready), "claimed": len(new_claim), "open_avax": r6(sum(x["avax"] for x in q2 if not (x["ready"] and x["ready"] <= end_ts)))},
                    "daily": X.cols({"median": {d: median(p[0] for p in by_day[d]) if done[d] else None for d in qd}, "longest": {d: max(p[0] for p in by_day[d]) if done[d] else None for d in qd},
                                     "requests": {d: float(asked[d]) for d in qd}}, qd),
                    "requests": X.cols({"n": {d: float(nreq.get(d, 0)) for d in days}}, days)}
    if ready:
        rep.require("queue_order", "No request was claimed before it could be claimed", all(x["claimed"] is None or (x["ready"] and x["claimed"] >= x["ready"] - 5) for x in q2), "")

    # ================================================================ P-Chain
    log("P-Chain: delegations")
    pc = Daily(CACHE, "pchain")
    midnight = S.day_start_ts(S.add_days(lcd, 1))
    if lcd not in pc.rows or time.time() - midnight < 6 * 3600 or pc.rows[lcd]["t"] < midnight or "moving" not in pc.rows[lcd]:
        pc.put(lcd, O.settled_pchain(lcd))
    p = pc.rows[lcd]
    rep.reconcile("p_delegated", "All delegations summed one by one vs the validators' own totals (AVAX)", p["delegated"], p["header_delegated"], tol_pct=0.3)
    rep.reconcile("p_count", "Number of delegations summed one by one vs the validators' own totals", p["delegations"], p["header_delegations"], tol_pct=0.5)
    rep.reconcile("p_total", "Validator stake plus delegated stake vs platform.getTotalStake", p["self_stake"] + p["header_delegated"], p["total_stake"], tol_pct=0.3)
    known = O.located(p)
    rep.require("stake_wallet", "Sampled BENQI delegations all return their stake to the known wallet", p["stake_owners"] == [K.BENQI_P_STAKE], f"{p['stake_owners']}"[:200])
    rep.require("c_wallet", "AVAX left and entered the sAVAX contract only through the known wallet in the last days", set(p["c_wallets"]) <= {K.BENQI_C_WALLET}, f"{p['c_wallets']}"[:200], hard=False)
    rep.reconcile("backing_split", "AVAX behind sAVAX: delegated, plus validators BENQI funds, plus unstaked AVAX in its P-Chain wallet, plus AVAX moving between the chains, plus free AVAX in the contract, vs the contract's backing at the same time", known, p["backing"], tol_pct=1.0)
    hist = load(os.path.join(CACHE, "delegations_history.json"), {"rows": []})["rows"]
    hub = O.hub_delegated()
    pcs = {d: {"benqi": x["benqi"], "count": x["benqi_count"], "validators": x["benqi_validators"], "top10": X.gini_top([n["stake"] for n in x["nodes"]], 10), "all": x["delegated"]} for d, x in pc.rows.items()}
    for x in hist:
        if x["d"] not in pcs and x["d"] in hub:
            pcs[x["d"]] = {"benqi": x["benqi"], "count": x["count"], "validators": x["validators"], "top10": x["top10"], "all": hub[x["d"]]}
    pdays = S.day_range(min(pcs), lcd)
    rep.require("p_days", "The delegation series has no missing day", all(d in pcs for d in pdays), f"missing={[d for d in pdays if d not in pcs][:4]}")
    share_d = {d: v["benqi"] / v["all"] * 100 for d, v in pcs.items()}
    if lcd in hub:
        rep.reconcile("hub_delegated", "All delegated AVAX: P-Chain nodes vs the Avalanche Builder Hub (different time of day)", p["delegated"], hub[lcd], tol_pct=3.0, hard=False)
    nodes = p["nodes"]
    fee2 = sum(n["stake"] for n in nodes if n["fee"] > 2.0)
    started = [x for x in sorted({**{x["d"]: x for x in hist}, **{d: {"d": d, **x} for d, x in pc.rows.items()}}.values(), key=lambda x: x["d"]) if x["d"] > "2026-10-11" and x.get("started")]
    started = started if len(started) >= 14 else []            # a few days of new delegations say little: single large ones dominate
    out["validators"] = {"as_of": p["t"], "nodes": [{k: n[k] for k in ("node", "stake", "count", "self", "fee", "uptime")} for n in nodes],
                         "delegated": r6(p["benqi"]), "delegations": p["benqi_count"], "validators": p["benqi_validators"], "network_validators": p["validators"],
                         "share_total": p["benqi"] / p["total_stake"] * 100, "share_total_all": (p["benqi"] + p["funded"]) / p["total_stake"] * 100, "share_delegated": p["benqi"] / p["delegated"] * 100,
                         "share_count": p["benqi_count"] / p["delegations"] * 100, "total_stake": r6(p["total_stake"]), "network_delegated": r6(p["delegated"]), "network_delegations": p["delegations"],
                         "top": {str(k): X.gini_top([n["stake"] for n in nodes], k) for k in (1, 5, 10, 20)},
                         "split": [["Delegated to validators", r6(p["benqi"])], ["Validators whose rewards go to BENQI's address", r6(p["funded"])], ["Waiting in BENQI's P-Chain wallet", r6(p["idle"])], ["Moving between the P-Chain and the contract", round(p["moving"], 2)], ["Free AVAX in the sAVAX contract", round(p["free"], 2)], ["Not located", r6(p["backing"] - known)]],
                         "funded_validators": p["funded_validators"], "funded_max": r6(p["funded_max"]), "backing": r6(p["backing"]),
                         "pools": {"over2_now": fee2 / p["benqi"] * 100, "over2_started": None if not started else sum(x["started_over2"] for x in started) / sum(x["started"] for x in started) * 100,
                                   "started": None if not started else r6(sum(x["started"] for x in started)), "from": started[0]["d"] if started else None, "to": started[-1]["d"] if started else None, "target_miles": 35.0},
                         "history": X.cols({"benqi": {d: v["benqi"] for d, v in pcs.items()}, "share": share_d, "validators": {d: float(v["validators"]) for d, v in pcs.items()}, "top10": {d: v["top10"] for d, v in pcs.items()}}, pdays)}

    # ================================================================ where sAVAX lives, and its market price
    log("sAVAX holders and pools")
    supply = sh / 1e18
    pool8 = {a[:8]: a for a in ST.POOLS}
    hd = O.holders(CACHE, end, supply, ST.POOLS)
    rep.require("holders", "The groups of sAVAX holders add up to the supply and none is negative", abs(sum(hd["groups"].values()) - supply) < 1 and min(hd["groups"].values()) >= -1, "")
    h = {d: st[d]["h"] for d in days}
    pools = {d: sum(v[0] for v in st[d]["x"].values()) for d in days}
    wh = {"benqi": {d: h[d][0] for d in days}, "aave3": {d: h[d][1] for d in days}, "aave4": {d: h[d][2] for d in days}, "pools": pools}
    wh["rest"] = {d: st[d]["s"][0] / 1e18 - sum(wh[k][d] for k in ("benqi", "aave3", "aave4", "pools")) for d in days}
    wh["supply"] = {d: st[d]["s"][0] / 1e18 for d in days}
    out["where"] = {**X.cols(wh, days), "groups": [[k, r6(v), v / supply * 100] for k, v in sorted(hd["groups"].items(), key=lambda x: -x[1])],
                    "rows": [{"address": x["address"], "amount": r6(x["amount"]), "kind": x["kind"], "name": x["name"]} for x in hd["rows"][:20]]}
    pg = {d: X.deepest_pool(st[d]["x"], MIN_POOL) for d in days}
    prem = {d: (v[1] / rate[d] - 1) * 100 for d, v in pg.items() if v}
    out["peg"] = {**X.cols({"market": {d: v[1] for d, v in pg.items() if v}, "rate": rate, "gap": prem}, days, 9), "pool": ST.POOLS[pool8[pg[lcd][0]]][0] if pg[lcd] else None, "value": r6(pg[lcd][2]) if pg[lcd] else None,
                  "pools": [{"name": ST.POOLS[pool8[k]][0], "address": pool8[k], "savax": r6(v[0]), "avax": r6(v[1]), "price": v[2], "gap": (v[2] / rate[lcd] - 1) * 100, "used": bool(pg[lcd]) and k == pg[lcd][0]} for k, v in sorted(st[lcd]["x"].items(), key=lambda x: -(x[1][0] * x[1][2] + x[1][1]))]}
    try:
        dx = O.dexscreener()
        rep.reconcile("peg_dex", f"sAVAX market price: pool state at the end of {lcd} vs DexScreener now", pg[lcd][1], dx["price"], tol_pct=1.0, hard=False)
    except (FetchError, KeyError, TypeError) as e:
        rep.skipped("peg_dex", "sAVAX market price vs DexScreener", str(e)[:80])

    # ================================================================ lending
    log("lending: borrowers")
    m, px = {d: st[d]["m"] for d in days}, {d: st[d]["p"] for d in days}
    I = {k: i for i, k in enumerate(ST.MK_FIELDS)}
    g = lambda d, a, k: m[d][a][I[k]] if a in m[d] else 0.0   # noqa: E731
    dep_u = {a: {d: g(d, a, "deposits") * px[d].get(a, 0.0) for d in days} for a in sym}
    bor_u = {a: {d: g(d, a, "borrows") * px[d].get(a, 0.0) for d in days} for a in sym}
    dep, bor = {d: sum(dep_u[a][d] for a in sym) for d in days}, {d: sum(bor_u[a][d] for a in sym) for d in days}
    cash = {d: sum(g(d, a, "cash") * px[d].get(a, 0.0) for a in sym) for d in days}
    gap = max(((abs(g(d, a, "cash") + g(d, a, "borrows") - g(d, a, "reserves") - g(d, a, "deposits")) * px[d].get(a, 0), a, d) for d in days for a in m[d]))
    rep.require("market_identity", "Deposits equal cash plus loans minus reserves in every market on every day (tolerance $100)", gap[0] < 100, f"largest gap ${gap[0]:.2f}, {gap[1]} {gap[2]}")
    miss = [(a, d) for d in days for a in m[d] if g(d, a, "deposits") > 0 and not px[d].get(a)]
    rep.require("prices", "Every market with deposits has an oracle price on every day", not miss, f"{len(miss)} missing, first {miss[:3]}")
    db = L.Debtors(CACHE)
    db.update(core, end, log=log)
    debt = db.balances(core, end)
    worst = (0, "")
    for x in core:
        t, tot = sum(debt.get(x["address"], {}).values()) / 10 ** x["decimals"], g(lcd, x["symbol"], "borrows")
        d_ = abs(t - tot) * px[lcd].get(x["symbol"], 0)
        rep.reconcile(f"debt_{key(x['symbol'])}", f"{x['symbol']} loans: sum over every borrower vs the market total", t, tot, tol_pct=0.1 if tot * px[lcd].get(x["symbol"], 0) > 1000 else 5.0) if tot else None
        worst = max(worst, (d_, x["symbol"]))
    prices, cf = px[lcd], {a: g(lcd, a, "cf") for a in sym}
    owes = defaultdict(float)
    for x in core:
        for a, v in debt.get(x["address"], {}).items():
            owes[a] += v / 10 ** x["decimals"] * prices.get(x["symbol"], 0.0)
    small = [v for v in owes.values() if v < 1]                # leftovers after a repayment; counted in the totals, not read one by one
    acc = L.accounts(core, {m_: {a: v for a, v in d_.items() if owes[a] >= 1} for m_, d_ in debt.items()}, end, prices, cf)
    bad = [(a["address"][:8], a["weighted"] - a["debt_usd"], a["liq"]) for a in acc if a["err"] == 0 and abs(a["weighted"] - a["debt_usd"] - a["liq"]) > max(1.0, 0.001 * a["debt_usd"])]
    rep.require("health", "Health of every borrower that owes at least $1: own calculation vs the Comptroller's getAccountLiquidity", not bad and all(a["err"] == 0 for a in acc), f"{len(acc)} accounts, {len(bad)} differ, first {bad[:2]}")
    rep.reconcile("debt_total", "All loans: sum over accounts vs sum over markets (USD)", sum(a["debt_usd"] for a in acc) + sum(small), bor[lcd], tol_pct=0.1)
    flags, close, incentive = O.core_flags(reg, end)
    table = []
    for x in core:
        a = x["symbol"]
        table.append({"asset": a, "address": x["address"], "deposits": r6(g(lcd, a, "deposits")), "deposits_usd": r6(dep_u[a][lcd]), "borrows": r6(g(lcd, a, "borrows")), "borrows_usd": r6(bor_u[a][lcd]),
                      "cash": r6(g(lcd, a, "cash")), "cash_usd": r6(g(lcd, a, "cash") * prices.get(a, 0)), "util": g(lcd, a, "borrows") / (g(lcd, a, "cash") + g(lcd, a, "borrows") - g(lcd, a, "reserves")) * 100 if g(lcd, a, "borrows") else 0.0,
                      "supply_apy": X.apy(g(lcd, a, "supply_rate")), "borrow_apy": X.apy(g(lcd, a, "borrow_rate")), "cf": cf[a] * 100, "mint_paused": flags[a]["mint_paused"], "borrow_paused": flags[a]["borrow_paused"], "borrow_cap": r6(flags[a]["borrow_cap"])})
    main = [a for _, a in GROUPS]
    grp = {}
    for side, src in (("dep", dep_u), ("bor", bor_u)):
        for k, a in GROUPS:
            grp[f"{side}_{k}"] = src[a]
        grp[f"{side}_other"] = {d: sum(src[a][d] for a in sym if a not in main) for d in days}
    px0 = {a: prices.get(a, 0.0) for a in sym}
    dep_c = {d: sum(g(d, a, "deposits") * px0[a] for a in sym) for d in days}
    bor_c = {d: sum(g(d, a, "borrows") * px0[a] for a in sym) for d in days}
    out["lending"] = {**X.cols({"deposits": dep, "loans": bor, "cash": cash, "deposits_const": dep_c, "loans_const": bor_c, "util": {d: bor[d] / dep[d] * 100 for d in days}, **grp}, days), "table": table,
                      "close_factor": close * 100, "incentive": (incentive - 1) * 100}
    out["lending_tokens"] = {"options": [{"id": key(a), "label": a} for a in sorted(sym, key=lambda a: -dep_u[a][lcd])]}
    for a in sym:
        ds = [d for d in days if a in m[d]]
        out["lending_tokens"][key(a)] = X.cols({"deposits": {d: g(d, a, "deposits") for d in ds}, "loans": {d: g(d, a, "borrows") for d in ds}}, S.day_range(ds[0], lcd), 6)

    # ================================================================ risk
    dust = [a for a in acc if a["debt_usd"] >= 1]
    under = [a for a in dust if a["coll_usd"] < a["debt_usd"]]
    tight = [a for a in dust if a["hf"] < 1]
    stress = L.stress(acc, prices, cf)
    rd = Daily(CACHE, "risk")
    rd.put(lcd, {"stress": [[x["shock"], x["accounts"], r6(x["debt"]), r6(x["collateral"])] for x in stress], "bad_debt": r6(sum(a["debt_usd"] - a["coll_usd"] for a in under)), "borrowers": len(dust)})
    out["risk"] = {"as_of": lcd, "bands": [{**x, "debt": r6(x["debt"]), "collateral": r6(x["collateral"])} for x in L.bands(acc)], "stress": [{k: (r6(v) if isinstance(v, float) else v) for k, v in x.items()} for x in stress],
                   "borrowers": len(dust), "small": len(small), "small_debt": r6(sum(small)), "debt": r6(sum(a["debt_usd"] for a in acc)), "collateral": r6(sum(a["coll_usd"] for a in dust)),
                   "bad_debt": r6(sum(a["debt_usd"] - a["coll_usd"] for a in under)), "bad_accounts": len(under), "below_one": len(tight), "below_one_debt": r6(sum(a["debt_usd"] for a in tight)),
                   "avax_collateral": sum(a["coll"].get(s_, 0) * prices[s_] for a in dust for s_ in ("AVAX", "sAVAX")) / max(1, sum(a["coll_usd"] for a in dust)) * 100, "archive_from": min(rd.rows)}

    # ================================================================ liquidations
    log("liquidations")
    lq = L.Liquidations(CACHE)
    lq.update(core, end, lambda d, a: px.get(d, {}).get(a), lcd, log=log)
    ld, ln = defaultdict(float), defaultdict(int)
    for r in lq.rows:
        d = S.utc_day(r[2])
        ld[d] += r[6]
        ln[d] += 1

    def since(n):
        return [r for r in lq.rows if n is None or S.utc_day(r[2]) > S.add_days(lcd, -n)]

    def pairs(n):
        z = defaultdict(lambda: [0.0, 0])
        for r in since(n):
            z[r[4], r[3]][0] += r[6]
            z[r[4], r[3]][1] += 1
        return [{"collateral": k[0], "debt": k[1], "usd": r6(v[0]), "count": v[1]} for k, v in sorted(z.items(), key=lambda x: -x[1][0])[:8]]
    out["liquidations"] = {**X.cols({"usd": full(ld), "count": full(ln)}, days), "pairs": {"365": pairs(365), "all": pairs(None)},
                           "sums": {str(n or "all"): [r6(sum(r[6] for r in since(n))), len(since(n)), len({r[10] for r in since(n)})] for n in (30, 365, None)}, "first": S.utc_day(lq.rows[0][2]) if lq.rows else None,
                           "top": [{"ts": r[2], "debt": r[3], "collateral": r[4], "usd": r6(r[6]), "seized_usd": r6(r[7]) or None, "tx": r[9]} for r in sorted(since(365), key=lambda r: -r[6])[:10]]}
    bonus = [r[7] / r[6] for r in since(365) if r[6] > 1000 and r[8]]
    rep.require("liq_bonus", "Collateral seized in the last year is worth 5% to 16% more than the debt repaid (liquidations above $1,000, at least 90% of them)", not bonus or sum(1.05 <= x <= 1.16 for x in bonus) >= 0.9 * len(bonus), f"{len(bonus)} checked")

    # ================================================================ concentration
    log("concentration")
    sup = L.suppliers(core, end)
    con = []
    for x in core:
        a = x["symbol"]
        if dep_u[a][lcd] < 1000:
            continue
        b_ = [v / 10 ** x["decimals"] for v in debt.get(x["address"], {}).values()]
        rows = sup[a]["rows"]
        con.append({"asset": a, "deposits_usd": r6(dep_u[a][lcd]), "borrows_usd": r6(bor_u[a][lcd]), "supply": [sum(v for _, v in rows[:k]) * 100 for k in (1, 5, 10)],
                    "borrow": [L.top_share(b_, k) for k in (1, 5, 10)] if sum(b_) * prices.get(a, 0) >= 100 else None, "borrowers": sum(1 for v in b_ if v * prices.get(a, 0) >= 1), "top_supplier": rows[0][0] if rows else None})
    rep.require("supplier_shares", "Listed suppliers never hold more than the market's supply", all(v["sum"] <= 1.000001 for v in sup.values()), "")
    tops, topd = sorted(acc, key=lambda a: -a["debt_usd"])[:10], sum(a["debt_usd"] for a in acc)
    out["concentration"] = {"as_of": lcd, "rows": sorted(con, key=lambda r: -r["deposits_usd"]), "loans": [L.top_share([a["debt_usd"] for a in acc], k) for k in (1, 5, 10)],
                            "borrowers": [{"address": a["address"], "debt": r6(a["debt_usd"]), "share": a["debt_usd"] / topd * 100, "collateral": r6(a["coll_usd"]), "hf": round(a["hf"], 3), "assets": sorted(a["debt"], key=lambda k: -a["debt"][k] * prices.get(k, 0))[:3], "against": sorted(a["coll"], key=lambda k: -a["coll"][k] * prices.get(k, 0))[:3]} for a in tops]}

    # ================================================================ fees
    log("fees and DefiLlama")
    sf = {d: (f["rewards"][d] + f["protocol"][d]) * price[d] for d in days}
    sr = {d: f["protocol"][d] * price[d] for d in days}
    lf, lr = {}, {}
    for d in days[1:]:
        a = b = 0.0
        for k in m[d]:
            if k in m[prev[d]]:
                i = X.interest(g(prev[d], k, "borrows"), g(prev[d], k, "index"), g(d, k, "borrows"), g(d, k, "index")) * px[d].get(k, 0.0)
                a += i
                b += i * g(d, k, "rf")
        lf[d], lr[d] = a, b
    fees, rev = {d: sf[d] + lf[d] for d in lf}, {d: sr[d] + lr[d] for d in lr}
    ev_from = S.utc_day(min(r[2] for r in ar.rows if r[3] in "AB"))
    out["fees"] = {"daily": X.cols({"staking": sf, "lending": lf, "total": fees, "staking_rev": sr, "lending_rev": lr, "revenue": rev}, days), "monthly": {}, "staking_from": ev_from}
    mm = {k: X.monthly({d: v[d] for d in lf}, lcd) for k, v in (("staking", sf), ("lending", lf), ("total", fees), ("staking_rev", sr), ("lending_rev", lr), ("revenue", rev))}
    out["fees"]["monthly"] = {"dates": [x + "-01" for x in mm["total"]], **{k: [r6(v[x]) for x in mm["total"]] for k, v in mm.items()}}
    w30, w60 = S.day_range(S.add_days(lcd, -29), lcd), S.day_range(S.add_days(lcd, -59), lcd)
    tot = lambda s_, w_: sum(s_[d] for d in w_) if all(s_.get(d) is not None for d in w_) else None   # noqa: E731
    try:
        ls, ll = O.llama_fees("benqi-staked-avax"), O.llama_fees("benqi-lending")
        lsr, llr = O.llama_fees("benqi-staked-avax", "dailyRevenue"), O.llama_fees("benqi-lending", "dailyRevenue")
        rep.reconcile("fees_staking", "Staking fees, last 30 days: reward events vs DefiLlama (USD)", tot(sf, w30), tot(ls, w30), tol_pct=5.0)
        rep.reconcile("fees_lending", "Lending fees, last 30 days: borrow index growth vs DefiLlama (USD)", tot(lf, w30), tot(ll, w30), tol_pct=10.0)
        rep.reconcile("rev_staking", "Staking revenue, last 30 days: reward events vs DefiLlama (USD)", tot(sr, w30), tot(lsr, w30), tol_pct=5.0)
        rep.reconcile("rev_lending", "Lending revenue, last 30 days: reserve share of interest vs DefiLlama (USD)", tot(lr, w30), tot(llr, w30), tol_pct=10.0)
    except FetchError as e:
        rep.skipped("fees_llama", "Fees vs DefiLlama", str(e)[:80])
    iso = O.isolated(reg, end)
    iso_cash = sum(x["cash"] * (x["price"] or 0) for x in iso)
    overlap = {d: h[d][0] * px[d].get("sAVAX", 0.0) for d in days}
    pool_usd = {d: back[d] * price[d] for d in days}
    tvl_dup, tvl = {d: pool_usd[d] + cash[d] for d in days}, {d: pool_usd[d] + cash[d] - overlap[d] for d in days}
    try:
        a, b, c = O.llama_tvl("benqi-staked-avax"), O.llama_tvl("benqi-lending"), O.llama_tvl("benqi")
        l30 = [d for d in w30 if d in a["tvl"]]
        rep.compare_series("tvl_staking", "Staking TVL: backing times price vs DefiLlama, last 30 days", pool_usd, a["tvl"], l30, tol_pct=4.0)
        rep.reconcile("tvl_lending", f"Lending TVL (cash, core plus isolated) at the end of {l30[-1]} vs DefiLlama", cash[l30[-1]] + iso_cash, b["tvl"][l30[-1]], tol_pct=5.0)
        rep.reconcile("loans_llama", f"Active loans at the end of {l30[-1]} vs DefiLlama", bor[l30[-1]] + sum(x["borrows"] * (x["price"] or 0) for x in iso), b["borrowed"][l30[-1]], tol_pct=5.0)
        rep.reconcile("tvl_total", f"Combined TVL without double counting at the end of {l30[-1]} vs DefiLlama", tvl[l30[-1]] + iso_cash, c["tvl"][l30[-1]], tol_pct=5.0)
        llama = {"day": l30[-1], "tvl": r6(c["tvl"][l30[-1]])}
    except (FetchError, KeyError, IndexError) as e:
        rep.skipped("tvl_llama", "TVL vs DefiLlama", str(e)[:80])
        llama = None
    try:
        lp = O.llama_price([K.WAVAX], S.day_start_ts(S.add_days(lcd, 1)))
        rep.reconcile("avax_price", "AVAX price: Chainlink feed on chain vs DefiLlama at the same time", price[lcd], lp[K.WAVAX], tol_pct=1.5)
    except (FetchError, KeyError) as e:
        rep.skipped("avax_price", "AVAX price vs DefiLlama", str(e)[:80])

    # ================================================================ QI, Ignite, legacy
    log("QI, Ignite, isolated markets")
    qi = {d: st[d]["q"][0] or 0.0 for d in days}
    mi = O.miles(end, qi[lcd])
    rep.require("qi_stakers", "QI staked, summed over every staker, is covered by the contract's QI balance", mi["staked"] <= qi[lcd] * 1.000001 and mi["staked"] >= qi[lcd] * 0.98, f"stakers {mi['staked']:.0f}, contract {qi[lcd]:.0f}")
    ig = O.ignite(CACHE, end, end)
    im, itok = defaultdict(int), defaultdict(float)
    for e in ig["events"]:
        im[S.utc_day(e["ts"])[:7]] += 1
        itok["AVAX" if e["avax"] else e["token"]] += e["avax"] if e["avax"] else int(e["token_amount"])
    fee_txt = []
    for t, v in itok.items():
        if t == "AVAX":
            fee_txt.append(["AVAX", r6(v)])
        elif t != K.ZERO and v:
            fee_txt.append([{K.QI: "QI", "0xb97ef9ef8734c71904d8002f8b6bc66dd9c48a6e": "USDC"}.get(t, t), r6(v / (1e6 if t == "0xb97ef9ef8734c71904d8002f8b6bc66dd9c48a6e" else 1e18))])
    out["qi"] = {**X.cols({"staked": {d: v for d, v in qi.items()}, "share": {d: qi[d] / st[d]["q"][2] * 100 for d in days}, "price": {d: px[d].get("QI") for d in days}}, days), "supply": st[lcd]["q"][2],
                 "stakers": mi["stakers"], "staked_now": r6(qi[lcd]), "miles": r6(mi["miles"]), "qi_top": mi["qi_top"], "miles_top": mi["miles_top"], "top": [{"address": x["address"], "qi": r6(x["qi"]), "miles": r6(x["miles"])} for x in mi["top"]],
                 "ignite": {"open": ig["open"], "subsidised": ig["subsidised"], "months": dict(sorted(im.items())[-12:]), "total": len(ig["events"]), "paid": sum(1 for e in ig["events"] if e["avax"] or int(e["token_amount"])), "fees": fee_txt,
                            "from": S.utc_day(ig["events"][0]["ts"]) if ig["events"] else None, "funded_validators": p["funded_validators"], "funded": r6(p["funded"]), "funded_max": r6(p["funded_max"])}}
    old_core = [t for t in table if t["mint_paused"] or t["borrow_paused"] or t["cf"] == 0]
    out["legacy"] = {"as_of": lcd, "core": [{k: t[k] for k in ("asset", "address", "deposits_usd", "borrows_usd", "cash_usd", "cf", "mint_paused", "borrow_paused")} for t in old_core],
                     "isolated": [{"asset": x["symbol"], "address": x["address"], "deposits_usd": r6(x["deposits"] * (x["price"] or 0)), "borrows_usd": r6(x["borrows"] * (x["price"] or 0)), "cash_usd": r6(x["cash"] * (x["price"] or 0)), "cf": x["cf"] * 100, "mint_paused": x["mint_paused"], "borrow_paused": x["borrow_paused"], "priced": x["price"] is not None} for x in iso]}

    # ================================================================ overview
    def kpi(s_, pts=False):
        o = {"value": r6(s_.get(lcd)), "points": pts}
        for n in (7, 30):
            b_ = s_.get(S.add_days(lcd, -n))
            o[f"d{n}"] = None if b_ is None or s_.get(lcd) is None else round(s_[lcd] - b_, 4) if pts else round(S.pct_change(s_[lcd], b_), 3)
        return o
    dl = days[1:]
    f30, r30 = X.rolling_sum(fees, dl, 30), X.rolling_sum(rev, dl, 30)
    kp = {"staked": kpi(stake), "rate": kpi(rate), "yield": kpi(y, True), "share": kpi(share_d, True), "deposits": kpi(dep), "loans": kpi(bor), "fees": kpi(f30), "revenue": kpi(r30)}
    ch = []
    for n in (7, 30, 90, 365):
        a = S.add_days(lcd, -n)
        dc = X.decompose([(active[d], rate[d], price[d]) for d in S.day_range(a, lcd)])
        rep.reconcile(f"split_{n}", f"Price, flows and rewards add up to the {n}-day change in USD", usd[a] + dc["price"] + dc["flows"] + dc["rewards"], usd[lcd], tol_pct=0.0001)
        ch.append({"days": n, "from": a, "usd0": r6(usd[a]), "usd1": r6(usd[lcd]), "avax0": r6(stake[a]), "avax1": r6(stake[lcd]), **{k: r6(v) for k, v in dc.items()}, "px0": price[a], "px1": price[lcd],
                   "dep_const": r6(dep_c[lcd] / dep_c[a] * 100 - 100), "loans_const": r6(bor_c[lcd] / bor_c[a] * 100 - 100), "dep_usd": r6(dep[lcd] / dep[a] * 100 - 100)})
    ctx = {"changes": ch, "share_d": p["benqi"] / p["delegated"] * 100, "share_t": p["benqi"] / p["total_stake"] * 100, "validators": p["benqi_validators"], "queue": out["queue"], "yield": y_now, "yield_all": y_all, "odd": odd,
           "lend_share": h[lcd][0] / supply * 100, "top10": out["validators"]["top"]["10"], "stress": stress, "debt": bor[lcd], "top_loan": out["concentration"]["loans"][0], "day": lcd, "fees30": f30[lcd], "fees30_prev": f30.get(S.add_days(lcd, -30)), "rev30": r30[lcd], "peg": prem.get(lcd), "aave": (h[lcd][1] + h[lcd][2]) / supply * 100,
           "peak": max(days, key=lambda d: stake[d]), "peak_v": max(stake.values()), "stake": stake[lcd]}
    v, sent = F.answer(ctx)
    out["overview"] = {"verdict": v, "sentence": sent, "findings": F.build(ctx), "kpis": kp, "changes": ch, "backing": r6(back[lcd]), "yield_all": y_all, "yield_odd": odd,
                       "tvl": {"staking": r6(pool_usd[lcd]), "lending": r6(cash[lcd]), "overlap": r6(overlap[lcd]), "with": r6(tvl_dup[lcd]), "without": r6(tvl[lcd]), "llama": llama, "isolated": r6(iso_cash)},
                       "share_total": p["benqi"] / p["total_stake"] * 100, "pchain_time": p["t"], "history_from": pdays[0],
                       "events": [{"date": "2026-05-04", "name": "Isolated markets paused"}, {"date": "2026-09-22", "name": "Helicon"}, {"date": "2026-10-11", "name": "65/35 pools"}, {"date": K.UPGRADE_DAY, "name": "New queue"}]}

    # ================================================================ sanity on every main series
    for cid, s_ in (("staked", stake), ("supply", wh["supply"]), ("price", price), ("deposits", dep), ("loans", bor), ("fees", {d: v_ for d, v_ in fees.items() if d > S.add_days(lcd, -365)})):
        rep.sanity_nonneg(cid, s_)
        rep.flag_jumps(cid, s_) if cid != "fees" else None
    rep.require("fresh", "The data ends yesterday (UTC)", lcd == S.last_complete_day(now), lcd)
    out["meta"] = {"generated_at": _iso(now), "last_complete_day": lcd, "start": K.START, "block": end, "borrowers": len(acc), "events": len(ar.rows), "liquidations": len(lq.rows)}
    return out, rep, (ar, db, debt, core, pc, rd)


def _dump(obj, path, **kw):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, allow_nan=False, **kw)
        fh.write("\n")


def publish(out, rep):
    """Write everything to a staging folder first, then move it into /data."""
    stage = os.path.join(DATA, ".staging")
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    for name in FILES + ("meta",):
        _dump(out[name], os.path.join(stage, f"{name}.json"), separators=(",", ":"))
    _dump(rep.as_dict(), os.path.join(stage, "validation.json"), indent=1)
    for name in os.listdir(stage):
        os.replace(os.path.join(stage, name), os.path.join(DATA, name))
    os.rmdir(stage)


def write_health(status, rep, err=None):
    p = os.path.join(DATA, "health.json")
    prev, now = load(p, {}), _iso(datetime.now(timezone.utc))
    checks = rep.checks if rep else []
    save(p, {"status": status, "checked_at": now, "last_success": now if status == "ok" else prev.get("last_success"), "last_good_day": rep.last_day if status == "ok" else prev.get("last_good_day"),
             "failed_checks": [c for c in checks if c["status"] == "fail"], "passed": sum(c["status"] == "pass" for c in checks), "warnings": sum(c["status"] == "warn" for c in checks), "error": err}, indent=1)


def main(argv=()):
    t, rep = time.time(), None
    os.makedirs(CACHE, exist_ok=True)
    meta, health = load(os.path.join(DATA, "meta.json"), {}), load(os.path.join(DATA, "health.json"), {})
    if meta.get("last_complete_day") == S.last_complete_day() and health.get("status") == "ok" and "--force" not in argv:
        log("already up to date, nothing to do")
        return 0
    try:
        out, rep, (ar, db, debt, core, pc, rd) = build()
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        write_health("error", rep, f"{type(e).__name__}: {e}"[:300])
        return 1
    rep.print()
    log("requests per host:", {k.split("/")[2]: v for k, v in stats.items()})
    fp = os.path.join(DATA, "validation_failed.json")
    if rep.failed():
        log("validation failed: keeping the last good data")
        _dump(rep.as_dict(), fp, indent=1)
        write_health("failed", rep)
        return 2
    ar.commit()                                               # event positions move forward only after everything reconciled
    db.commit(core, debt)
    pc.write()
    rd.write()
    publish(out, rep)
    if os.path.exists(fp):
        os.remove(fp)
    write_health("ok", rep)
    log(f"ok in {time.time() - t:.0f}s, data through {out['meta']['last_complete_day']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
