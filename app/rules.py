"""The payment decision. Pure functions of (facts, policy): no AI, no database, no clock.
The live run, the "what would change this" answers and the policy replay all call the same decide()."""
import copy, re
from datetime import date
from math import comb
from .money import inr, pct_of

DEFAULT_POLICY = {"version": 1, "pct": 2.0, "cap": 5_000_00, "approval_limit": 5_00_000_00, "vendor_pct": {}}

VERDICT = {"approve": "Approved", "hold": "Held for review", "return": "Return to vendor", "reject": "Rejected"}
ORDER = ["reject", "return", "hold"]

def nice(d):
    try: x = date.fromisoformat(d); return f"{x.day} {x:%b %Y}"
    except (TypeError, ValueError): return d or "no date"

def tolerance(facts, policy):
    pct = policy["vendor_pct"].get(facts.get("vendor_id"), policy["pct"])
    return min(pct_of(facts.get("tol_base") or 0, pct), policy["cap"]), pct

def _c(id, title, status, said, rule, effect=None, fix=None, patch=None, evidence=None):
    return dict(id=id, title=title, status=status, said=said, rule=rule, effect=effect, fix=fix, patch=patch, evidence=evidence or [])

def run_checks(f, policy):
    out = []
    # 1. the reading itself
    miss, unsure = f.get("missing") or [], f.get("unconfirmed") or []
    if miss:
        out.append(_c("reading", "Reading", "block", f"Missing from the invoice: {', '.join(miss)}.",
            "An invoice needs a number, a date and a total before it can be paid.", "return",
            f"The vendor sends an invoice that shows {', '.join(miss)}.", {"missing": []}, ["number", "date", "total"]))
    elif unsure:
        out.append(_c("reading", "Reading", "block", f"Could not confirm on the page: {', '.join(unsure)}.",
            "A key value must be found on the page, or read the same way twice.", "hold",
            f"A person confirms {', '.join(unsure)} against the document.", {"unconfirmed": []}))
    else:
        out.append(_c("reading", "Reading", "pass", "Every key value was found on the page.",
            "A key value must be found on the page, or read the same way twice."))
    # 2. arithmetic and tax
    if f.get("sum_gap"):
        out.append(_c("sums", "Arithmetic", "block", f"The invoice does not add up. It is out by {inr(abs(f['sum_gap']))}.",
            "Lines must add up to the subtotal, and subtotal plus tax to the total, within ₹1.", "return",
            "The vendor sends a corrected invoice that adds up.", {"sum_gap": 0}, ["subtotal", "total"]))
    else:
        out.append(_c("sums", "Arithmetic", "pass", f.get("sum_note") or "Lines, tax and total add up.",
            "Lines must add up to the subtotal, and subtotal plus tax to the total, within ₹1.", evidence=["subtotal", "total"]))
    if f.get("tax_problem"):
        out.append(_c("tax", "Tax", "block", f["tax_problem"], "GST rate must match the order. CGST and SGST apply within the state, IGST across states.",
            "return", "The vendor reissues the invoice with the right tax.", {"tax_problem": None}, ["tax"]))
    else:
        out.append(_c("tax", "Tax", "pass", f.get("tax_note") or "GST rate and type match the order.",
            "GST rate must match the order. CGST and SGST apply within the state, IGST across states.", evidence=["tax"]))
    # 3. vendor
    if f.get("vendor_problem"):
        out.append(_c("vendor", "Vendor", "block", f["vendor_problem"], "Only vendors on the approved list can be paid.", "hold",
            "Procurement approves this vendor, or corrects the vendor record.", {"vendor_problem": None}, ["vendor_name", "vendor_gstin"]))
    else:
        out.append(_c("vendor", "Vendor", "pass", f.get("vendor_note") or "Approved vendor.", "Only vendors on the approved list can be paid.",
            evidence=["vendor_name", "vendor_gstin"]))
    # 4. duplicate
    d = f.get("dup") or {}
    if d.get("verdict") == "duplicate":
        out.append(_c("duplicate", "Duplicate", "block", d["said"], "Same bill if the number matches once formatting is ignored and the amount matches, or if the amount and the service period both match.",
            "reject", "Nothing. This bill has already been handled.", None, ["number", "date", "period", "total"]))
    elif d.get("verdict") == "reused":
        out.append(_c("duplicate", "Duplicate", "block", d["said"], "An invoice number can be used once per vendor.", "hold",
            "The vendor confirms this is a different bill and gives it its own number.", {"dup": {}}, ["number"]))
    else:
        out.append(_c("duplicate", "Duplicate", "pass", d.get("said") or "Not seen before.",
            "Same bill if the number matches once formatting is ignored and the amount matches, or if the amount and the service period both match.",
            evidence=["number", "period"]))
    # 5. order and balance
    if f.get("po_problem"):
        out.append(_c("order", "Purchase order", "block", f["po_problem"], "Every payment needs an open order from the same vendor.", "hold",
            "Someone links this invoice to the right open order.", {"po_problem": None}, ["po"]))
    elif f.get("po") and d.get("verdict") == "duplicate":
        out.append(_c("balance", "Order balance", "skip", "Not checked. A duplicate is stopped whatever is left on the order.", "Skipped for duplicates."))
    elif f.get("po"):
        tol, pct = tolerance(f, policy)
        billed, allowed = f["billed"], f["allowed"]
        over = billed - allowed
        rule = f"Up to {pct:g}% of the order, and never more than {inr(policy['cap'])}: here, {inr(tol)}."
        if over > tol:
            most = allowed + tol
            raise_by = over - tol
            out.append(_c("balance", "Order balance", "block",
                f"{inr(billed)} billed, {inr(allowed)} {f['allowed_label']}. That is {inr(over)} over, and {inr(tol)} is allowed.", rule, "hold",
                (f"The vendor bills {inr(most)} or less before tax" + (f", or the order is raised by at least {inr(raise_by)}." if raise_by else ".")),
                {"billed": most}, ["po", "subtotal", "total"]))
        else:
            word = ("matches exactly" if over == 0 else f"{inr(over)} over, within the {inr(tol)} allowed" if over > 0 else f"{inr(-over)} will be left")
            out.append(_c("balance", "Order balance", "pass", f"{inr(billed)} billed, {inr(allowed)} {f['allowed_label']}: {word}.", rule,
                evidence=["po", "subtotal", "total"]))
        hi = f.get("overpriced")
        if hi:
            worst = max(hi, key=lambda x: x["over_pct"])
            if worst["over_pct"] > pct:
                out.append(_c("price", "Unit prices", "block", f"“{worst['desc']}” is billed at {inr(worst['unit'])} each. The order says {inr(worst['po_unit'])}.",
                    f"A unit price can be at most {pct:g}% above the order.", "hold", f"“{worst['desc']}” is billed at the order price of {inr(worst['po_unit'])}.",
                    {"overpriced": []}, ["lines"]))
            else:
                out.append(_c("price", "Unit prices", "pass", f"Highest is {worst['over_pct']:.1f}% above the order.", f"A unit price can be at most {pct:g}% above the order.", evidence=["lines"]))
    # 6. bank
    b = f.get("bank") or {}
    if b.get("state") == "changed":
        out.append(_c("bank", "Bank account", "block", f"The invoice asks for payment to an account ending {b['given']}. Our record for this vendor ends {b['on_file']}.",
            "A new account is confirmed by phone, on the number we already hold. This check cannot be relaxed.", "hold",
            f"Someone calls {b['phone']} (our record, not the invoice) and the vendor confirms the change.", {"bank": {"state": "match"}}, ["account"]))
    else:
        out.append(_c("bank", "Bank account", "pass", "No account shown, so payment uses the one on record." if b.get("state") == "absent" else f"Matches our record, ending {b.get('on_file', '')}.".replace(", ending .", "."),
            "A new account is confirmed by phone, on the number we already hold. This check cannot be relaxed.", evidence=["account"]))
    # 7. sign-off
    lim = policy["approval_limit"]
    if (f.get("total") or 0) > lim:
        out.append(_c("limit", "Sign-off", "block", f"{inr(f['total'])} is above the {inr(lim)} limit.", f"Anything above {inr(lim)} including tax needs a manager.",
            "hold", "A finance manager signs it off.", {"total": lim}, ["total"]))
    else:
        out.append(_c("limit", "Sign-off", "pass", f"{inr(f.get('total'))} is within the {inr(lim)} limit.", f"Anything above {inr(lim)} including tax needs a manager.", evidence=["total"]))
    return out

def decide(f, policy):
    checks = run_checks(f, policy)
    blocks = [c for c in checks if c["status"] == "block"]
    if not blocks:
        return "approve", checks
    return min((c["effect"] for c in blocks), key=ORDER.index), checks

def way_out(f, policy):
    """What would turn this into an approval. Each answer is proved by re-running the rules with it applied."""
    decision, checks = decide(f, policy)
    blocks = [c for c in checks if c["status"] == "block"]
    if not blocks:
        return None
    if any(c["patch"] is None for c in blocks):
        return dict(possible=False, conditions=[c["fix"] for c in blocks if c["patch"] is None], proved=False)
    g = copy.deepcopy(f)
    for c in blocks:
        g.update(copy.deepcopy(c["patch"]))
    return dict(possible=True, conditions=[c["fix"] for c in blocks], proved=decide(g, policy)[0] == "approve")

def headline(f, decision, checks):
    if decision == "approve":
        c = next((c for c in checks if c["id"] == "balance"), None)
        return c["said"] if c else "All checks passed."
    main = [c for c in checks if c["status"] == "block" and c["effect"] == decision]
    extra = sum(c["status"] == "block" for c in checks) - 1
    return main[0]["said"] + (f" {extra} other problem{'s' if extra > 1 else ''} found." if extra else "")

# ---------- duplicates ----------
def number_key(n):
    """INV/2026/0417, INV-2026-417A and inv 2026 417 all become INV.2026.417"""
    out = []
    for t in re.findall(r"[A-Z]+|\d+", (n or "").upper()):
        out.append(str(int(t)) if t.isdigit() else t)
    if len(out) > 1 and out[-1].isalpha() and len(out[-1]) == 1 and out[-2].isdigit():
        out.pop()
    return ".".join(out)

def find_duplicate(inv, seen):
    """inv/seen: number, total, date, period, sha. seen = earlier bills from the same vendor."""
    similar = None
    for s in sorted(seen, key=lambda s: s["date"], reverse=True):
        same_no = number_key(inv["number"]) and number_key(inv["number"]) == number_key(s["number"])
        same_total = inv["total"] is not None and inv["total"] == s["total"]
        p1, p2 = (inv.get("period") or "").lower(), (s.get("period") or "").lower()
        when = f"{s['number']}, dated {nice(s['date'])}"
        if inv.get("sha") and inv["sha"] == s.get("sha"):
            return dict(verdict="duplicate", of=s, said=f"This exact file was already processed as {when}.")
        if same_no and same_total:
            how = "the same number" if inv["number"] == s["number"] else f"“{inv['number']}” is “{s['number']}” written differently"
            return dict(verdict="duplicate", of=s, said=f"Already handled as {when}: {how}, for the same {inr(s['total'])}" + (f" and the same period, {s['period']}." if p1 and p1 == p2 else "."))
        if same_total and p1 and p1 == p2:
            return dict(verdict="duplicate", of=s, said=f"{when} already covers {s['period']} for the same {inr(s['total'])}.")
        if same_no and not same_total:
            return dict(verdict="reused", of=s, said=f"Number {s['number']} was already used on {nice(s['date'])}, for {inr(s['total'])} instead of {inr(inv['total'])}.")
        if same_total and similar is None:
            similar = s
    if similar:
        p = f" It covers {inv['period']}, not {similar['period']}." if inv.get("period") and similar.get("period") else ""
        return dict(verdict=None, of=similar, said=f"Same amount as {similar['number']}, but a different bill.{p}")
    return dict(verdict=None, said=f"Compared with {len(seen)} earlier bill{'s' if len(seen) != 1 else ''} from this vendor. No match.")

# ---------- choosing an order when the invoice names none ----------
_STOP = {"and", "for", "the", "of", "as", "per", "our", "to", "a"}
def _tok(s): return {w for w in re.findall(r"[a-z]{3,}", (s or "").lower()) if w not in _STOP}

def score_order(inv_text, billed, inv_date, po, remaining, policy):
    f = dict(tol_base=po["value"], vendor_id=po["vendor"])
    tol, _ = tolerance(f, policy)
    target = po["value"] if po["kind"] == "monthly" else remaining
    gap = abs(billed - target)
    amount = 50 if gap <= tol else max(0, round(50 * (1 - (gap - tol) / max(target, 1) * 5)))
    a, b = _tok(inv_text), _tok(po["title"] + " " + " ".join(l["desc"] for l in po["lines"]))
    words = round(30 * len(a & b) / max(len(a), 1))
    timing = 20 if inv_date and inv_date >= po["raised"] else 0
    return dict(po=po["number"], title=po["title"], target=target, gap=billed - target, score=amount + words + timing,
                parts=[["Amount", amount, 50], ["Description", words, 30], ["Date", timing, 20]])

AUTO_SCORE, AUTO_LEAD = 70, 15
def pick_order(cands):
    c = sorted(cands, key=lambda x: -x["score"])
    if not c or c[0]["score"] < 40:
        return "none", c
    if c[0]["score"] >= AUTO_SCORE and (len(c) == 1 or c[0]["score"] - c[1]["score"] >= AUTO_LEAD):
        return "sure", c
    return "ask", c

def one_sided(k, n):
    """Chance of k or more 'over' out of n if over and under were equally likely."""
    return sum(comb(n, i) for i in range(k, n + 1)) / 2 ** n
