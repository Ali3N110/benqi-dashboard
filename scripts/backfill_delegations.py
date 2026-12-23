"""One-time rebuild of BENQI's past P-Chain delegations from the free Avalanche Data API (no key).

The daily job only sees delegations that are active now. This script lists every finished delegation whose reward owner is
BENQI's address, validator by validator, and writes one summary row per UTC day to data/cache/delegations_history.json.
Usage: python scripts/backfill_delegations.py [first day, default 2026-09-01]
Raw rows go to .local/ (not committed), so an interrupted run resumes.
"""
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from benqi import config as K, series as S  # noqa: E402
from benqi.net import UA, prpc  # noqa: E402
from benqi.store import save  # noqa: E402

API = "https://data-api.avax.network/v1/networks/mainnet/"
OWNER = K.BENQI_P_OWNER[2:]
FIRST = sys.argv[1] if len(sys.argv) > 1 else "2026-09-01"
SINCE = S.day_start_ts(FIRST) - 45 * 86400                   # delegations started earlier than this had ended by FIRST (checked below)
LOCAL = os.path.join(K.ROOT, ".local", "delegations")
_lock, _next = threading.Lock(), [0.0]


def get(path, tries=15):
    for i in range(tries):
        with _lock:
            t = max(time.time(), _next[0])
            _next[0] = t + 0.25
        time.sleep(max(0, t - time.time()))
        try:
            with urllib.request.urlopen(urllib.request.Request(API + path, headers={"User-Agent": UA}), timeout=60) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                with _lock:
                    _next[0] = time.time() + 20
            elif e.code < 500:
                raise
        except Exception:  # noqa: BLE001
            pass
        time.sleep(min(30, 3 * (i + 1)))
    raise RuntimeError("data API: no answer for " + path.split("&pageToken")[0])


def pages(path, key):
    tok = ""
    while True:
        j = get(path + (f"&pageToken={tok}" if tok else ""))
        yield j.get(key) or []
        tok = j.get("nextPageToken")
        if not tok:
            return


def node(nid):
    p = os.path.join(LOCAL, nid + ".json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    rows = []
    for pg in pages(f"delegators?nodeIds={nid}&rewardAddresses={OWNER}&delegationStatus=completed&pageSize=100&sortOrder=desc", "delegators"):
        rows += [[x["txHash"], x["startTimestamp"], x["endTimestamp"], int(x["amountDelegated"]), float(x["delegationFee"])] for x in pg
                 if any(OWNER in a for a in x["rewardAddresses"])]
        if pg and min(x["startTimestamp"] for x in pg) < SINCE:
            break
    with open(p, "w", encoding="utf-8") as f:
        json.dump(rows, f)
    return rows


def main():
    os.makedirs(LOCAL, exist_ok=True)
    now = prpc("platform.getCurrentValidators")["validators"]
    ids = {v["nodeID"] for v in now}
    for pg in pages("validators?validationStatus=completed&pageSize=100&sortOrder=desc", "validators"):
        ids |= {v["nodeId"] for v in pg}
        if not pg or max(v["endTimestamp"] for v in pg) < SINCE or min(v["startTimestamp"] for v in pg) < SINCE - 370 * 86400:
            break
    print(len(ids), "validators to scan", flush=True)
    rows, done = {}, 0
    with ThreadPoolExecutor(4) as ex:
        for nid, r in zip(sorted(ids), ex.map(node, sorted(ids))):
            for t, a, b, w, f in r:
                rows[t] = (nid, a, b, w / 1e9, f)
            done += 1
            if done % 50 == 0:
                print(f"{done}/{len(ids)} validators, {len(rows)} finished delegations", flush=True)
    live = 0
    for v in now:
        if int(v.get("delegatorCount") or 0) > 0:
            x = prpc("platform.getCurrentValidators", {"nodeIDs": [v["nodeID"]]})["validators"][0]
            for d in x.get("delegators") or []:
                if K.BENQI_P_OWNER in d["rewardOwner"]["addresses"]:
                    rows[d["txID"]] = (v["nodeID"], int(d["startTime"]), int(d["endTime"]), int(d["weight"]) / 1e9, float(x["delegationFee"]) / 100)
                    live += 1
    longest = max((b - a) / 86400 for _, a, b, _, _ in rows.values())
    print(f"{len(rows)} delegations, {live} active now, longest {longest:.1f} days", flush=True)
    out, last = [], S.last_complete_day()
    for d in S.day_range(FIRST, last):
        end = S.day_start_ts(S.add_days(d, 1))
        by, n, st, st_miles = defaultdict(float), 0, 0.0, 0.0
        for nid, a, b, w, f in rows.values():
            if a < end <= b:
                by[nid] += w
                n += 1
            if end - 86400 <= a < end:
                st += w
                if f > 0.0200001:
                    st_miles += w
        v = sorted(by.values(), reverse=True)
        tot = sum(v)
        out.append({"d": d, "benqi": round(tot, 4), "count": n, "validators": len(v), "top10": round(sum(v[:10]) / tot * 100, 4), "started": round(st, 4), "started_over2": round(st_miles, 4)})
    save(os.path.join(K.CACHE, "delegations_history.json"), {"first": FIRST, "longest_days": round(longest, 2), "lookback_days": 45, "source": "Avalanche Data API, finished delegations, plus the P-Chain list of active ones", "rows": out}, indent=0)
    print(out[0], out[-1], flush=True)


if __name__ == "__main__":
    main()
