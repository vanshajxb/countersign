import csv, io, json, os, re, time, uuid
from collections import defaultdict, deque
from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from . import data, db, engine, pdfgen, reader, replay, rules

app = FastAPI(title="Countersign", docs_url=None, redoc_url=None)
ROOT = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static")
for (d,) in db.q("SELECT data FROM runs WHERE space NOT NULL AND data LIKE '%\"state\": \"running\"%'"):   # a restart must never leave a run looking alive
    r = json.loads(d); r.update(state="failed", headline="The server restarted during this run. Nothing was approved. Run it again."); db.save(r)
_hits = defaultdict(deque)

@app.middleware("http")
async def space(request: Request, nxt):
    s = request.cookies.get("space", ""); new = not re.fullmatch(r"[0-9a-f]{32}", s)
    request.state.space = uuid.uuid4().hex if new else s
    if request.url.path.startswith("/api/") and request.url.path != "/api/health": 
        from starlette.concurrency import run_in_threadpool
        await run_in_threadpool(engine.ensure, request.state.space)
    resp = await nxt(request)
    if new and request.url.path != "/api/health": resp.set_cookie("space", request.state.space, max_age=60 * 86400, httponly=True, samesite="lax", secure=request.headers.get("x-forwarded-proto") == "https")
    resp.headers["Cache-Control"] = resp.headers.get("Cache-Control", "no-store" if request.url.path.startswith("/api/") else "no-cache")
    return resp

def limit(sp):
    h, t = _hits[sp], time.time()
    while h and h[0] < t - 3600: h.popleft()
    if len(h) >= 80: raise HTTPException(429, "That is 80 invoices in an hour. Please wait a little and try again.")
    h.append(t)
def need(req, id):
    r = db.get(req.state.space, id)
    if not r: raise HTTPException(404, "This run is no longer here. The demo data may have been reset.")
    return r
def usable(sp): return [r for r in db.runs(sp) if not r["superseded"] and r["state"] == "done" and r["facts"].get("po")]
def rows(sp): return [dict(id=r["id"], vendor=r["vendor"], number=r["number"], date=r["date"], facts=r["facts"], human=(r.get("human") or {}).get("action")) for r in usable(sp)]

@app.api_route("/api/health", methods=["GET", "HEAD"])
def health(): return {"ok": True}

@app.get("/api/boot")
def boot(request: Request):
    sp = request.state.space
    pos = [dict(number=p["number"], vendor=data.VENDORS[p["vendor"]]["name"], title=p["title"], kind=p["kind"], value=p["value"], left=engine.po_balance(sp, p, "December 2026")[0], tax=p["tax_rate"]) for p in data.POS.values()]
    ven = [dict(name=v["name"], gstin=v["gstin"], account=v["account"][-4:], phone=v["phone"], city=v["address"]) for v in data.VENDORS.values()]
    return dict(samples=[dict(id=s["id"], title=s["title"], teaches=s["teaches"], group=s["group"], spec=s["spec"], vendor=data.VENDORS[s["spec"]["vendor"]]["name"], on_file=data.VENDORS[s["spec"]["vendor"]]["account"]) for s in data.SAMPLES.values()],
                pos=pos, vendors=ven, policy=db.policy(sp), buyer=data.BUYER["name"], ai=bool(os.getenv("GEMINI_API_KEY", "").strip()), model=reader.MODELS[0])

@app.get("/api/ai-check")
def ai_check(request: Request): limit(request.state.space); return reader.ping(os.getenv("GEMINI_API_KEY", "").strip())

def fname(spec): return (re.sub(r"[^\w-]+", "-", spec["number"]) or "no-number") + ".pdf"

@app.post("/api/samples/{sid}/run")
def run_sample(sid: str, request: Request):
    s = data.SAMPLES.get(sid) or _404(); limit(request.state.space)
    return {"id": engine.start(request.state.space, pdfgen.sample(sid, s["spec"]), fname(s["spec"]), "sample", sid, s["title"])["id"]}
def _404(): raise HTTPException(404, "Not found.")

@app.get("/api/samples/{sid}/file")
def sample_file(sid: str):
    s = data.SAMPLES.get(sid) or _404(); return Response(pdfgen.sample(sid, s["spec"]), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{fname(s["spec"])}"'})

NAMES = dict(number="Invoice number", date="Date", po="PO number", period="Service period", account="Bank account", rate="GST rate", scan="Scanned", no_total="Total left out")
@app.post("/api/edited")
def edited(request: Request, body: dict = Body(...)):
    base = data.SAMPLES.get(body.get("sample")) or _404(); old = base["spec"]; new = json.loads(json.dumps(old)); e = body.get("edits") or {}
    try:
        for k in ("number", "po", "period", "account"):
            if k in e: new[k] = re.sub(r"[^\w /.\-]", "", str(e[k]))[:28].strip()
        if "date" in e and not e["date"]: new["date"] = ""
        if e.get("date"):
            if not reader.iso(str(e["date"])): raise ValueError("Use a real date.")
            new["date"] = str(e["date"])
        if "rate" in e: new["rate"] = float(e["rate"])
        if not 0 <= new["rate"] <= 50: raise ValueError("GST rate must be between 0 and 50.")
        new["scan"] = bool(e.get("scan", new["scan"])); new["no_total"] = bool(e.get("no_total", False))
        for i, l in enumerate((e.get("lines") or [])[:len(new["lines"])]):
            q, u = float(l["qty"]), float(l["unit"])
            if not (0 < q <= 1e6 and 0 < u <= 1e8): raise ValueError("Quantity and price must be above zero.")
            new["lines"][i].update(qty=int(q) if q == int(q) else round(q, 2), unit=int(u) if u == int(u) else round(u, 2))
    except (TypeError, KeyError, ValueError) as x: raise HTTPException(400, str(x) if str(x).endswith(".") else "Check the values and try again.")
    ch = [dict(what=NAMES[k], was=old[k], now=new[k]) for k in NAMES if old[k] != new[k]]
    for a, b in zip(old["lines"], new["lines"]):
        for k, n in (("qty", "Quantity"), ("unit", "Unit price")):
            if a[k] != b[k]: ch.append(dict(what=f"{n}, {b['desc']}", was=a[k], now=b[k]))
    limit(request.state.space)
    return {"id": engine.start(request.state.space, pdfgen.make(new), fname(new), "edited", base["id"], base["title"], ch, keep=bool(body.get("second")))["id"]}

@app.post("/api/upload")
async def upload(request: Request, file: UploadFile = File(...)):
    blob = await file.read(8_000_001)
    if len(blob) > 8_000_000: raise HTTPException(413, "That file is over 8 MB. Send a smaller PDF or photo.")
    if not blob: raise HTTPException(400, "That file is empty.")
    limit(request.state.space); mime = "application/pdf" if blob[:5] == b"%PDF-" else "application/octet-stream"
    return {"id": engine.start(request.state.space, blob, re.sub(r"[^\w. ()-]", "_", file.filename or "invoice")[-80:], "upload", mime=mime)["id"]}

@app.get("/api/runs")
def list_runs(request: Request):
    keep = ("id", "source", "sample", "title", "filename", "created", "state", "decision", "headline", "human", "superseded", "vendor", "number", "total", "date", "po", "reader", "edits", "seq")
    out = []
    for r in db.runs(request.state.space):
        x = {k: r.get(k) for k in keep}; x["ms"] = sum(s["ms"] or 0 for s in r["stages"]); x["asked"] = bool(r.get("choices")); x["why"] = [c["title"] for c in r["checks"] if c["status"] == "block"]; out.append(x)
    return out
@app.get("/api/runs.csv")
def runs_csv(request: Request):
    b = io.StringIO(); w = csv.writer(b); w.writerow(["Processed", "Invoice", "Vendor", "Invoice date", "PO", "Total INR", "Decision", "Reason", "Reviewer", "Reviewer note", "Policy version"])
    safe = lambda s: "'" + s if isinstance(s, str) and s[:1] in "=+-@" else s
    for r in db.runs(request.state.space): w.writerow([safe(x) for x in [r["created"], r["number"], r["vendor"], r["date"], r["po"], (r["total"] or 0) / 100, rules.VERDICT.get(r["decision"], r["state"]), r["headline"], (r.get("human") or {}).get("action"), (r.get("human") or {}).get("note"), r["policy_version"]]])
    return Response("\ufeff" + b.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="invoice-decisions.csv"'})
@app.get("/api/runs/{id}")
def one(id: str, request: Request): return need(request, id)
@app.get("/api/runs/{id}/page/{n}")
def page(id: str, n: int, request: Request):
    need(request, id); r = db.q("SELECT png FROM pages WHERE run=? AND n=?", id, n) or _404()
    return Response(r[0][0], media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})
@app.get("/api/runs/{id}/file")
def file(id: str, request: Request):
    r = need(request, id); b = db.q("SELECT mime, blob FROM files WHERE run=?", id) or _404()
    return Response(b[0][1], media_type=b[0][0], headers={"Content-Disposition": f'attachment; filename="{r["filename"]}"', "X-Content-Type-Options": "nosniff"})

@app.post("/api/runs/{id}/choose")
def choose(id: str, request: Request, body: dict = Body(...)):
    with db._lock:
        r = need(request, id)
        if r["state"] != "paused": raise HTTPException(409, "This run is not waiting for an answer.")
        po = body.get("po")
        if po and po not in [o["po"] for o in r["choices"]["options"]]: raise HTTPException(400, "Choose one of the orders shown.")
        engine.choose(r, po)
    return {"ok": True}
@app.post("/api/runs/{id}/review")
def review(id: str, request: Request, body: dict = Body(...)):
    r = need(request, id); a, note = body.get("action"), str(body.get("note") or "").strip()[:300]
    if r["state"] != "done" or r["decision"] not in ("hold",) or r["human"]: raise HTTPException(409, "This invoice is not waiting for a review.")
    if a not in ("approved", "refused"): raise HTTPException(400, "Choose approve or refuse.")
    if len(note) < 3: raise HTTPException(400, "Write a short reason. It goes in the record.")
    if a == "approved" and not r["facts"].get("vendor_id"): raise HTTPException(409, "This vendor is not on the approved list, so it cannot be paid.")
    r["human"] = dict(action=a, note=note, at=engine.now())
    if a == "approved": r["output"] = engine.payment(r)
    db.save(r); return r

def pol(b, cur):
    try:
        p = dict(cur, pct=round(float(b["pct"]), 2), cap=int(b["cap"]), vendor_pct={k: float(v) for k, v in (b.get("vendor_pct") or {}).items() if k in data.VENDORS})
    except (KeyError, TypeError, ValueError): raise HTTPException(400, "Check the limits and try again.")
    if not (0 <= p["pct"] <= 10 and 0 <= p["cap"] <= 50_000_00 and all(0 <= x <= 10 for x in p["vendor_pct"].values())): raise HTTPException(400, "Tolerance can be 0% to 10%, up to ₹50,000.")
    return p
@app.get("/api/policy")
def policy(request: Request): sp = request.state.space; return dict(policy=db.policy(sp), advice=replay.advise(rows(sp), db.policy(sp)))
@app.post("/api/policy/replay")
def policy_replay(request: Request, body: dict = Body(...)): sp = request.state.space; cur = db.policy(sp); return replay.compare(rows(sp), cur, pol(body, cur))
@app.post("/api/policy/adopt")
def adopt(request: Request, body: dict = Body(...)):
    sp = request.state.space; cur = db.policy(sp); p = pol(body, cur); p["version"] = cur["version"] + 1; db.set_policy(sp, p); return p
@app.post("/api/reset")
def reset(request: Request): db.wipe(request.state.space); engine.ensure(request.state.space); return {"ok": True}

app.mount("/static", StaticFiles(directory=ROOT), name="static")
@app.get("/")
def index(): return FileResponse(os.path.join(ROOT, "index.html"))
