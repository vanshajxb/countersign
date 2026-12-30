"""Fictional master data: the buyer, approved vendors, purchase orders, past invoices, sample invoices."""
from datetime import date, timedelta
from .money import paise

TODAY = date(2026, 12, 30)   # the sample data's "today", so the demo never drifts

_A = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
def gstin_check(first14):
    t = 0
    for i, c in enumerate(first14):
        v = _A.index(c) * (2 if i % 2 else 1)
        t += v // 36 + v % 36
    return _A[(36 - t % 36) % 36]
def gstin(first14): return first14 + gstin_check(first14)
def gstin_valid(g):
    return bool(g) and len(g) == 15 and all(c in _A for c in g) and gstin_check(g[:14]) == g[14]

BUYER = {"name": "Kaveri Pantry Foods Pvt Ltd", "address": "Unit 14, Marol Industrial Area, Mumbai 400059",
         "gstin": gstin("27ZZZCK0014K1Z"), "state": "27"}

def _v(id, name, state, pan, city, acct, ifsc, phone, email, aliases=()):
    return dict(id=id, name=name, gstin=gstin(f"{state}{pan}1Z"), state=state, address=city, account=acct,
                ifsc=ifsc, phone=phone, email=email, status="approved", aliases=list(aliases))

VENDORS = {v["id"]: v for v in [
    _v("V01", "Meridian Packaging Pvt Ltd", "27", "ZZZCM0101A", "Plot 7, MIDC Bhiwandi, Thane 421302", "000110024871", "DEMO0000110", "022 5550 0101", "accounts@meridian-packaging.example"),
    _v("V02", "Arka Cold Chain Logistics", "24", "ZZZCA0202B", "Survey 88, Sanand, Ahmedabad 382110", "000220031942", "DEMO0000220", "079 5550 0102", "billing@arkacold.example", ["Arka Cold Chain"]),
    _v("V03", "Sahyadri Facility Services", "27", "ZZZCS0303C", "3rd Floor, Link Plaza, Andheri West, Mumbai 400053", "000330045566", "DEMO0000330", "022 5550 0103", "invoices@sahyadrifs.example"),
    _v("V04", "Nilgiri Print Works", "33", "ZZZCN0404D", "19 Avinashi Road, Coimbatore 641018", "000440058127", "DEMO0000440", "0422 555 0104", "office@nilgiriprint.example"),
    _v("V05", "Trident Office Systems", "27", "ZZZCT0505E", "B-22, Lower Parel, Mumbai 400013", "000550067390", "DEMO0000550", "022 5550 0105", "ar@tridentoffice.example"),
    _v("V06", "Deccan Spice Traders", "29", "ZZZCD0606F", "APMC Yard, Hubballi 580025", "000660072815", "DEMO0000660", "0836 555 0106", "accounts@deccanspice.example"),
    _v("V07", "Konkan Cold Press Oils", "27", "ZZZCK0707G", "MIDC Mirjole, Ratnagiri 415639", "000770081234", "DEMO0000770", "02352 55 0107", "billing@konkanoils.example"),
    _v("V08", "Bluewave Water Solutions", "27", "ZZZCB0808H", "Sector 19, Vashi, Navi Mumbai 400703", "000880094410", "DEMO0000880", "022 5550 0108", "accounts@bluewave.example"),
]}

# kind: one_off  = one order, may be billed in parts;  monthly = the same amount each service month
def _po(num, vendor, title, lines, rate=18, kind="one_off", raised="2026-11-20", months=None, open_=True):
    value = sum(paise(q) * paise(p) // 100 for _, q, p in lines)
    return dict(number=num, vendor=vendor, title=title, tax_rate=rate, kind=kind, raised=raised, months=months,
                value=value, open=open_, lines=[dict(desc=d, qty=q, unit=paise(p)) for d, q, p in lines])

POS = {p["number"]: p for p in [
    _po("PO-2041", "V01", "Corrugated cartons, December", [("Corrugated carton 5-ply, 450x300x300 mm", 8000, 20), ("Printed inner tray", 5000, 8)]),
    _po("PO-2055", "V02", "Refrigerated freight, Mumbai to Ahmedabad lane", [("Refrigerated truck trip, Mumbai to Ahmedabad", 30, 20000)], raised="2026-10-01"),
    _po("PO-2012", "V03", "Housekeeping, Marol plant, FY 2026-27", [("Monthly housekeeping, Marol plant", 1, 75000)], kind="monthly", raised="2026-04-01", months=12),
    _po("PO-2068", "V04", "Festive label printing", [("Festive label printing and finishing", 1, 92000)], raised="2026-12-01"),
    _po("PO-2071", "V04", "Promo label printing", [("Promo label printing and finishing", 1, 94500)], raised="2026-12-03"),
    _po("PO-2063", "V05", "Laptops for the finance team", [("Business laptop, 14 inch, 16 GB", 5, 62000)], raised="2026-12-05"),
    _po("PO-2074", "V06", "Red chilli and turmeric, December", [("Red chilli powder, grade A (kg)", 600, 240), ("Turmeric powder (kg)", 400, 190)], rate=5, raised="2026-12-08"),
    _po("PO-2077", "V07", "Groundnut oil, January", [("Cold-pressed groundnut oil, 15 L tin", 60, 3100)], rate=5, raised="2026-12-15"),
    _po("PO-2079", "V08", "RO plant annual service", [("Annual RO plant service", 1, 48000)], raised="2026-12-18"),
]}

def _inv(sample, title, teaches, layout, vendor, number, dt, po, lines, *, rate=None, period=None, bank=None,
         scan=False, total_only=False, group_="main"):
    return dict(id=sample, title=title, teaches=teaches, group=group_, spec=dict(
        layout=layout, vendor=vendor, number=number, date=dt, po=po, rate=rate or 18, period=period or "",
        account=bank or VENDORS[vendor]["account"], scan=scan, total_only=total_only, no_total=False,
        lines=[dict(desc=d, qty=q, unit=u) for d, q, u in lines]))

SAMPLES = {s["id"]: s for s in [
    _inv("clean", "Clean invoice", "Everything lines up, so no one has to look at it.", "classic", "V01", "MP/2026/1182", "2026-12-22", "PO-2041",
         [("Corrugated carton 5-ply, 450x300x300 mm", 8000, 20), ("Printed inner tray", 5000, 8)]),
    _inv("duplicate", "Disguised duplicate", "A scan of a bill already paid, with the number written differently.", "sidebar", "V03", "INV-2026-417A", "2026-11-30", "PO-2012",
         [("Monthly housekeeping, Marol plant", 1, 75000)], period="November 2026", scan=True),
    _inv("repeat", "Genuine monthly repeat", "Same vendor and amount as the duplicate, but a new month of service.", "sidebar", "V03", "INV/2026/0463", "2026-12-28", "PO-2012",
         [("Monthly housekeeping, Marol plant", 1, 75000)], period="December 2026"),
    _inv("split", "Split order overrun", "Third bill on one order. Fine alone, too much in total.", "classic", "V02", "ACL-3391", "2026-12-24", "PO-2055",
         [("Refrigerated truck trip, Mumbai to Ahmedabad", 8, 20000)]),
    _inv("bank", "Changed bank account", "Amounts match to the rupee. The account number does not.", "sidebar", "V05", "TOS-26-0912", "2026-12-23", "PO-2063",
         [("Business laptop, 14 inch, 16 GB", 5, 62000)], bank="000990018264"),
    _inv("nopo", "Scan with no PO number", "Two open orders fit equally well. It asks instead of guessing.", "letter", "V04", "NPW 588", "2026-12-21", "",
         [("Label printing and finishing", 1, 93000)], scan=True, total_only=True),
    _inv("creep", "Just under the limit", "Slightly over the order, but within tolerance. See the Policy page.", "classic", "V06", "DST/1207", "2026-12-26", "PO-2074",
         [("Red chilli powder, grade A (kg)", 600, 244.40), ("Turmeric powder (kg)", 400, 193.30)], rate=5, group_="extra"),
]}

# Past invoices: (days ago, vendor, PO, number, ex-tax billed ₹, ex-tax allowed ₹, order value ₹, what the reviewer did, special)
_H = [
 (238,"V03","PO-2012","INV/2026/0112",75000,75000,75000,None,"April 2026"),
 (232,"V06","PO-1903","DST/0988",152550,150000,150000,None,None),
 (226,"V01","PO-1905","MP/2026/0871",139600,140000,140000,None,None),
 (208,"V03","PO-2012","INV/2026/0155",75000,75000,75000,None,"May 2026"),
 (205,"V07","PO-1911","KCO-411",186000,186000,186000,None,None),
 (201,"V06","PO-1914","DST/1002",183330,180000,180000,None,None),
 (190,"V08","PO-1918","BWS-207",36220,36000,36000,None,None),
 (178,"V03","PO-2012","INV/2026/0198",75000,75000,75000,None,"June 2026"),
 (175,"V06","PO-1922","DST/1019",203700,200000,200000,None,None),
 (170,"V05","PO-1925","TOS-26-0533",123600,124000,124000,None,None),
 (166,"V06","PO-1927","DST/1031",164480,160000,160000,"approved",None),
 (161,"V04","PO-1930","NPW 512",61500,60000,60000,"approved",None),
 (147,"V03","PO-2012","INV/2026/0241",75000,75000,75000,None,"July 2026"),
 (144,"V06","PO-1934","DST/1044",213885,210000,210000,None,None),
 (140,"V01","PO-1936","MP/2026/0944",220000,220000,220000,None,None),
 (133,"V07","PO-1939","KCO-430",184900,186000,186000,None,None),
 (128,"V02","PO-1941","ACL-3102",312000,280000,280000,"refused",None),
 (124,"V06","PO-1944","DST/1058",174760,170000,170000,"approved",None),
 (116,"V03","PO-2012","INV/2026/0285",75000,75000,75000,None,"August 2026"),
 (112,"V05","PO-1947","TOS-26-0610",248000,248000,248000,"refused","bank"),
 (108,"V06","PO-1949","DST/1070",224180,220000,220000,None,None),
 (104,"V08","PO-1951","BWS-231",47850,48000,48000,None,None),
 (99,"V01","PO-1953","MP/2026/0998",184860,180000,180000,"approved",None),
 (95,"V06","PO-1956","DST/1083",195360,190000,190000,"approved",None),
 (88,"V03","PO-2012","INV/2026/0329",75000,75000,75000,None,"September 2026"),
 (84,"V07","PO-1960","KCO-452",217600,217000,217000,None,None),
 (80,"V05","PO-1962","TOS-26-0688",620000,620000,620000,"approved",None),
 (76,"V06","PO-1965","DST/1101",172975,170000,170000,None,None),
 (72,"V04","PO-1967","NPW 547",84000,84000,84000,None,None),
 (66,"V04","PO-1967","NPW 547",84000,84000,84000,"refused","duplicate"),
 (63,"V02","PO-2055","ACL-3260",240000,600000,600000,None,None),
 (58,"V03","PO-2012","INV/2026/0372",75000,75000,75000,None,"October 2026"),
 (54,"V06","PO-1971","DST/1123",234250,230000,230000,None,None),
 (49,"V08","PO-1973","BWS-255",51380,50000,50000,"refused",None),
 (44,"V01","PO-1975","MP/2026/1090",168200,168000,168000,None,None),
 (37,"V02","PO-2055","ACL-3318",220000,360000,600000,None,None),
 (34,"V07","PO-1978","KCO-470",186400,187000,187000,None,None),
 (30,"V03","PO-2012","INV/2026/0417",75000,75000,75000,None,"November 2026"),
 (26,"V06","PO-1981","DST/1158",203800,200000,200000,None,None),
 (21,"V05","PO-1984","TOS-26-0871",96500,96500,96500,None,None),
]
HISTORY = [dict(date=(TODAY - timedelta(days=d)).isoformat(), vendor=v, po=po, number=n, billed=paise(b), allowed=paise(a),
                base=paise(base), human=h, special=(s if s in ("bank", "duplicate") else None),
                period=(s if s and s not in ("bank", "duplicate") else "")) for d, v, po, n, b, a, base, h, s in _H]
HISTORY_TAX = {"V06": 5, "V07": 5}
