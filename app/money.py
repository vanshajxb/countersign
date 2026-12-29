"""Money is held as whole paise (integers). No floating-point arithmetic on money."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re

def paise(v):
    if v is None or v == "":
        return None
    try:
        d = Decimal(re.sub(r"[^\d.\-]", "", str(v)))
    except InvalidOperation:
        return None
    return int((d * 100).quantize(Decimal(1), ROUND_HALF_UP))

def group(n):
    s = str(n)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts = []
    while head:
        parts.insert(0, head[-2:]); head = head[:-2]
    return ",".join(parts) + "," + tail

def plain(p):
    """1,60,000.00"""
    sign = "-" if p < 0 else ""
    p = abs(int(p))
    return f"{sign}{group(p // 100)}.{p % 100:02d}"

def inr(p):
    """₹1,60,000 (paise shown only when there are any)"""
    if p is None:
        return "not stated"
    s = plain(p)
    if s.endswith(".00"):
        s = s[:-3]
    return ("-₹" + s[1:]) if s.startswith("-") else "₹" + s

def pct_of(p, pct):
    return int((Decimal(p) * Decimal(str(pct)) / 100).quantize(Decimal(1), ROUND_HALF_UP))
