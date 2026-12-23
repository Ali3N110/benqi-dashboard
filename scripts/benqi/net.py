"""HTTP and JSON-RPC helpers: timeouts, retries with backoff, one rate limit per host. Standard library only."""
import json
import random
import threading
import time
import urllib.error
import urllib.request

from . import config as K

UA = "Mozilla/5.0 (compatible; data-pipeline/1.0)"
RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504, 520, 522, 524}
GAP = {"routescan": 0.8, "api": 0.2}                        # seconds between requests, shared by all threads
MAX_WAIT = 120                                               # a host that asks for a longer pause is left out for the rest of the run
_lock, _next, _dead = threading.Lock(), {}, {}
stats = {}


class FetchError(RuntimeError):
    pass


def _reserve(key, gap):
    with _lock:
        t = max(time.time(), _next.get(key, 0.0))
        _next[key] = t + gap
    d = t - time.time()
    if d > 0:
        time.sleep(d)


def _pause(key, seconds):
    with _lock:
        _next[key] = max(_next.get(key, 0.0), time.time() + seconds)


def _open(url, body, timeout):
    data = json.dumps(body).encode() if body is not None else None
    h = {"User-Agent": UA, "Accept": "application/json"}
    if data is not None:
        h["Content-Type"] = "application/json"
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=timeout) as r:
        return json.loads(r.read().decode())


def http_json(url, body=None, kind="api", tries=7, timeout=60):
    """GET (or POST when body is given) and parse JSON. Retries network errors and retryable statuses."""
    last, attempt, limited = None, 0, 0
    while attempt < tries and limited < 25:
        _reserve(kind, GAP[kind])
        try:
            return _open(url, body, timeout)
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if e.code not in RETRY_STATUS:
                break
            if e.code == 429:
                ra = e.headers.get("Retry-After") if e.headers else None
                wait = int(ra) if ra and ra.isdigit() else min(8 + 4 * limited, 40)
                if wait > MAX_WAIT:
                    raise FetchError(f"{url.split('?')[0]}: rate limited for {wait} s") from None
                _pause(kind, wait)
                limited += 1                                  # being asked to slow down is not a failure of the source
                continue
        except Exception as e:  # noqa: BLE001 (network, timeout, bad JSON)
            last = type(e).__name__
        attempt += 1
        if attempt < tries:
            time.sleep(min(1.5 * 2 ** (attempt - 1), 30) + random.random())
    raise FetchError(f"{url.split('?')[0]}: {last}")


def _pick(pool):
    """The live host that is free first; its slot is reserved."""
    with _lock:
        now = time.time()
        live = [(max(_next.get(u, 0.0), now), i, u, g) for i, (u, g) in enumerate(pool) if _dead.get(u, 0) < now]
        if not live:
            return None, 0
        t, _, u, g = min(live)
        _next[u] = t + g
    return u, t - now


def rpc(method, params, pool=None, tries=12, timeout=60):
    """JSON-RPC over the host pool. A host that answers 429, times out or lacks the block is skipped and another one is asked."""
    pool, last = pool or K.RPCS, None
    for attempt in range(tries):
        u, wait = _pick(pool)
        if u is None:
            break
        if wait > 0:
            time.sleep(wait)
        try:
            j = _open(u, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout)
            stats[u] = stats.get(u, 0) + 1
            if j.get("result") is not None:
                return j["result"]
            last = str(j.get("error"))[:200]
            if "execution reverted" in last.lower():
                break
            _pause(u, 2 + attempt)
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code} {u.split('/')[2]}"
            ra = e.headers.get("Retry-After") if e.headers else None
            w = int(ra) if ra and ra.isdigit() else (8 if e.code == 429 else 4)
            if w > MAX_WAIT:
                _dead[u] = time.time() + w + 5
            else:
                _pause(u, w)
        except Exception as e:  # noqa: BLE001
            last = f"{type(e).__name__} {u.split('/')[2]}"
            _pause(u, 3)
    raise FetchError(f"{method}: {last or 'no RPC host available'}")


def rpc_batch(calls, pool, tries=6, timeout=60):
    """Several JSON-RPC calls in one request, results in order. Used for block headers."""
    body, last = [{"jsonrpc": "2.0", "id": i, "method": m, "params": p} for i, (m, p) in enumerate(calls)], None
    for attempt in range(tries):
        u, wait = _pick(pool)
        time.sleep(max(0, wait))
        try:
            got = {x["id"]: x.get("result") for x in _open(u, body, timeout)}
            if all(got.get(i) for i in range(len(calls))):
                return [got[i] for i in range(len(calls))]
            last = "incomplete batch"
        except Exception as e:  # noqa: BLE001
            last = type(e).__name__
        _pause(u, 2 + 2 * attempt)
    raise FetchError(f"batch of {len(calls)}: {last}")


def prpc(method, params=None):
    return rpc(method, params or {}, pool=K.PCHAIN, timeout=6)          # one of the hosts sometimes accepts a request and never answers