"""P-Chain delegations, sAVAX holders, QI staking and Miles, Ignite, isolated markets, and DefiLlama."""
import os
import time
from collections import defaultdict

from . import config as K, series as S
from .evm import MULTICALL, addr, enc, head as latest_block, logs, multicall, pmap, topic, u, words
from .net import FetchError, http_json, prpc, rpc
from .store import load, save


# ---------------------------------------------------------------- P-Chain
def utxo_navax(h):
    """nAVAX in one hex UTXO: codec 2 bytes, transaction 32, index 4, asset 32, output type 4 (7 = plain, 22 = locked), then the amount."""
    b = bytes.fromhex(h[2:] if h.startswith("0x") else h)
    if b[38:70].hex() != K.AVAX_ASSET:
        return 0
    kind, rest = int.from_bytes(b[70:74], "big"), b[74:]
    if kind == 22:
        rest = rest[12:]                                      # locktime, then the type of the output inside
    elif kind != 7:
        raise FetchError(f"unknown P-Chain output type {kind}")
    return int.from_bytes(rest[:8], "big")


def utxo_sum(ask, address, **source):
    """AVAX in every UTXO of an address, over all pages."""
    total, start, seen = 0, None, set()
    for _ in range(60):
        r = ask({"addresses": [address], "limit": 1024, "encoding": "hex", **source, **({"startIndex": start} if start else {})})
        new = [x for x in r["utxos"] if x not in seen]
        seen.update(new)
        total += sum(utxo_navax(x) for x in new)
        if len(r["utxos"]) < 1024 or not new:
            return total / 1e9
        start = r["endIndex"]
    raise FetchError("too many UTXOs to page through")


def staking_wallet():
    """AVAX of BENQI's staking wallet that is not staked: (waiting on the P-Chain, on its way between the two chains).

    A transfer is normally claimed within seconds, but a single one has been as large as 1.67M AVAX."""
    p = lambda q: prpc("platform.getUTXOs", q)                # noqa: E731
    c = lambda q: rpc("avax.getUTXOs", q, pool=K.CCHAIN_ATOMIC, tries=4, timeout=15)   # noqa: E731
    idle, moving = utxo_sum(p, K.BENQI_P_STAKE), utxo_sum(p, K.BENQI_P_STAKE, sourceChain="C")
    try:
        moving += utxo_sum(c, "C-" + K.BENQI_P_STAKE.split("-")[1], sourceChain="P")
    except FetchError as e:                                   # only one public host answers this. Without it the check below still guards the total
        print(f"  AVAX on its way to the C-Chain not read: {e}", flush=True)
    return idle, moving


def c_wallets(block, back=150000):
    """Wallets that moved AVAX out of or into the sAVAX contract in the last days, from its events."""
    return sorted({addr(r["topics"][1]) for t in ("Withdraw(address,uint256)", "Deposit(address,uint256)") for page in logs(K.SAVAX, block - back, block, topic(t)) for r in page})


def stake_owners(txs):
    """Addresses that get the stake back when these delegations end."""
    out = set()
    for t in pmap(lambda t: prpc("platform.getTx", {"txID": t, "encoding": "json"})["tx"]["unsignedTx"], txs, 2):
        out |= {a for o in t["stake"] for a in o["output"]["addresses"]}
    return sorted(out)


def pchain(day):
    """BENQI's delegations against the whole Primary Network, read live. Delegator lists are only returned per validator.

    `started` is the stake BENQI placed on `day`. The minimum term is 48 hours, so all of it is still active when this runs."""
    t0, t1 = S.day_start_ts(day), S.day_start_ts(S.add_days(day, 1))
    vs = prpc("platform.getCurrentValidators")["validators"]
    ids = [v["nodeID"] for v in vs if int(v.get("delegatorCount") or 0) > 0]
    full = pmap(lambda n: prpc("platform.getCurrentValidators", {"nodeIDs": [n]})["validators"][0], ids, 3)
    n = lambda x: int(x) / 1e9                                # noqa: E731  amounts are in nAVAX
    own = lambda o: bool(o) and K.BENQI_P_OWNER in o.get("addresses", [])   # noqa: E731
    head = {v["nodeID"]: v for v in vs}
    nodes, all_w, all_c, mine, new, new2, sample = [], 0.0, 0, 0, 0.0, 0.0, []
    for v in full:
        d = v.get("delegators") or []
        all_w += sum(n(x["weight"]) for x in d)
        all_c += len(d)
        b = [x for x in d if own(x["rewardOwner"])]
        if b:
            mine += len(b)
            sample.append(max(b, key=lambda x: int(x["startTime"]))["txID"])
            x_ = sum(n(x["weight"]) for x in b if t0 <= int(x["startTime"]) < t1)
            new += x_
            new2 += x_ if float(v["delegationFee"]) > 2.0 else 0.0
            nodes.append({"node": v["nodeID"], "stake": round(sum(n(x["weight"]) for x in b), 4), "count": len(b), "self": round(n(v["weight"]), 4),
                          "fee": round(float(v["delegationFee"]), 4), "uptime": round(float(v.get("uptime") or 0), 2),
                          "delegated": round(sum(n(x["weight"]) for x in d), 4), "ends": int(v["endTime"])})
    nodes.sort(key=lambda x: -x["stake"])
    funded = [v for v in vs if own(v.get("validationRewardOwner"))]
    self_stake = sum(n(v["weight"]) for v in vs)
    (idle, moving), block = staking_wallet(), latest_block() - 5   # the contract is read in the same minute, so both sides describe one moment
    pooled, cash, owed, c_wallet = (u(x) / 1e18 for x in multicall([(K.SAVAX, enc("totalPooledAvax()")), (MULTICALL, enc("getEthBalance(address)", K.SAVAX)), (K.SAVAX, enc("outstandingWithdrawalAvax()")),
                                                                 (MULTICALL, enc("getEthBalance(address)", K.BENQI_C_WALLET))], block))
    return {"t": int(time.time()), "total_stake": n(prpc("platform.getTotalStake", {"subnetID": "11111111111111111111111111111111LpoYY"})["stake"]),
            "self_stake": self_stake, "delegated": all_w, "delegations": all_c, "header_delegated": sum(n(v.get("delegatorWeight") or 0) for v in vs),
            "header_delegations": sum(int(v.get("delegatorCount") or 0) for v in vs), "validators": len(head),
            "benqi": sum(x["stake"] for x in nodes), "benqi_count": mine, "benqi_validators": len(nodes), "nodes": nodes, "started": round(new, 4), "started_over2": round(new2, 4),
            "funded": sum(n(v["weight"]) for v in funded), "funded_validators": len(funded), "funded_max": max([n(v["weight"]) for v in funded] or [0]),
            "idle": idle, "moving": moving + c_wallet, "c_wallets": c_wallets(block), "stake_owners": stake_owners(sample[::max(1, len(sample) // 8)]), "backing": pooled, "free": cash - owed}


def located(p):
    """AVAX behind sAVAX that this reading found, on both chains."""
    return p["benqi"] + p["funded"] + p["idle"] + p["moving"] + p["free"]


def settled_pchain(day, limit=0.01):
    """One reading takes about a minute. A large stake that ends or moves meanwhile can be missed or counted twice, so a reading that is off is taken once more."""
    p = pchain(day)
    if abs(located(p) / p["backing"] - 1) > limit:
        print(f"  located {located(p):.0f} of {p['backing']:.0f} AVAX, reading again", flush=True)
        p = pchain(day)
    return p


def hub_delegated():
    """All delegated AVAX on the Primary Network by day, from the Avalanche Builder Hub. Its time of day is not stated."""
    j = http_json("https://build.avax.network/api/primary-network-stats?timeRange=all", timeout=90)
    return {x["date"]: float(x["value"]) / 1e9 for x in j["delegator_weight"]["data"]}


# ---------------------------------------------------------------- sAVAX holders
KNOWN = {K.QISAVAX: "BENQI Lending", K.AAVE_V3_ASAVAX: "Aave V3", K.AAVE_V4_HUB: "Aave V4", K.SAVAX: "sAVAX contract"}


def holders(cache, block, supply, pools, top=100):
    """The 100 largest holders, each balance read from the contract at one block. Type is decided by code, never guessed."""
    p = os.path.join(cache, "holder_types.json")
    types = load(p, {})
    j = http_json(f"{K.ROUTESCAN}?module=token&action=tokenholderlist&contractaddress={K.SAVAX}&page=1&offset=400", kind="routescan", timeout=90)["result"]
    cand = sorted({x["TokenHolderAddress"].lower() for x in j} | set(KNOWN) | set(pools))
    bal = multicall([(K.SAVAX, enc("balanceOf(address)", a)) for a in cand], block, chunk=500)
    rows = sorted(((u(b) / 1e18, a) for a, b in zip(cand, bal)), reverse=True)[:top]

    def kind(a):
        code = rpc("eth_getCode", [a, hex(block)])
        if code == "0x" or code.lower().startswith("0xef0100"):      # 0xef0100 marks a wallet with delegated code (EIP-7702)
            return "wallet"
        r = multicall([(a, enc("token0()")), (a, enc("token1()")), (a, enc("getTokenX()")), (a, enc("getTokenY()"))], block)
        both = {addr(x) for x in r if x and len(x) >= 66}
        return "pool" if K.SAVAX in both else "contract"
    todo = [a for _, a in rows if a not in types and a not in KNOWN]
    for a, t in zip(todo, pmap(kind, todo, 4)):
        types[a] = "pool" if a in pools else t
    save(p, dict(sorted(types.items())), indent=0)
    out = [{"address": a, "amount": v, "kind": "protocol" if a in KNOWN else types[a], "name": KNOWN.get(a) or (pools[a][0] if a in pools else None)} for v, a in rows if v > 0]
    g = defaultdict(float)
    for r in out:
        g[r["name"] if r["kind"] == "protocol" else {"pool": "DEX pools", "wallet": "Large wallets", "contract": "Other contracts"}[r["kind"]]] += r["amount"]
    g["Holders outside the top 100"] = supply - sum(g.values())
    return {"rows": out, "groups": dict(g)}


# ---------------------------------------------------------------- QI and Miles
def miles(block, staked_total):
    """Every QI staker from the contract's own list, with Miles including what has accrued but was not claimed."""
    out, i, n = [], 0, 400
    while True:
        r = multicall([(K.VEQI, enc("userList(uint256)", k)) for k in range(i, i + n)], block, chunk=n)
        out += [addr(x) for x in r if x is not None]
        if any(x is None for x in r):
            break
        i += n
    parts = [out[k:k + 200] for k in range(0, len(out), 200)]
    res = pmap(lambda p: multicall([(K.VEQI, enc(f, a)) for a in p for f in ("getStakedQi(address)", "eventualBalanceOf(address)")], block, chunk=400), parts, 4)
    rows = []
    for p, r in zip(parts, res):
        rows += [(a, u(r[2 * k]) / 1e18, u(r[2 * k + 1]) / 1e18) for k, a in enumerate(p)]
    qi, m = sorted((x[1] for x in rows), reverse=True), sorted((x[2] for x in rows), reverse=True)
    share = lambda v, k: sum(v[:k]) / sum(v) * 100           # noqa: E731
    return {"stakers": len(rows), "staked": sum(qi), "miles": sum(m), "contract_balance": staked_total,
            "qi_top": [share(qi, k) for k in (1, 5, 10)], "miles_top": [share(m, k) for k in (1, 5, 10)],
            "top": [{"address": a, "qi": q, "miles": v} for a, q, v in sorted(rows, key=lambda x: -x[2])[:10]]}


# ---------------------------------------------------------------- Ignite
REG = topic("NewRegistration(address,string,bytes,uint256,uint256,address,uint256,uint256,bool)")


def ignite(cache, end, block):
    """Registrations since the current event format, their fees, and the open registrations the contract holds now."""
    p = os.path.join(cache, "ignite.json")
    c = load(p, {"cursor": K.SAVAX_FIRST_BLOCK - 1, "rows": []})
    have = {(r["b"], r["i"]) for r in c["rows"]}
    if c["cursor"] < end:
        for page in logs(K.IGNITE, c["cursor"] + 1, end, REG):
            for r in page:
                if r["_k"] in have:
                    continue
                w = words(r["data"])
                c["rows"].append({"b": r["_k"][0], "i": r["_k"][1], "ts": r["_ts"], "days": w[3] / 86400, "avax": w[4] / 1e18, "token": "0x" + format(w[5], "040x"),
                                  "token_amount": str(w[6]), "stake": w[7] / 1e18, "tx": r["transactionHash"]})
        c["cursor"] = end
    save(p, c, indent=0)
    r = multicall([(K.IGNITE, enc("getTotalRegistrations()")), (K.IGNITE, enc("totalSubsidisedAmount()")), (K.IGNITE, enc("maximumSubsidisationAmount()"))], block)
    return {"open": u(r[0]), "subsidised": u(r[1]) / 1e18, "cap": u(r[2]) / 1e18, "events": c["rows"]}


# ---------------------------------------------------------------- isolated markets
def isolated(reg, block):
    """Remaining balances in the decommissioned Ecosystem Markets, with accrued interest and their own oracle."""
    mk = reg["isolated"]
    pre = [(m["address"], enc("accrueInterest()")) for m in mk]
    o = addr(multicall([(K.ISO_COMPTROLLER, enc("oracle()"))], block)[0])
    c = []
    for m in mk:
        a = m["address"]
        c += [(a, enc("getCash()")), (a, enc("totalBorrows()")), (a, enc("totalReserves()")), (a, enc("totalSupply()")), (a, enc("exchangeRateStored()")), (o, enc("getUnderlyingPrice(address)", a)),
              (K.ISO_COMPTROLLER, enc("markets(address)", a)), (K.ISO_COMPTROLLER, enc("mintGuardianPaused(address)", a)), (K.ISO_COMPTROLLER, enc("borrowGuardianPaused(address)", a))]
    r, out = multicall(c, block, chunk=500, prefix=pre), []
    for i, m in enumerate(mk):
        v, e = r[9 * i:9 * i + 9], 10 ** m["decimals"]
        px = (u(v[5]) or 0) / 10 ** (36 - m["decimals"]) or None
        out.append({"symbol": m["symbol"], "address": m["address"], "cash": u(v[0]) / e, "borrows": u(v[1]) / e, "reserves": u(v[2]) / e, "deposits": u(v[3]) * u(v[4]) / 1e18 / e,
                    "price": px, "cf": u(v[6], 1) / 1e18, "mint_paused": bool(u(v[7])), "borrow_paused": bool(u(v[8]))})
    return out


def core_flags(reg, block):
    """Paused flags, caps and the liquidation settings of the core markets."""
    c = [(K.COMPTROLLER, enc(f, m["address"])) for m in reg["core"] for f in ("mintGuardianPaused(address)", "borrowGuardianPaused(address)", "borrowCaps(address)")]
    c += [(K.COMPTROLLER, enc("closeFactorMantissa()")), (K.COMPTROLLER, enc("liquidationIncentiveMantissa()"))]
    r = multicall(c, block)
    out = {m["symbol"]: {"mint_paused": bool(u(r[3 * i])), "borrow_paused": bool(u(r[3 * i + 1])), "borrow_cap": u(r[3 * i + 2]) / 10 ** m["decimals"]} for i, m in enumerate(reg["core"])}
    return out, u(r[-2]) / 1e18, u(r[-1]) / 1e18


# ---------------------------------------------------------------- DefiLlama
def llama_fees(slug, kind=None):
    j = http_json(f"{K.LLAMA}/summary/fees/{slug}" + (f"?dataType={kind}" if kind else ""))
    return {S.utc_day(t): float(v) for t, v in j["totalDataChart"]}


def llama_tvl(slug):
    """Daily TVL and borrowed value on Avalanche. A point dated D at 00:00 UTC is the state at the start of D, so it belongs to the end of D-1."""
    j = http_json(f"{K.LLAMA}/protocol/{slug}")
    c, out = j["chainTvls"], {}
    for k, name in (("Avalanche", "tvl"), ("Avalanche-borrowed", "borrowed"), ("borrowed", "borrowed")):
        if k in c and name not in out:
            pts = [(int(x["date"]), float(x["totalLiquidityUSD"])) for x in c[k]["tvl"]]
            out[name] = {S.add_days(S.utc_day(t), -1): v for t, v in pts if t % 86400 == 0}
    return out


def llama_price(tokens, ts):
    j = http_json(f"{K.LLAMA_COINS}/prices/historical/{ts}/" + ",".join("avax:" + t for t in tokens) + "?searchWidth=2h")["coins"]
    return {k.split(":")[1].lower(): v["price"] for k, v in j.items()}


def dexscreener():
    """Live sAVAX / WAVAX price of the deepest pool, as a second source."""
    j = http_json(f"https://api.dexscreener.com/token-pairs/v1/avalanche/{K.SAVAX}")
    p = [x for x in j if x["baseToken"]["address"].lower() == K.SAVAX and x["quoteToken"]["address"].lower() == K.WAVAX]
    if not p:
        raise FetchError("no sAVAX / WAVAX pair")
    b = max(p, key=lambda x: (x.get("liquidity") or {}).get("usd") or 0)
    return {"price": float(b["priceNative"]), "pool": b["pairAddress"].lower(), "usd": b["liquidity"]["usd"]}
