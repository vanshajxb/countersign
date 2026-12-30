"""The process: eight stages, each saved as it finishes. Only stage 2 uses AI, and only to read."""
import difflib, hashlib, os, threading, time, traceback, uuid
from datetime import date, datetime, timedelta, timezone
from . import data, db, reader, rules
from .money import inr

PACE = float(os.getenv("STAGE_PACE_SECONDS", "0.45"))      # minimum time each stage stays on screen, so people can follow
STAGES = [("intake", "Open the file"), ("read", "Read the invoice"), ("verify", "Check the reading"), ("vendor", "Identify the vendor"),
          ("order", "Find the purchase order"), ("control", "Run the payment checks"), ("decide", "Decide"), ("act", "Prepare the next step")]
_slots = threading.Semaphore(int(os.getenv("MAX_PARALLEL_RUNS", "3")))
now = lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")

CLOSED = {h["po"] for h in data.HISTORY} - set(data.POS)
def today(): return max(data.TODAY, (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).date()).isoformat()     # India time

class Pause(Exception): pass

# ---------- workspace: every visitor gets a private copy, so two people testing never collide ----------
def ensure(space):
    if db.q("SELECT 1 FROM spaces WHERE id=?", space):
        db.q("UPDATE spaces SET used=CURRENT_TIMESTAMP WHERE id=?", space); return
    def go():
        db.q("INSERT INTO spaces(id,policy) VALUES(?,?)", space, __import__("json").dumps(rules.DEFAULT_POLICY))
        seen = {}
        for h in data.HISTORY: db.save(_past(space, h, seen))
    with db._lock:
        if not db.q("SELECT 1 FROM spaces WHERE id=?", space): db.tx(go)
    old = db.q("SELECT id FROM spaces ORDER BY used DESC LIMIT -1 OFFSET 300")
    for (i,) in old: db.wipe(i)

def _past(space, h, seen):
    v = data.VENDORS[h["vendor"]]; rate = data.HISTORY_TAX.get(h["vendor"], 18)
    total = h["billed"] + round(h["billed"] * rate / 100)
    inv = dict(number=h["number"], date=h["date"], period=h["period"], total=total, sha=None)
    monthly = h["po"] == "PO-2012"
    f = dict(vendor_id=v["id"], po=h["po"], billed=h["billed"], allowed=h["allowed"], tol_base=h["base"], total=total,
             allowed_label="agreed per month" if monthly else f"left on {h['po']}", bank=dict(state="match", on_file=v["account"][-4:]),
             dup=rules.find_duplicate(inv, seen.get(v["id"], [])), vendor_note=f"{v['name']}, approved.")
    if h["special"] == "bank": f["bank"] = dict(state="changed", given="7719", on_file=v["account"][-4:], phone=v["phone"])
    d, checks = rules.decide(f, rules.DEFAULT_POLICY)
    seen.setdefault(v["id"], []).append(inv)
    return dict(id="h" + uuid.uuid4().hex[:10], space=space, source="history", sample=None, title=None, filename=None, edits=[], created=h["date"] + "T09:30:00+00:00",
                state="done", stages=[], decision=d, headline=rules.headline(f, d, checks), checks=checks, facts=f, way_out=rules.way_out(f, rules.DEFAULT_POLICY),
                human=(dict(action=h["human"], note="Sample history", at=h["date"]) if h["human"] else None), policy_version=1, superseded=False,
                vendor=v["name"], number=h["number"], total=total, date=h["date"], period=h["period"], sha=None, po=h["po"], pages=0, reader=None)

def on_ledger(r): return not r["superseded"] and r["state"] == "done" and (r["decision"] == "approve" or (r.get("human") or {}).get("action") == "approved")

def po_balance(space, po, period="", skip=None):
    used = [r for r in db.runs(space) if on_ledger(r) and r["po"] == po["number"] and r["id"] != skip and r["facts"].get("billed")]
    if po["kind"] == "monthly": used = [r for r in used if rules.same_period(r.get("period"), period)]
    return po["value"] - sum(r["facts"]["billed"] for r in used), used

# ---------- starting and resuming ----------
def start(space, blob, filename, source, sample=None, title=None, edits=None, mime="application/pdf", keep=False):
    if sample and not keep:
        for r in db.runs(space):
            if r["sample"] == sample and not r["superseded"]: r["superseded"] = True; db.save(r)
    run = dict(id=uuid.uuid4().hex[:12], space=space, source=source, sample=sample, title=title, filename=filename, edits=edits or [], created=now(), state="running",
               stages=[dict(key=k, title=t, status="waiting", said="", rows=[], ms=None) for k, t in STAGES], decision=None, headline=None, checks=[], facts={}, way_out=None,
               human=None, policy_version=None, superseded=False, vendor=None, number=None, total=None, date=None, period=None, sha=hashlib.sha256(blob).hexdigest(), po=None,
               pages=0, reader=None, reading=None, boxes={}, choices=None, output=None)
    db.q("INSERT INTO files VALUES(?,?,?,?)", run["id"], space, mime, blob)
    db.save(run)
    threading.Thread(target=_work, args=(run, blob, 0), daemon=True).start()
    return run

def choose(run, po):
    s = run["stages"][4]
    run["choices"]["picked"] = po or "none"; run["state"] = "running"
    if po:
        run["po"] = po; s.update(status="ok", said=f"{po}, chosen by a reviewer.")
    else:
        run["facts"]["po_problem"] = "The reviewer said none of the open orders fits."; s.update(status="flag", said="Reviewer: none of these orders fits.")
    db.save(run)
    blob = db.q("SELECT blob FROM files WHERE run=?", run["id"])[0][0]
    threading.Thread(target=_work, args=(run, blob, 5), daemon=True).start()

def _work(run, blob, first):
    with _slots:
        ctx = dict(blob=blob, policy=db.policy(run["space"]))
        if first: ctx["vendor"] = data.VENDORS.get(run["facts"].get("vendor_id"))
        for i in range(first, len(STAGES)):
            s = run["stages"][i]; s["status"] = "running"; db.save(run); t = time.perf_counter()
            try:
                status, said, rows = FN[i](run, ctx)
                s.update(status=status, said=said, rows=rows)
            except Pause as p:
                s.update(status="ask", said=str(p), ms=int((time.perf_counter() - t) * 1000)); run["state"] = "paused"; db.save(run); return
            except Exception as e:
                traceback.print_exc(); s.update(status="flag", said="This step stopped unexpectedly. Nothing was approved. Run the invoice again.", ms=0); run["state"] = "failed"; run["headline"] = f"Stopped at “{s['title']}”. Nothing was approved."; db.save(run); return
            took = time.perf_counter() - t; s["ms"] = int(took * 1000)
            time.sleep(max(0, PACE - took)); db.save(run)
            if ctx.get("stop") and i < 5:                     # unreadable: go straight to the decision
                for j in range(i + 1, 5): run["stages"][j].update(status="skip", said="Skipped. There is nothing reliable to check.")
                for j in (5, 6, 7):
                    st, said, rows = FN[j](run, ctx); run["stages"][j].update(status=st, said=said, rows=rows, ms=0)
                break
        run["state"] = "done"; db.save(run)

# ---------- the eight stages. Each returns (status, one sentence, detail rows) ----------
def s_intake(run, ctx):
    try: pages, words, scan = reader.open_document(ctx["blob"])
    except ValueError as e:
        ctx["stop"] = True; ctx["words"] = []; run["facts"]["missing"] = ["a readable document"]; return "flag", str(e), []
    for n, png in enumerate(pages): db.q("INSERT OR REPLACE INTO pages VALUES(?,?,?,?)", run["id"], n, run["space"], png)
    run["pages"] = len(pages); ctx.update(words=words, scan=scan); run["scan"] = scan
    said = ("Scanned image. Recognised " if scan else "Digital PDF. Found ") + f"{len(words)} words on {len(pages)} page{'s' if len(pages) > 1 else ''}."
    return "ok", said, [["File", run["filename"]], ["Type", "Scan or photo" if scan else "Digital, text can be selected"], ["Fingerprint", run["sha"][:16]]]

def s_read(run, ctx):
    key, tried, got = os.getenv("GEMINI_API_KEY", "").strip(), [], None
    ctx["second"] = reader.builtin(ctx["words"]); ctx["models"] = []
    if key: run["reader"], got, tried, ctx["models"] = reader.fastest(ctx["blob"], key)
    if not got: got = ctx["second"]; run["reader"] = "built-in reader"
    run["reading"] = got
    if not any(got[k] for k in ("number", "total", "vendor_name")) or (len(ctx["words"]) < 5 and run["reader"] == "built-in reader"):
        ctx["stop"] = True; run["facts"]["missing"] = ["any invoice details"]
        if len(ctx["words"]) >= 5: ctx["why"] = "This does not look like an invoice, so nothing was guessed."
        return "flag", "No invoice could be read from this file.", [["Read by", run["reader"]]] + [["Tried", t] for t in tried]
    n = sum(1 for k in ("vendor_name", "vendor_gstin", "number", "date", "po", "period", "account", "total") if got[k])
    rows = [["Read by", run["reader"]]] + [["Tried first", t] for t in tried] + _fields(got)
    said = f"{'Built-in reader' if run['reader'] == 'built-in reader' else 'Gemini'} found {n} key fields and {len(got['lines'])} line{'s' if len(got['lines']) != 1 else ''}."
    if tried: said += " It stepped in because Gemini was busy or slow." if run["reader"] == "built-in reader" else " A backup model answered, because the first was busy."
    return "ok", said, rows

def _fields(r):
    tx = ", ".join(f"{x['type']} {x['rate']:g}%" + (f" {inr(x['amount'])}" if x["amount"] is not None else "") for x in r["taxes"])
    return [["Vendor", r["vendor_name"]], ["Vendor GSTIN", r["vendor_gstin"]], ["Invoice number", r["number"]], ["Date", r["date"]], ["PO number", r["po"]], ["Service period", r["period"]],
            ["Before tax", inr(r["subtotal"])], ["Tax", tx or None], ["Total", inr(r["total"])], ["Bank account", r["account"]]] + [["Line", l["desc"] + (f", {l['qty']:g} x {inr(l['unit'])}" if l["qty"] and l["unit"] else "")] for l in r["lines"]]

KEYS = [("number", "the invoice number"), ("date", "the date"), ("total", "the total"), ("account", "the bank account")]
def s_verify(run, ctx):
    r, f, w = run["reading"], run["facts"], ctx["words"]; b = reader.locate(w, r); second = ctx["second"]; rows, unsure = [], []
    def unproved(x, bx): return [k for k, _ in KEYS if x.get(k) and not bx.get(k) and x[k] != second.get(k)]
    if run["reader"] != "built-in reader" and unproved(r, b) and ctx["models"]:       # one more try with another model
        m = ctx["models"].pop(0)
        try:
            again = reader.gemini(ctx["blob"], m, os.getenv("GEMINI_API_KEY", "").strip(), 8); b2 = reader.locate(w, again)
            for k in unproved(r, b):
                if again.get(k) and (b2.get(k) or (ctx["scan"] and again[k] == r[k])):
                    rows.append([f"Second reading by {m}", f"{k}: {again[k] if k != 'total' else inr(again[k])}"]); r[k] = again[k]; b[k] = b2.get(k) or b.get(k); ctx.setdefault("agreed", set()).add(k)
        except reader.Unavailable: pass
    run["boxes"] = {k: v for k, v in b.items() if v}
    for k, label in KEYS:
        if not r.get(k): continue
        how = "found on the page" if b.get(k) else "same in two readings" if r[k] == second.get(k) or k in ctx.get("agreed", ()) else None
        rows.append([label[4:].capitalize(), how or "not found on the page"])
        if not how: unsure.append(label)
    f["missing"] = [l for k, l in KEYS[:3] if r.get(k) in (None, "")]; f["unconfirmed"] = unsure
    # does the invoice agree with itself?
    amts = [l["amount"] for l in r["lines"]]; lines = sum(amts) if amts and all(a is not None for a in amts) else None
    pairs = {"CGST", "SGST"} & {x["type"] for x in r["taxes"]}
    rate = sum(x["rate"] for x in r["taxes"]); tax = sum(x["amount"] for x in r["taxes"]) if r["taxes"] and all(x["amount"] is not None for x in r["taxes"]) else None
    total, sub = r["total"], r["subtotal"]; gap = 0; note = None
    if sub is None and lines is not None and lines != total: sub = lines
    if sub is None and total is not None:
        sub = round(total * 100 / (100 + rate)) if rate else total
        note = f"Tax is inside the total. {inr(total)} less {rate:g}% GST is {inr(sub)} before tax." if rate else None
    elif total is not None:
        if lines is not None and abs(lines - sub) > 100: gap = sub - lines
        elif abs(sub + (tax or 0) - total) > 100: gap = total - sub - (tax or 0)
        note = f"{inr(sub)} plus {inr(tax or 0)} tax is {inr(total)}." if not gap else None
    f.update(billed=sub, total=total, sum_gap=gap, sum_note=note, tax_rate=rate, tax_types=sorted({x["type"] for x in r["taxes"]}), tax_amount=tax)
    run.update(number=r["number"], total=total, date=r["date"], period=r["period"])
    rows.append(["Arithmetic", note or f"Out by {inr(abs(gap))}"])
    g = r.get("vendor_gstin")
    if g: rows.append(["Tax ID check digit", "valid" if data.gstin_valid(g) else "does not compute, so the name is used as well"])
    if f["missing"]: return "flag", f"Missing: {', '.join(f['missing'])}.", rows
    if unsure: return "flag", f"Could not confirm {', '.join(unsure)}.", rows
    if gap: return "flag", f"The invoice does not add up. Out by {inr(abs(gap))}.", rows
    return "ok", "Key values confirmed. " + (note or ""), rows

def s_vendor(run, ctx):
    r, f = run["reading"], run["facts"]; name = (r["vendor_name"] or "").strip(); by_id = next((v for v in data.VENDORS.values() if v["gstin"] == r["vendor_gstin"]), None)
    like = lambda v: max(difflib.SequenceMatcher(None, name.lower(), n.lower()).ratio() for n in [v["name"], *v["aliases"]])
    best = max(data.VENDORS.values(), key=like); sim = like(best); v = by_id or (best if sim >= 0.85 else None); ctx["vendor"] = v
    run["vendor"] = v["name"] if v else name or "Unknown vendor"
    rows = [["On the invoice", name], ["GSTIN on the invoice", r["vendor_gstin"]], ["In our records", v["name"] if v else "no match"]]
    if not v:
        f["vendor_problem"] = f"“{name or 'This vendor'}” is not on the approved vendor list."; return "flag", f["vendor_problem"], rows + [["Closest name", f"{best['name']} ({sim:.0%} alike)"]]
    f["vendor_id"] = v["id"]
    if by_id and name and like(by_id) < 0.5:
        f["vendor_problem"] = f"The tax ID belongs to {v['name']}, but the invoice is from “{name}”."; return "flag", f["vendor_problem"], rows
    if r["vendor_gstin"] and not by_id and data.gstin_valid(r["vendor_gstin"]):
        f["vendor_problem"] = f"The name matches {v['name']}, but the tax ID {r['vendor_gstin']} is not theirs."; return "flag", f["vendor_problem"], rows
    f["vendor_note"] = f"{v['name']}, approved. Matched by {'tax ID' if by_id else 'name, because the tax ID was unreadable' if run.get('scan') else 'name'}."
    return "ok", f["vendor_note"], rows

def s_order(run, ctx):
    r, f, v = run["reading"], run["facts"], ctx["vendor"]
    if not v: f["po_problem"] = "No order can be matched until the vendor is known."; return "skip", f["po_problem"], []
    ref = reader._n(r["po"] or ""); po = next((p for n, p in data.POS.items() if ref and (reader._n(n) == ref or reader._n(n)[2:] == ref)), None)
    if po:
        if po["vendor"] != v["id"]:
            f["po_problem"] = f"{po['number']} belongs to {data.VENDORS[po['vendor']]['name']}, not {v['name']}."; return "flag", f["po_problem"], [["On the invoice", r["po"]]]
        run["po"] = po["number"]; return "ok", f"{po['number']}, as printed on the invoice: {po['title']}.", _porows(run, po)
    if f["billed"] is None:
        f["po_problem"] = "No order can be matched, because the invoice shows no amount."; return "skip", f["po_problem"], []
    text = " ".join(l["desc"] for l in r["lines"])
    cands = [rules.score_order(text, f["billed"] or 0, r["date"], p, po_balance(run["space"], p, r["period"])[0], ctx["policy"]) for p in data.POS.values() if p["vendor"] == v["id"]]
    how, cands = rules.pick_order(cands); typed = next((n for n in CLOSED if ref and reader._n(n) == ref), None)
    lead = f"{typed} is already closed. " if typed else f"{r['po']} is not one of our orders. " if r["po"] else "No order number on the invoice. "
    if how == "sure" and r["po"]: how = "ask"                # the invoice names a different order, so a good fit is a suggestion, not an answer
    rows = [[f"{c['po']}, {c['title']}", f"{c['score']} of 100 (" + ", ".join(f"{a.lower()} {x}/{m}" for a, x, m in c["parts"]) + ")"] for c in cands]
    if how == "sure":
        run["po"] = cands[0]["po"]; return "ok", f"{lead}{cands[0]['po']} is the clear match.", rows
    if how == "none" or not cands:
        f["po_problem"] = f"{lead}None of this vendor's open orders is close."; return "flag", f["po_problem"], rows
    run["choices"] = dict(options=cands[:3], lead=lead.strip(), billed=f["billed"])
    run["stages"][4]["rows"] = rows
    raise Pause(f"{lead}{len(cands[:3])} orders could fit. Someone needs to choose." if len(cands) > 1 else f"{lead}{cands[0]['po']} might fit. Someone needs to confirm.")

def _porows(run, po):
    left, used = po_balance(run["space"], po, run.get("period"), run["id"])
    return [["Order value", inr(po["value"]) + (" a month" if po["kind"] == "monthly" else "")]] + [[f"Billed on {u['number']}", inr(u["facts"]["billed"])] for u in reversed(used)] + [["Left for this month" if po["kind"] == "monthly" else "Left to bill", inr(left)]]

def s_control(run, ctx):
    r, f, v = run["reading"] or {}, run["facts"], ctx.get("vendor"); po = data.POS.get(run["po"]) if run["po"] else None
    f["po"] = run["po"]; f["dup"] = {}
    f.update(today=today(), date=run["date"], period=run["period"], po_raised=po["raised"] if po else None, monthly=bool(po and po["kind"] == "monthly"))
    if v:
        seen = [dict(number=x["number"], date=x["date"] or "", period=x["period"], total=x["total"], sha=x["sha"]) for x in db.runs(run["space"])
                if x["vendor"] == v["name"] and x["id"] != run["id"] and not x["superseded"] and x["state"] == "done" and x["decision"] not in ("reject", "return")]
        f["dup"] = rules.find_duplicate(dict(number=run["number"], date=run["date"], period=run["period"], total=run["total"], sha=run["sha"]), seen)
        a = r.get("account")
        f["bank"] = dict(state="absent") if not a else dict(state="match", on_file=a[-4:]) if a == v["account"] else dict(state="changed", given=a[-4:], on_file=v["account"][-4:], phone=v["phone"])
        if po:
            want = ["CGST", "SGST"] if v["state"] == data.BUYER["state"] else ["IGST"]; where = "the same state as us" if len(want) == 2 else "another state"
            if not f["tax_types"]: f["tax_problem"] = f"No GST is shown. The order expects {po['tax_rate']}%."
            elif abs(f["tax_rate"] - po["tax_rate"]) > 0.01: f["tax_problem"] = f"GST is charged at {f['tax_rate']:g}%. The order says {po['tax_rate']}%."
            elif f["tax_types"] != want: f["tax_problem"] = f"{v['name']} is in {where}, so the tax should be {' and '.join(want)}, not {' and '.join(f['tax_types'])}."
            elif f["tax_amount"] is not None and abs(f["tax_amount"] - round(f["billed"] * f["tax_rate"] / 100)) > 100 and not f["sum_gap"]: f["tax_problem"] = f"{f['tax_rate']:g}% of {inr(f['billed'])} is {inr(round(f['billed'] * f['tax_rate'] / 100))}, but {inr(f['tax_amount'])} is charged."
            else: f["tax_note"] = f"{' and '.join(want)}, {f['tax_rate']:g}%. Right for a vendor in {where}."
            left, used = po_balance(run["space"], po, run["period"], run["id"])
            f.update(allowed=max(left, 0), tol_base=po["value"], allowed_label=f"{'left' if used else 'agreed'} for {run['period'] or 'the month'}" if po["kind"] == "monthly" else f"left on {po['number']}")
            hi = []
            for l in r.get("lines", []):
                if not l["unit"]: continue
                p = max(po["lines"], key=lambda x: difflib.SequenceMatcher(None, x["desc"].lower(), l["desc"].lower()).ratio())
                if difflib.SequenceMatcher(None, p["desc"].lower(), l["desc"].lower()).ratio() > 0.6:
                    hi.append(dict(desc=l["desc"], unit=l["unit"], po_unit=p["unit"], over_pct=100 * (l["unit"] - p["unit"]) / p["unit"]))
            f["overpriced"] = hi
    if ctx.get("stop"):
        run["checks"] = [rules.run_checks(f, ctx["policy"])[0]]; return "flag", "Stopped. The document could not be read.", []
    if not v: f["bank"] = dict(state="absent")
    run["checks"] = rules.run_checks(f, ctx["policy"]); n = sum(c["status"] == "block" for c in run["checks"])
    return ("flag" if n else "ok"), (f"{n} of {len(run['checks'])} checks {'need' if n > 1 else 'needs'} attention." if n else f"All {len(run['checks'])} checks passed."), []

def s_decide(run, ctx):
    f, p = run["facts"], ctx["policy"]
    if ctx.get("stop"):
        run.update(decision="return", headline=ctx.get("why", "The document could not be read, so nothing was guessed."), policy_version=p["version"], vendor=run["vendor"] or "Unknown vendor",
                   way_out=dict(possible=True, conditions=["The vendor sends a clear PDF or scan of the invoice."], proved=False))
        return "flag", "Return to vendor.", []
    d, checks = rules.decide(f, p); run.update(decision=d, checks=checks, headline=rules.headline(f, d, checks), way_out=rules.way_out(f, p), policy_version=p["version"])
    return ("ok" if d == "approve" else "flag"), f"{rules.VERDICT[d]}. Decided by fixed rules, policy version {p['version']}. No AI in this step.", [["Order of priority", "Reject, then return, then hold. Approve only if nothing is flagged."]]

def s_act(run, ctx):
    run["output"] = prepare(run)
    return "ok", {"payment": "Payment entry prepared. Nothing is paid automatically.", "email": "Reply to the vendor drafted. Nothing is sent automatically.", "call": "Call script prepared. The vendor is not emailed."}[run["output"]["type"]], []

def payment(run):
    v = next((x for x in data.VENDORS.values() if x["name"] == run["vendor"]), None)
    due = (date.fromisoformat(run["date"]) + timedelta(days=30)).isoformat() if run["date"] else None
    return dict(type="payment", rows=[["Pay", run["vendor"]], ["Amount", inr(run["total"])], ["To account on record", "ending " + v["account"][-4:] if v else None], ["Due", rules.nice(due) if due else None], ["Against", run["po"]], ["Reference", run["number"]]])

def prepare(run):
    d, f = run["decision"], run["facts"]; v = data.VENDORS.get(f.get("vendor_id")); blocks = {c["id"]: c for c in run["checks"] if c["status"] == "block"}
    if d == "approve": return payment(run)
    if "bank" in blocks and d != "reject":
        b = f["bank"]
        return dict(type="call", to=f"{v['name']}, {b['phone']} (from our records)", body=f"1. Call {b['phone']}. Do not use any number or email printed on this invoice.\n2. Ask for the accounts contact and quote invoice {run['number']}.\n3. Ask them to read out the account they want paid. Do not read it to them first.\n4. If they did not ask for a change, treat this as attempted fraud and tell the finance head.\n5. If they did, update the vendor record first, then release this invoice.",
                    note="No email is drafted, because the sender's mailbox may be the problem.")
    no = run["number"] or "your recent invoice"; hi = f"Hello {v['name']} accounts team," if v else "Hello,"
    if d == "reject":
        o = f["dup"].get("of") or {}; text = f"We received invoice {no} for {inr(run['total'])}. It matches {o.get('number')}, dated {rules.nice(o.get('date'))}, which we already have, so we will not process it again.\n\nIf this is for separate work, please send an invoice with a new number and the dates it covers."
    elif d == "return":
        why = " ".join(c["said"] for c in run["checks"] if c["status"] == "block" and c["effect"] == "return"); text = f"We could not process {('invoice ' + no) if run['number'] else 'the invoice you sent'}. {why}\n\nPlease send a corrected copy and we will pick it up straight away. The due date will be kept where possible."
    elif "balance" in blocks:
        text = f"Thank you for invoice {no}. It bills {inr(f['billed'])} before tax, but {('only ' + inr(f['allowed'])) if f['allowed'] else 'nothing'} is {f['allowed_label']}, so it is {inr(f['billed'] - f['allowed'])} over.\n\nCould you check the quantities? If the extra amount was agreed with someone here, please tell us who, so the order can be updated. Otherwise, please send a credit note for the difference. The invoice is on hold until then."
    elif "dates" in blocks:
        return dict(type="email", to=f"Whoever raised {run['po']}", subject=f"Invoice {no}: please explain the dates", body=f"Hello,\n\nInvoice {no} from {run['vendor']} for {inr(run['total'])} is on hold. {blocks['dates']['said']}\n\nPlease tell us what happened, and who agreed the purchase. We will release or return the invoice after that.\n\nThank you,\nAccounts payable", note="Not sent. This one goes to a colleague, not the vendor.")
    elif "price" in blocks: text = f"Thank you for invoice {no}. {blocks['price']['said']}\n\nPlease send a corrected invoice, or tell us who agreed the new price."
    elif "limit" in blocks and len(blocks) == 1:
        return dict(type="email", to="Finance manager", subject=f"Sign-off needed: {run['vendor']}, {inr(run['total'])}", body=f"Invoice {no} from {run['vendor']} passed every check and is above our sign-off limit.\n\nAmount: {inr(run['total'])} against {run['po']}\nDated: {rules.nice(run['date'])}\n\nPlease approve it or send it back with a question.")
    else:
        why = " ".join(c["said"] for c in blocks.values()); text = f"Thank you for invoice {no}. We need one more detail before we can process it.\n\n{why}\n\nPlease reply with the order number and we will continue."
    return dict(type="email", to=v["email"] if v else "Sender of the invoice", subject=(f"Invoice {no}: " if run["number"] else "Your recent invoice: ") + {"reject": "already received", "return": "please resend", "hold": "a question before we pay"}[d], body=f"{hi}\n\n{text}\n\nRegards,\nAccounts payable, {data.BUYER['name']}")

FN = [s_intake, s_read, s_verify, s_vendor, s_order, s_control, s_decide, s_act]
