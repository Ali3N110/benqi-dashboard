"""Daily state: one consistent read of every contract at the last block of each UTC day.

Lending balances are read after accrueInterest() ran inside the same simulated call, so borrows, exchange rates and
reserves are current at that block. Reading the stored values alone can be hours old for a quiet market."""
import os
import threading

from . import config as K, series as S
from .evm import MULTICALL, addr, block_ts, enc, last_block_before, multicall, pmap, text, u
from .net import FetchError, http_json
from .store import Daily, load, save

# sAVAX / WAVAX pools found through the exchange factories. kind: how the price is read.
POOLS = {"0x65b9016c376604fe0af38c1e336ffcec0f8ecbbd": ("Pharaoh CL 0.01%", "cl"),
         "0x883ea72c2a46f7acb3820855344c43666c6cc5c0": ("LFJ LB v2.2", "lb"),
         "0x42c701d4e359178412d014506cfac43a67e57d6d": ("LFJ LB v2.1", "lb"),
         "0xd3249cfbb4c00dd81f377ef5113848c5cc848780": ("Uniswap v3 0.01%", "cl"),
         "0xcea3c61705b68fefd8da1048ca69db1344180fcb": ("Uniswap v3 0.05%", "cl"),
         "0x4b946c91c2b1a7d7c40fb3c130cdfbaf8389094d": ("LFJ v1", "v2"),
         "0x4e9a38f05c38106c1cf5c145df24959ec50ff70d": ("Pangolin v2", "v2")}
LABEL = {"0xc7198437980c041c805a1edcba50c1ce5db95118": "USDT.e", "0xa7d7079b0fead91f3e65f86e8915cb59c1a4c664": "USDC.e",
         "0x50b7545627a5162f82a992c33b87adc75187b218": "WBTC.e", "0x49d5c2bdffac6ce2bfdb6640f4f80f226bc10bab": "WETH.e",
         "0xd586e7f844cea2f87f50152665bcbc2c279d8d70": "DAI.e", "0x5947bb275c521040051d82396192181b413227a3": "LINK.e",
         "0x9c9e5fd8bbc25984b178fdce6117defa39d2db39": "BUSD.e", "0x9702230a8ea53601f5cd2dc00fdbc13d4df4a8c7": "USDT"}
SAV_FIELDS = ("shares", "pooled", "custody", "avax", "owed", "funded", "cooldown", "fee")
MK_FIELDS = ("cash", "borrows", "reserves", "deposits", "supply_rate", "borrow_rate", "cf", "index", "rf")


def sig(x, n=11):
    return None if x is None else float(f"{x:.{n}g}")


def registry(cache, block):
    """Every market returned by getAllMarkets(), with its underlying and decimals, for the core and the isolated comptroller."""
    out = {}
    for name, comp in (("core", K.COMPTROLLER), ("isolated", K.ISO_COMPTROLLER)):
        r = multicall([(comp, enc("getAllMarkets()"))], block)[0]
        mk = [addr(r, 2 + i) for i in range(u(r, 1))]
        r = multicall([(m, enc(s)) for m in mk for s in ("symbol()", "underlying()", "decimals()")], block)
        rows = []
        for i, m in enumerate(mk):
            un = addr(r[3 * i + 1])
            rows.append({"address": m, "qi": text(r[3 * i]), "underlying": un, "qi_decimals": u(r[3 * i + 2])})
        d = multicall([(x["underlying"] or K.WAVAX, enc(s)) for x in rows for s in ("symbol()", "decimals()")], block)
        for i, x in enumerate(rows):
            x["symbol"] = "AVAX" if x["underlying"] is None else LABEL.get(x["underlying"], text(d[2 * i]))
            x["decimals"] = 18 if x["underlying"] is None else u(d[2 * i + 1])
            if x["qi_decimals"] != 8 or x["decimals"] is None:
                raise FetchError(f"unexpected decimals for {x['qi']}")
        if len({x["symbol"] for x in rows}) != len(rows):
            raise FetchError(f"{name}: two markets share a label")
        out[name] = rows
    save(os.path.join(cache, "registry.json"), out, indent=1)
    return out


def pool_price(kind, slot, reserves, bin_id, bin_step):
    """AVAX per sAVAX. In all listed pools sAVAX is the first token and both tokens use 18 decimals."""
    if kind == "cl" and slot is not None:
        x = u(slot, 0)
        return (x / 2 ** 96) ** 2 if x else None
    if kind == "v2" and reserves is not None:
        a, b = u(reserves, 0), u(reserves, 1)
        return b / a if a else None
    if kind == "lb" and bin_id is not None and bin_step is not None:
        return (1 + u(bin_step) / 10000) ** (u(bin_id) - 2 ** 23)
    return None


def calls(core, oracle):
    c = [(MULTICALL, enc("getCurrentBlockTimestamp()")), (K.COMPTROLLER, enc("oracle()")),
         (K.SAVAX, enc("totalShares()")), (K.SAVAX, enc("totalPooledAvax()")), (K.SAVAX, enc("balanceOf(address)", K.SAVAX)),
         (MULTICALL, enc("getEthBalance(address)", K.SAVAX)), (K.SAVAX, enc("outstandingWithdrawalAvax()")),
         (K.SAVAX, enc("fundedWithdrawalAvax()")), (K.SAVAX, enc("cooldownPeriod()")), (K.SAVAX, enc("protocolRewardShare()")),
         (K.AVAX_USD_FEED, enc("latestRoundData()")),
         (K.QI, enc("balanceOf(address)", K.VEQI)), (K.VEQI, enc("totalSupply()")), (K.QI, enc("totalSupply()")),
         (K.IGNITE, enc("getTotalRegistrations()")), (K.IGNITE, enc("totalSubsidisedAmount()"))]
    c += [(K.SAVAX, enc("balanceOf(address)", a)) for a in (K.QISAVAX, K.AAVE_V3_ASAVAX, K.AAVE_V4_HUB)]
    for p, (_, kind) in POOLS.items():
        c += [(K.SAVAX, enc("balanceOf(address)", p)), (K.WAVAX, enc("balanceOf(address)", p)), (p, enc("slot0()")), (p, enc("getReserves()")),
              (p, enc("getActiveId()")), (p, enc("getBinStep()"))]
    for m in core:
        a = m["address"]
        c += [(a, enc("getCash()")), (a, enc("totalBorrows()")), (a, enc("totalReserves()")), (a, enc("totalSupply()")), (a, enc("exchangeRateStored()")),
              (a, enc("supplyRatePerTimestamp()")), (a, enc("borrowRatePerTimestamp()")), (K.COMPTROLLER, enc("markets(address)", a)),
              (a, enc("borrowIndex()")), (a, enc("reserveFactorMantissa()")), (oracle, enc("getUnderlyingPrice(address)", a))]
    return c


_oracle, _lock = {"a": K.ZERO}, threading.Lock()


def read(core, block):
    """State row at one block. The oracle address is read in the same call; if it was not the expected one, the call is repeated."""
    pre = [(m["address"], enc("accrueInterest()")) for m in core]
    for _ in range(3):
        oracle = _oracle["a"]
        r = multicall(calls(core, oracle), block, chunk=1000, prefix=pre)
        if addr(r[1]) == oracle:
            break
        with _lock:
            _oracle["a"] = addr(r[1])
    else:
        raise FetchError("oracle address keeps changing")
    i = iter(r)
    n = lambda: next(i)                                       # noqa: E731
    ts = u(n())
    n()
    row = {"b": block, "t": ts, "s": [u(n()) for _ in SAV_FIELDS]}
    feed = n()
    row["fx"] = sig(u(feed, 1) / 1e8) if feed and len(feed) >= 130 else None
    row["q"] = [None if (x := u(n())) is None else sig(x / 1e18) for _ in range(3)]
    row["g"] = [u(n()), None if (x := u(n())) is None else sig(x / 1e18)]
    row["h"] = [sig((u(n()) or 0) / 1e18, 15) for _ in range(3)]
    row["x"] = {}
    for p, (_, kind) in POOLS.items():
        a, b, slot, res, bid, step = u(n()) or 0, u(n()) or 0, n(), n(), n(), n()
        pr = pool_price(kind, slot if slot and len(slot) > 66 else None, res if res and len(res) > 66 else None,
                        bid if bid and len(bid) >= 66 else None, step if step and len(step) >= 66 else None)
        if pr and a + b > 10 ** 21:                          # pools below 1,000 tokens in total are not kept
            row["x"][p[:8]] = [sig(a / 1e18), sig(b / 1e18), sig(pr, 12)]
    row["m"], row["p"] = {}, {}
    for m in core:
        v = [n() for _ in range(11)]
        if u(v[4]) is None or u(v[7], 0) != 1:
            continue
        e = 10 ** m["decimals"]
        x = [u(k) if j != 7 else u(k, 1) for j, k in enumerate(v)]
        row["m"][m["symbol"]] = [sig(x[0] / e), sig(x[1] / e), sig(x[2] / e), sig(x[3] * x[4] / 1e18 / e), sig(x[5] / 1e18), sig(x[6] / 1e18),
                                 x[7] / 1e18, sig(x[8] / 1e18, 15), x[9] / 1e18]
        if x[10]:
            row["p"][m["symbol"]] = sig(x[10] / 10 ** (36 - m["decimals"]))
    return row


def day_end(d):
    """Last block of UTC day d, confirmed by the timestamps on both sides of midnight."""
    end = S.day_start_ts(S.add_days(d, 1))
    try:
        n = int(http_json(f"{K.ROUTESCAN}?module=block&action=getblocknobytime&closest=before&timestamp={end - 1}", kind="routescan", tries=3)["result"])
        if block_ts(n + 1) >= end:
            return n                                          # the state read checks that block n itself is before midnight
    except (FetchError, ValueError, KeyError, TypeError):
        pass
    return last_block_before(end)


def update(cache, core, last_day, start=K.START, log=print, batch=48, workers=6):
    """Read every missing day up to last_day. Finished batches are written at once, so an interrupted backfill resumes."""
    st = Daily(cache, "state")
    todo = [d for d in S.day_range(start, last_day) if d not in st.rows]
    todo.reverse()                                            # newest first: the oracle address changes rarely

    def one(d):
        end = S.day_start_ts(S.add_days(d, 1))
        b = day_end(d)
        row = read(core, b)
        if row["t"] >= end:
            b = last_block_before(end)
            row = read(core, b)
        return d, row
    for k in range(0, len(todo), batch):
        for d, row in pmap(one, todo[k:k + batch], workers):
            st.put(d, row)
        st.write()
        log(f"  state: {min(k + batch, len(todo))}/{len(todo)} days")
    return st


def latest_registry(cache):
    return load(os.path.join(cache, "registry.json"))