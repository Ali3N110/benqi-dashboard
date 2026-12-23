"""Pure calculations on the daily state. No network access, so every rule here is unit-tested."""
import math
from statistics import median

from . import series as S

DAY = 86400


def decompose(usd_path):
    """Split a change in USD value into price, net flows and rewards, exactly and day by day.

    usd_path: [(shares, rate, price)] in day order. For each day
      price   = AVAX held yesterday x price change
      flows   = change in shares x today's rate x today's price
      rewards = yesterday's shares x rate change x today's price
    The three add up to the change in shares x rate x price. The AVAX split leaves the price out."""
    out = {"price": 0.0, "flows": 0.0, "rewards": 0.0, "flows_avax": 0.0, "rewards_avax": 0.0}
    for (s0, r0, p0), (s1, r1, p1) in zip(usd_path, usd_path[1:]):
        f, w = (s1 - s0) * r1, s0 * (r1 - r0)
        out["price"] += s0 * r0 * (p1 - p0)
        out["flows"] += f * p1
        out["rewards"] += w * p1
        out["flows_avax"] += f
        out["rewards_avax"] += w
    return out


def staking_yield(rate, end, days=30, factor=3.0):
    """Yearly yield from the redemption rate over a fixed window, with abnormal days left out.

    A day is abnormal when the rate grew more than `factor` times the median daily growth of the window: rewards of one large
    validator can arrive on a single day. Returns (yield without them, yield with them, the abnormal days)."""
    ds = S.day_range(S.add_days(end, -days), end)
    if any(rate.get(d) is None for d in ds):
        return None, None, []
    g = [(b, math.log(rate[b] / rate[a])) for a, b in zip(ds, ds[1:])]
    m = median(x for _, x in g)
    odd = [d for d, x in g if x > factor * m]
    kept = [x for d, x in g if d not in odd]
    year = lambda v, n: (math.exp(v / n * 365) - 1) * 100    # noqa: E731
    return year(sum(kept), len(kept)), year(sum(x for _, x in g), len(g)), odd


def apy(rate_per_second):
    """Compound-style rate per second to a yearly percentage, compounded daily."""
    return None if rate_per_second is None else ((1 + rate_per_second * DAY) ** 365 - 1) * 100


def interest(b0, i0, b1, i1):
    """Interest that accrued on a market in one day, from its borrow index. Loans opened or repaid inside the day count for half of it."""
    if not i0 or not i1 or i1 < i0:
        return 0.0
    g = i1 / i0
    return (b0 * (g - 1) + b1 * (1 - 1 / g)) / 2


def deepest_pool(pools, min_avax, min_side=10):
    """(pool id, price, AVAX value) of the pool holding the most value, or None when every pool is below the threshold.
    A pool with less than min_side AVAX of value left on one side is skipped: its price has left the range where anyone trades."""
    best = None
    for k, (a, b, p) in pools.items():
        v = a * p + b
        if v >= min_avax and min(a * p, b) >= min_side and (best is None or v > best[2]):
            best = (k, p, v)
    return best


def rolling_sum(series, days_list, n):
    """Trailing n-day sum; None until n days exist or when one of them is missing."""
    out = {}
    for i, d in enumerate(days_list):
        w = days_list[max(0, i - n + 1):i + 1]
        out[d] = sum(series[x] for x in w) if len(w) == n and all(series.get(x) is not None for x in w) else None
    return out


def monthly(series, last_day):
    """Calendar-month totals. Only months that are complete at last_day are kept."""
    out = {}
    for d, v in series.items():
        if v is not None:
            out.setdefault(d[:7], []).append(v)
    full = {}
    for m, v in out.items():
        y, mo = int(m[:4]), int(m[5:7])
        nxt = f"{y + (mo == 12)}-{mo % 12 + 1:02d}-01"
        if len(v) == len(S.day_range(m + "-01", S.add_days(nxt, -1))) and S.add_days(nxt, -1) <= last_day:
            full[m] = sum(v)
    return dict(sorted(full.items()))


def gini_top(values, k):
    t = sum(values)
    return sum(sorted(values, reverse=True)[:k]) / t * 100 if t else None


def r(x, n=6):
    """Round to n significant digits; keeps JSON small without touching what a reader sees."""
    return None if x is None else float(f"{x:.{n}g}")


def cols(series_map, dates, digits=7):
    return {"dates": list(dates), **{k: [r(s.get(d), digits) for d in dates] for k, s in series_map.items()}}
