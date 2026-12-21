"""Relative dates and delivery slots in English, Hinglish, Hindi and Tamil, plus the TMS window
rule: re-attempts from today to 3 days ahead (IST), never on a Sunday."""
import re
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
MAX_DAYS_AHEAD = 3
SLOT_END_HOUR = {"morning": 12, "afternoon": 16, "evening": 20}


def now_ist() -> datetime:
    return datetime.now(IST)


# Order matters: longer phrases first ("day after tomorrow" before "tomorrow").
DAY_WORDS: list[tuple[str, int]] = [
    (r"day after tomorrow|day after tmrw|overmorrow", 2),
    (r"\bparso\b|\bparson\b|\bparsoon\b|\bparsu\b", 2),
    (r"परसों|परसो", 2),
    (r"நாளை\s*மறுநாள்|நாளைமறுநாள்|மறுநாள்", 2),
    (r"\btomorrow\b|\btmrw\b|\btmr\b|\btomoro\b|\btommorow\b|\btomorow\b", 1),
    (r"\bkal\b|\bkall\b", 1),
    (r"कल", 1),
    (r"நாளை", 1),
    (r"\btoday\b|\btonight\b|\baaj\b|\baj\b", 0),
    (r"आज", 0),
    (r"இன்று|இன்னைக்கு|இன்றைக்கு", 0),
]

WEEKDAYS: list[tuple[str, int]] = [
    (r"\bmon(day)?\b|\bsomvar\b|सोमवार|திங்கள்", 0),
    (r"\btue(s|sday)?\b|\bmangalvar\b|\bmangal\b|मंगलवार|செவ்வாய்", 1),
    (r"\bwed(nesday)?\b|\bbudhvar\b|\bbudh\b|बुधवार|புதன்", 2),
    (r"\bthu(rs|rsday)?\b|\bguruvar\b|\bbrihaspativar\b|गुरुवार|बृहस्पतिवार|வியாழன்", 3),
    (r"\bfri(day)?\b|\bshukravar\b|शुक्रवार|வெள்ளி", 4),
    (r"\bsat(urday)?\b|\bshanivar\b|शनिवार|சனி", 5),
    (r"\bsun(day)?\b|\braviwar\b|\bravivar\b|\bitwar\b|रविवार|इतवार|ஞாயிறு", 6),
]

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

SLOT_WORDS: list[tuple[str, str]] = [
    (r"\bmorning\b|\bsubah\b|\bsubha\b|\bsuba\b|सुबह|காலை|\bmrng\b", "morning"),
    (r"\bafternoon\b|\bnoon\b|\blunch\b|\bdopahar\b|\bdopehar\b|\bdophar\b|\bdupahar\b|दोपहर|மதியம்|மத்தியானம்", "afternoon"),
    (r"\bevening\b|\beve\b|\bnight\b|\bshaam\b|\bsham\b|\bshyam\b|शाम|மாலை|சாயங்காலம்|இரவு", "evening"),
]


def parse_day(text: str, today: date) -> date | None:
    t = text.lower()
    # explicit dates: 2026-12-24, 24/12, 24-12-2026, 24th, 24 dec, dec 24
    m = re.search(r"\b(20\d\d)-(\d{1,2})-(\d{1,2})\b", t)
    if m:
        return _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"\b(\d{1,2})[/.-](\d{1,2})(?:[/.-](\d{2,4}))?\b", t)
    if m and not re.search(r"\d{5,}", m.group(0)):
        y = int(m.group(3)) if m.group(3) else today.year
        y = y + 2000 if y < 100 else y
        d = _safe_date(y, int(m.group(2)), int(m.group(1)))
        if d and not m.group(3) and d < today:
            d = _safe_date(y + 1, int(m.group(2)), int(m.group(1)))
        if d:
            return d
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", t) or \
        re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s*(\d{1,2})(?:st|nd|rd|th)?\b", t)
    if m:
        a, b = m.group(1), m.group(2)
        day, mon = (int(a), MONTHS[b[:3]]) if a.isdigit() else (int(b), MONTHS[a[:3]])
        d = _safe_date(today.year, mon, day)
        if d and d < today:
            d = _safe_date(today.year + 1, mon, day)
        return d
    m = re.search(r"\b(\d{1,2})(st|nd|rd|th)\b", t)
    if m:
        day = int(m.group(1))
        d = _safe_date(today.year, today.month, day)
        if d and d < today:
            nm = today.month % 12 + 1
            d = _safe_date(today.year + (1 if nm == 1 else 0), nm, day)
        return d
    for pat, off in DAY_WORDS:
        if re.search(pat, t):
            return today + timedelta(days=off)
    for pat, wd in WEEKDAYS:
        if re.search(pat, t):
            ahead = (wd - today.weekday()) % 7
            if ahead == 0:
                ahead = 7 if re.search(r"\bnext\b|\bagle\b|अगले|அடுத்த", t) else 0
            return today + timedelta(days=ahead)
    return None


def parse_slot(text: str) -> str | None:
    t = text.lower()
    for pat, slot in SLOT_WORDS:
        if re.search(pat, t):
            return slot
    # clock times: "10 am", "5pm", "5 baje", "after 6"
    m = re.search(r"\b(\d{1,2})(?::\d{2})?\s*(am|pm|baje|बजे|மணி)\b", t)
    if m:
        h = int(m.group(1))
        ampm = m.group(2)
        if ampm == "pm" and h < 12:
            h += 12
        if ampm in ("baje", "बजे", "மணி") and 1 <= h <= 7:
            h += 12  # "5 baje" in a delivery context means 5 PM
        if 6 <= h < 12:
            return "morning"
        if 12 <= h < 16:
            return "afternoon"
        if 16 <= h <= 21:
            return "evening"
    return None


def _safe_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def validate(day: date, slot: str | None, now: datetime | None = None) -> str | None:
    """Returns None if OK, else an error code: past | too_far | sunday | slot_passed."""
    now = now or now_ist()
    today = now.date()
    if day < today:
        return "past"
    if day > today + timedelta(days=MAX_DAYS_AHEAD):
        return "too_far"
    if day.weekday() == 6:
        return "sunday"
    if slot and day == today and now.hour >= SLOT_END_HOUR[slot] - 1:
        return "slot_passed"
    return None


def allowed_days(now: datetime | None = None) -> list[date]:
    now = now or now_ist()
    today = now.date()
    out = []
    for i in range(MAX_DAYS_AHEAD + 1):
        d = today + timedelta(days=i)
        if d.weekday() == 6:
            continue
        if i == 0 and now.hour >= SLOT_END_HOUR["evening"] - 1:
            continue
        out.append(d)
    return out
