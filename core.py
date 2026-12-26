"""Matching rules shared by the reader and the public bot.

Keep this file free of telethon: it costs 50 MB when loaded and about 185 MB while Python compiles it.
bot.py imports this instead of main.py, so only the reader pays for it.
"""
import json
from collections import defaultdict

from parser import landmark

PARSER_VERSION = 4             # raise it when parser.py changes: saved posts are then read again


# ---------- same flat? makler? ----------
def same_flat(a, b):
    if a["fingerprint"] == b["fingerprint"]:
        return True
    for key in ("district", "rooms", "floor"):
        if a[key] and b[key] and a[key] != b[key]:
            return False
    if not (a["district"] and b["district"] and a["rooms"] and b["rooms"]):
        return False
    if not (a["price_uzs"] and b["price_uzs"]):
        return False
    # A shared contact alone cannot establish that two ads describe the same flat.
    near_price = abs(a["price_uzs"] - b["price_uzs"]) <= 0.05 * max(a["price_uzs"], b["price_uzs"])
    return bool(a["floor"] and b["floor"] and near_price)


def flats_per_phone(rows, cap=None):
    """How many different flats each phone number has advertised, over all channels."""
    groups = defaultdict(list)
    for r in rows:
        for phone in json.loads(r["phones"]):
            if cap is not None and len(groups[phone]) >= cap:
                continue
            if not any(same_flat(r, other) for other in groups[phone]):
                groups[phone].append(r)
    return {phone: len(flats) for phone, flats in groups.items()}


def judge(row, counts, makler_from=3):
    """Returns (label, reason). The word 'maklersiz' alone never makes a post 'owner'."""
    phones = json.loads(row["phones"])
    most = max((counts.get(p, 1) for p in phones), default=0)
    if row["fee_mentioned"]:
        return "makler", "post mentions a fee"
    if most >= makler_from:
        return "makler", f"same number on {most} different flats"
    if not phones:
        return "unclear", "no phone number in the post"
    if most == 1 and row["claims_owner"]:
        return "owner", "number seen on 1 flat, post says owner/no makler"
    return "unclear", f"number seen on {most} flat{'s' if most > 1 else ''}"


# ---------- filter ----------
def matches(row, f, usd_rate):
    """True = fits, None = something important is missing, False = does not fit."""
    if "unavailable" in row.keys() and row["unavailable"]:
        return False
    if f["whole_flat_only"] and (row["per_person"] or row["shared"]):
        return False
    district = row["district"] or landmark(row["text"])
    if f["districts"] and district and district not in f["districts"]:
        return False
    if f["districts"] and not district and f["skip_unknown_district"]:
        return False
    if f["rooms"] and row["rooms"] and row["rooms"] not in f["rooms"]:
        return False
    if row["price_uzs"] and not (
            int(f["price_min_usd"] * usd_rate) <= row["price_uzs"] <= int(f["price_max_usd"] * usd_rate)):
        return False
    audience = json.loads(row["audience"])
    if f["for_whom"] and audience and f["for_whom"] not in audience:
        return False
    missing = (f["districts"] and not district) or (f["rooms"] and not row["rooms"]) or not row["price_uzs"]
    return None if missing else True
