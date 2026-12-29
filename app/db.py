import json, os, sqlite3, threading
PATH = os.getenv("DB_PATH", os.path.join(os.path.dirname(os.path.dirname(__file__)), "countersign.db"))
_lock = threading.RLock()
_c = sqlite3.connect(PATH, check_same_thread=False, isolation_level=None)
_c.execute("PRAGMA journal_mode=WAL"); _c.execute("PRAGMA synchronous=NORMAL")
_c.executescript("""
CREATE TABLE IF NOT EXISTS spaces(id TEXT PRIMARY KEY, policy TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP, used TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, space TEXT, seq INTEGER, data TEXT);
CREATE INDEX IF NOT EXISTS r1 ON runs(space, seq);
CREATE TABLE IF NOT EXISTS files(run TEXT PRIMARY KEY, space TEXT, mime TEXT, blob BLOB);
CREATE TABLE IF NOT EXISTS pages(run TEXT, n INTEGER, space TEXT, png BLOB, PRIMARY KEY(run,n));
""")
def q(sql, *a):
    with _lock: return _c.execute(sql, a).fetchall()
def save(run):
    with _lock:
        seq = run.get("seq") or (_c.execute("SELECT COALESCE(MAX(seq),0)+1 FROM runs WHERE space=?", (run["space"],)).fetchone()[0])
        run["seq"] = seq
        _c.execute("INSERT INTO runs VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data", (run["id"], run["space"], seq, json.dumps(run)))
def get(space, id):
    r = q("SELECT data FROM runs WHERE id=? AND space=?", id, space)
    return json.loads(r[0][0]) if r else None
def runs(space): return [json.loads(r[0]) for r in q("SELECT data FROM runs WHERE space=? ORDER BY seq DESC", space)]
def policy(space): return json.loads(q("SELECT policy FROM spaces WHERE id=?", space)[0][0])
def set_policy(space, p): q("UPDATE spaces SET policy=? WHERE id=?", json.dumps(p), space)
def wipe(space):
    with _lock:
        for t in ("runs", "files", "pages"): _c.execute(f"DELETE FROM {t} WHERE space=?", (space,))
        _c.execute("DELETE FROM spaces WHERE id=?", (space,))
def tx(fn):
    with _lock:
        _c.execute("BEGIN")
        try: fn(); _c.execute("COMMIT")
        except Exception: _c.execute("ROLLBACK"); raise
