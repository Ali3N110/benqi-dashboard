"""Keccak, ABI encoding, Multicall3 at a fixed block, day boundaries and paged event logs. Standard library only."""
import json
import os
from concurrent.futures import ThreadPoolExecutor

from . import config as K
from .net import FetchError, http_json, rpc, rpc_batch

MULTICALL = "0xca11bde05977b3631167028862be2a173976ca11"
_ROT = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61], [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]
_M = (1 << 64) - 1


def _round_constants():
    out, r = [], 1
    for _ in range(24):
        c = 0
        for j in range(7):
            if r & 1:
                c ^= 1 << ((1 << j) - 1)
            r = (r << 1) ^ (0x171 if r & 0x80 else 0)
        out.append(c)
    return out


_RC = _round_constants()


def _rol(x, n):
    return ((x << n) | (x >> (64 - n))) & _M if n else x


def keccak(b):
    a, rate = [[0] * 5 for _ in range(5)], 136
    p = bytearray(b) + b"\x01"
    p += bytes(-len(p) % rate)
    p[-1] |= 0x80
    for o in range(0, len(p), rate):
        for i in range(17):
            a[i % 5][i // 5] ^= int.from_bytes(p[o + 8 * i:o + 8 * i + 8], "little")
        for rc in _RC:
            c = [a[x][0] ^ a[x][1] ^ a[x][2] ^ a[x][3] ^ a[x][4] for x in range(5)]
            d = [c[x - 1] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
            a = [[a[x][y] ^ d[x] for y in range(5)] for x in range(5)]
            t = [[0] * 5 for _ in range(5)]
            for x in range(5):
                for y in range(5):
                    t[y][(2 * x + 3 * y) % 5] = _rol(a[x][y], _ROT[x][y])
            a = [[t[x][y] ^ ((~t[(x + 1) % 5][y]) & _M & t[(x + 2) % 5][y]) for y in range(5)] for x in range(5)]
            a[0][0] ^= rc
    return b"".join(a[i % 5][i // 5].to_bytes(8, "little") for i in range(4))


_sel = {}


def sel(sig):
    if sig not in _sel:
        _sel[sig] = keccak(sig.encode()).hex()[:8]
    return _sel[sig]


def topic(sig):
    return "0x" + keccak(sig.encode()).hex()


def pad(x):
    return (format(x, "x") if isinstance(x, int) else x.lower().replace("0x", "")).rjust(64, "0")


def enc(sig, *args):
    return sel(sig) + "".join(pad(a) for a in args)


def words(h):
    h = h[2:]
    return [int(h[i:i + 64], 16) for i in range(0, len(h) - 63, 64)]


def u(h, i=0):
    """i-th 32-byte word of a call result as an integer; None when the call reverted or returned nothing."""
    return None if h is None or len(h) < 66 + 64 * i else int(h[2 + 64 * i:66 + 64 * i], 16)


def addr(h, i=0):
    return None if h is None or len(h) < 66 + 64 * i else "0x" + h[2 + 64 * i + 24:66 + 64 * i].lower()


def text(h):
    if h is None or len(h) < 130:
        return None
    b = bytes.fromhex(h[2:])
    n = int.from_bytes(b[32:64], "big")
    return b[64:64 + n].decode(errors="replace")


MULTICALL_FIRST_BLOCK = 11907934                             # before this block the helper's code is injected with a state override
_code = {}


def _encode(calls):
    heads, body, off = [], "", 32 * len(calls)
    for to, d in calls:
        n = len(d) // 2
        t = pad(to) + pad(1) + pad(96) + pad(n) + d + "00" * (-n % 32)
        heads.append(pad(off))
        body += t
        off += len(t) // 2
    return "0x" + sel("aggregate3((address,bool,bytes)[])") + pad(32) + pad(len(calls)) + "".join(heads) + body


def _decode(r, n):
    r = r[2:]

    def w(i):
        return int(r[2 * i:2 * i + 64], 16)
    base = w(0)
    if w(base) != n:
        raise FetchError("multicall: wrong number of results")
    out = []
    for i in range(n):
        p = base + 32 + w(base + 32 + 32 * i)
        q = p + w(p + 32)
        out.append("0x" + r[2 * q + 64:2 * q + 64 + 2 * w(q)] if w(p) else None)
    return out


def multicall(calls, block, chunk=250, prefix=()):
    """[(address, calldata)] -> [hex result or None when that call reverted], all read at one block.

    `prefix` calls run first inside every chunk and their results are dropped. They are how lending balances are
    accrued: accrueInterest() is executed in the simulated call, so every later read in it is current, not stale."""
    out, prefix = [], list(prefix)
    for c0 in range(0, len(calls), chunk):
        part = prefix + calls[c0:c0 + chunk]
        params = [{"to": MULTICALL, "data": _encode(part)}, hex(block)]
        if block < MULTICALL_FIRST_BLOCK:
            if "c" not in _code:
                _code["c"] = rpc("eth_getCode", [MULTICALL, "latest"])
            params.append({MULTICALL: {"code": _code["c"]}})
        out += _decode(rpc("eth_call", params), len(part))[len(prefix):]
    return out


def pmap(fn, items, workers=6):
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(fn, items))


_ts = {}


def block_ts(n):
    if n not in _ts:
        _ts[n] = int(rpc("eth_getBlockByNumber", [hex(n), False])["timestamp"], 16)
    return _ts[n]


def head():
    return int(rpc("eth_blockNumber", []), 16)


def last_block_before(ts, lo=None, hi=None):
    """Last block with timestamp < ts. Routescan gives a hint; the answer is always confirmed with two RPC timestamps."""
    try:
        j = http_json(f"{K.ROUTESCAN}?module=block&action=getblocknobytime&closest=before&timestamp={ts - 1}", kind="routescan", tries=3)
        n = int(j["result"])
        for _ in range(12):
            if block_ts(n) >= ts:
                n -= 1
            elif block_ts(n + 1) < ts:
                n += 1
            else:
                return n
    except (FetchError, ValueError, KeyError, TypeError):
        pass
    lo, hi = lo or 3000000, hi or head()
    if block_ts(hi) < ts:
        raise FetchError(f"chain head is before {ts}")
    while hi - lo > 1:                                        # block_ts(lo) < ts <= block_ts(hi)
        mid = (lo + hi) // 2
        lo, hi = (mid, hi) if block_ts(mid) < ts else (lo, mid)
    return lo


def _stamp(rows):
    """Add block timestamps, read from the blocks themselves in batches."""
    todo = sorted({r["_k"][0] for r in rows} - set(_ts))

    def get(part):
        for b in rpc_batch([("eth_getBlockByNumber", [hex(n), False]) for n in part], K.LOG_RPCS):
            _ts[int(b["number"], 16)] = int(b["timestamp"], 16)
    pmap(get, [todo[i:i + 100] for i in range(0, len(todo), 100)], 3)
    for r in rows:
        r["_ts"] = _ts[r["_k"][0]]


def _node_logs(address, start, end, topics):
    q = {"address": address, "topics": topics, "fromBlock": hex(start), "toBlock": hex(end)}
    out = [r for r in rpc("eth_getLogs", [q], pool=K.LOG_RPCS, tries=5) if not r.get("removed")]
    for r in out:
        r["_k"] = (int(r["blockNumber"], 16), int(r["logIndex"], 16))
    out.sort(key=lambda r: r["_k"])
    _stamp(out)
    return out


def _routescan_logs(address, start, end, topics, page=1000):
    """Second choice. Routescan's index was missing a few dozen of 90,000 sAVAX events when it was compared with a node, so the totals
    are checked against the contract whichever source answered."""
    t = f"&topic0={topics[0]}" + (f"&topic0_1_opr=and&topic1={topics[1]}" if len(topics) > 1 else "")
    out, frm, seen = [], start, set()
    while True:
        j = http_json(f"{K.ROUTESCAN}?module=logs&action=getLogs&address={address}{t}&fromBlock={frm}&toBlock={end}&page=1&offset={page}",
                      kind="routescan", timeout=90)
        rows = j.get("result")
        if not isinstance(rows, list) or (not rows and "no records" not in str(j.get("message", "")).lower() and str(j.get("status")) != "1"):
            raise FetchError(f"routescan logs: {str(j)[:200]}")
        for r in rows:
            i = r["logIndex"]
            r["_k"], r["_ts"] = (int(r["blockNumber"], 16), int(i, 16) if len(i) > 2 else 0), int(r["timeStamp"], 16)
            if r["_k"] not in seen:
                seen.add(r["_k"])
                out.append(r)
        if len(rows) < page:
            return sorted(out, key=lambda r: r["_k"])
        last = max(r["_k"][0] for r in rows)
        if last == frm:
            raise FetchError(f"block {frm} alone fills a page of logs")
        frm = last                                            # re-read the last block: it may be cut by the page end


def logs(address, start, end, topic0, topic1=None, step=50000):
    """Every log of a contract in [start, end], in chain order, as pages. A public node answers first, Routescan if it does not.
    With BENQI_BACKFILL=1, pages already saved in .local/logs (first download, not committed) are used before anything is fetched."""
    topics = [topic0, topic1] if topic1 else [topic0]
    if os.environ.get("BENQI_BACKFILL"):
        p = os.path.join(K.ROOT, ".local", "logs", f"{address[2:12]}_{topic0[2:12]}_{start}.jsonl")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                for line in f:
                    old = json.loads(line)
                    for r in old:
                        r["_k"] = tuple(r["_k"])
                    old = [r for r in old if r["_k"][0] <= end]
                    if old:
                        yield old
            start = max(start, K.SCANNED_TO + 1)
    for a in range(start, end + 1, step):
        b = min(a + step - 1, end)
        try:
            yield _node_logs(address, a, b, topics)
        except FetchError:
            yield _routescan_logs(address, a, b, topics)
