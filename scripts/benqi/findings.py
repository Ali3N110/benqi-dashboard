"""Text of the main answer and the findings. Every word that depends on a number follows the number, so a reversal in the data
reverses the sentence. Findings describe changes and never name a cause."""
from datetime import date

FLAT = 1.0                                                    # changes smaller than this (percent) are called flat


def m(x, d=2):
    """12345678 -> 12.35M, always without a sign."""
    x = abs(x)
    for lim, s in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if x >= lim:
            return f"{x / lim:.{d}f}{s}"
    return f"{x:.0f}"


def usd(x, d=1):
    return "$" + m(x, d)


def day(d):
    """'2026-04-20' -> 'April 20, 2026'."""
    x = date.fromisoformat(d)
    return f"{x:%B} {x.day}, {x.year}"


def way(p, up="up", down="down", flat="flat"):
    return flat if abs(p) < FLAT else up if p > 0 else down


def moved(p, d=1):
    """'fell 4.2%', 'rose 4.2%' or 'was almost unchanged (+0.3%)'."""
    return f"was almost unchanged ({p:+.1f}%)" if abs(p) < FLAT else f"{'rose' if p > 0 else 'fell'} {abs(p):.{d}f}%"


def pct(a, b):
    return (b / a - 1) * 100 if a else 0.0


def flow_pct(c):
    return c["flows_avax"] / c["avax0"] * 100


def answer(ctx):
    """One-line verdict and one sentence. Net flows of AVAX decide it: rewards and price are left out on purpose."""
    c = {x["days"]: x for x in ctx["changes"]}
    y, q = c[365], c[30]
    fy, fq = flow_pct(y), flow_pct(q)
    a, b = way(fy, "growing", "shrinking"), way(fq, "growing", "shrinking")
    if a == b:
        v = {"growing": "Growing without price", "shrinking": "Shrinking, even without price", "flat": "Flat without price"}[a]
    else:
        long = {"growing": "Larger than a year ago", "shrinking": "Smaller than a year ago", "flat": "Level with a year ago"}[a]
        v = long + {"growing": ", growing again in the last 30 days", "shrinking": ", shrinking in the last 30 days", "flat": ", flat in the last 30 days"}[b]
    s = (f"In one year {'new stakes exceeded unstake requests' if y['flows_avax'] > 0 else 'unstake requests exceeded new stakes'} by {m(y['flows_avax'])} AVAX ({abs(fy):.1f}% of the starting stake), rewards added {m(y['rewards_avax'])}, "
         f"and AVAX staked {moved(pct(y['avax0'], y['avax1']))}. In USD it {moved(pct(y['usd0'], y['usd1']), 0)}. "
         f"BENQI's delegations are {ctx['share_d']:.1f}% of all AVAX delegated on Avalanche.")
    return v, s


def build(ctx):
    c = {x["days"]: x for x in ctx["changes"]}
    y, q, out = c[365], c[30], []
    d = y["usd1"] - y["usd0"]
    part = {k: y[k] for k in ("price", "flows", "rewards")}
    big = max(part, key=lambda k: abs(part[k]))
    name = {"price": "the AVAX price", "flows": "net flows", "rewards": "rewards"}
    sg = lambda v: ("+" if v >= 0 else "-") + usd(v)          # noqa: E731
    out.append({"id": "price", "title": f"The largest part of the one-year USD change is {name[big]}",
                "text": f"AVAX staked through BENQI went from {usd(y['usd0'])} to {usd(y['usd1'])} ({sg(d)}). Price: {sg(y['price'])}. Net flows: {sg(y['flows'])}. Rewards: {sg(y['rewards'])}."})
    out.append({"id": "flows", "title": f"Net {'inflow' if q['flows_avax'] > 0 else 'outflow'} of {m(q['flows_avax'], 0)} AVAX in 30 days",
                "text": f"That is {flow_pct(q):+.1f}% of the stake 30 days earlier. Rewards added {m(q['rewards_avax'], 0)} AVAX. AVAX staked {moved(pct(q['avax0'], q['avax1']))} to {m(ctx['stake'])}, "
                        + (f"its highest day so far." if ctx["peak"] == ctx["day"] else f"{abs(pct(ctx['peak_v'], ctx['stake'])):.1f}% below its peak of {m(ctx['peak_v'])} on {day(ctx['peak'])}.")})
    out.append({"id": "share", "title": f"{ctx['share_d']:.1f}% of delegated AVAX, {ctx['share_t']:.1f}% of all stake",
                "text": f"BENQI delegates to {ctx['validators']} validators, and the ten largest receive {ctx['top10']:.0f}% of it. Delegating to a validator is not the same as running it."})
    r = (ctx["queue"]["after"] or {}).get("ready")
    if r and r["max"] < 2.05:
        out.append({"id": "queue", "title": "Unstaking takes 2 days since the new queue, against a fixed 15 before",
                    "text": f"All {r['n']:,} requests measured since November 25, 2026 could be claimed at the 2-day minimum, because the contract held enough AVAX each time. "
                            f"The wait can grow if it does not. {m(ctx['queue']['waiting'], 0)} AVAX is waiting or ready to claim now."})
    elif r:
        out.append({"id": "queue", "title": f"Median wait to unstake: {r['median']:.1f} days, against a fixed 15 before",
                    "text": f"Nine in ten requests since the new queue could be claimed within {r['p90']:.1f} days, and the longest took {r['max']:.1f}. Based on {r['n']:,} requests; {m(ctx['queue']['waiting'], 0)} AVAX is waiting now."})
    out.append({"id": "lending", "title": f"Lending deposits {moved(y['dep_const'], 0)} in a year at constant prices",
                "text": f"Token amounts are valued at today's prices on both dates. In USD the same deposits {moved(y['dep_usd'], 0)}. Loans at constant prices {moved(y['loans_const'], 0)}, to {usd(ctx['debt'])}. One address owes {ctx['top_loan']:.0f}% of all loans."})
    if ctx["fees30"] and ctx["rev30"] is not None:
        t = f"The protocol kept {usd(ctx['rev30'])} of it ({ctx['rev30'] / ctx['fees30'] * 100:.0f}%). The rest went to stakers and lenders."
        if ctx["fees30_prev"]:
            t += f" Fees {moved(pct(ctx['fees30_prev'], ctx['fees30']), 0)} from the 30 days before."
        out.append({"id": "fees", "title": f"{usd(ctx['fees30'])} in fees over 30 days", "text": t})
    return out
