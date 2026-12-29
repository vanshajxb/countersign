"""Policy replay: put past invoices back through decide() under a different policy and compare."""
import copy
from . import data
from .rules import decide, one_sided
from .money import inr

def _over(f): return (f["billed"] - f["allowed"]) if f.get("po") and f.get("billed") is not None and f.get("allowed") is not None else None

def compare(runs, now, new):
    cleared, held, touch_now, touch_new = [], [], 0, 0
    for r in runs:
        a, b = decide(r["facts"], now)[0], decide(r["facts"], new)[0]
        touch_now += a != "approve"; touch_new += b != "approve"
        if a == b: continue
        row = dict(id=r["id"], vendor=r["vendor"], number=r["number"], date=r["date"], over=_over(r["facts"]) or 0,
                   billed=r["facts"].get("billed"), human=r.get("human"))
        (cleared if b == "approve" else held if a == "approve" else []).append(row)
    let = sum(max(0, x["over"]) for x in cleared)
    by = {}
    for x in cleared: by[x["vendor"]] = by.get(x["vendor"], 0) + max(0, x["over"])
    top = max(by.items(), key=lambda kv: kv[1]) if by else None
    return dict(total=len(runs), reviews_now=touch_now, reviews_new=touch_new, cleared=cleared, held=held,
                extra_paid=let, caught=sum(max(0, x["over"]) for x in held),
                refused_slips=[x for x in cleared if x["human"] == "refused"],
                top_vendor=top[0] if top else None, top_share=(top[1] / let if top and let else 0))

def patterns(runs):
    by = {}
    for r in runs:
        o = _over(r["facts"])
        f = r["facts"]
        if o is None or not f.get("tol_base") or (f.get("dup") or {}).get("verdict") == "duplicate": continue
        if f["allowed"] != f["tol_base"] or abs(o) > 0.05 * f["tol_base"]: continue     # part-bills and large disputes are not price drift
        by.setdefault(r["vendor"], []).append(dict(pct=100 * o / f["tol_base"], over=o, number=r["number"], date=r["date"], id=r["id"], human=r.get("human")))
    out = []
    for v, pts in by.items():
        ups, downs = sum(p["over"] > 0 for p in pts), sum(p["over"] < 0 for p in pts)
        n = ups + downs
        chance = one_sided(ups, n) if n else 1
        out.append(dict(vendor=v, vendor_id=next(k for k, x in data.VENDORS.items() if x["name"] == v), points=pts, over=ups, under=downs, exact=len(pts) - n,
                        chance=chance, paid_over=sum(p["over"] for p in pts if p["over"] > 0 and p["human"] != "refused"), flagged=n >= 6 and chance < 0.01))
    return sorted(out, key=lambda x: (-x["flagged"], -x["paid_over"]))

def advise(runs, now):
    small = []
    own = {data.VENDORS[k]["name"] for k in now["vendor_pct"]}      # vendors that already have their own rule
    for r in runs:
        if not r.get("human") or r["vendor"] in own: continue
        d, checks = decide(r["facts"], now)
        blocks = [c["id"] for c in checks if c["status"] == "block"]
        o, base = _over(r["facts"]), r["facts"].get("tol_base")
        if d == "hold" and blocks and r["facts"].get("allowed") == base and set(blocks) <= {"balance", "price"} and base and 100 * o / base <= 5:
            small.append((r, 100 * o / base, o))
    ok = [s for s in small if s[0].get("human") == "approved"]
    pats = patterns(runs)
    res = dict(small=len(small), approved=len(ok), patterns=pats, obvious=None, better=None, verdict="nothing")
    if len(ok) < 3: return res
    need_pct, need_cap = max(s[1] for s in ok), max(s[2] for s in ok)
    pct = now["pct"]
    while pct < need_pct: pct += 0.5
    cap = now["cap"]
    while cap < need_cap: cap += 1_000_00
    obvious = {**copy.deepcopy(now), "pct": pct, "cap": cap}
    o = compare(runs, now, obvious)
    res["obvious"] = dict(policy=obvious, result=o)
    flagged = [p for p in pats if p["flagged"] and p["vendor"] not in own]
    if flagged and o["top_vendor"] == flagged[0]["vendor"] and o["top_share"] >= 0.5:
        f = flagged[0]
        better = copy.deepcopy(now); better["vendor_pct"][f["vendor_id"]] = 0
        res.update(verdict="review_vendor", vendor=f, better=dict(policy=better, result=compare(runs, now, better)))
    elif o["refused_slips"]: res["verdict"] = "risky"
    else: res["verdict"] = "adopt"
    return res
