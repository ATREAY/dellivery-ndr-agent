"""Local (never sent to an LLM) extraction of address, landmark and pincode.

Legal asked that customer addresses never reach third-party AI logs, so this is deterministic.
Handles: "Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 560038",
"..., SBI ATM ke paas, pin 411021", "..., SBI ATM के पास, पिनकोड 800012",
"..., Hanuman temple அருகில், பின்கோடு 600020", and pincode-only corrections ("Sorry, it is 400021").
"""
import re

PIN_LABEL = r"(?:pin\s*code|pincode|pin|zip|postal\s*code|पिनकोड|पिन\s*कोड|पिन|பின்கோடு|பின்\s*கோடு|அஞ்சல்\s*குறியீடு)"
PIN_RE = re.compile(rf"(?:{PIN_LABEL}\s*(?:is|hai|है|:|-)?\s*)?(?<!\d)(\d{{5,7}}|\d{{3}}\s\d{{3}})(?!\d)", re.I)

LANDMARK_PREFIX = re.compile(
    r"^(?:landmark(?:\s+is)?|near(?:by)?|nr\.?|close to|next to|beside|behind|opp\.?|opposite|in front of|"
    r"landmark\s*[:\-])\s*[:\-]?\s*(.+)$", re.I)
LANDMARK_SUFFIX = re.compile(
    r"^(.+?)\s+(?:ke\s+paas|ke\s+pass|ke\s+pas|ke\s+saamne|ke\s+samne|ke\s+peeche|ke\s+bagal\s+mein|"
    r"के\s+पास|के\s+सामने|के\s+पीछे|के\s+बगल\s+में|அருகில்|அருகே|பக்கத்தில்|எதிரில்|எதிரே|பின்னால்)$", re.I)
KEEP_DIRECTION = re.compile(r"^(opp\.?|opposite|behind|in front of)\b", re.I)

ADDRESS_WORDS = re.compile(
    r"\b(flat|house|h\.?\s?no|plot|door|floor|block|sector|road|rd|street|st|lane|gali|nagar|colony|"
    r"apartment|apartments|apts?|society|tower|wing|cross|layout|extension|phase|village|mohalla|"
    r"enclave|vihar|marg|chowk|bazaar|market|complex|residency|towers|stage|park|garden|avenue|"
    r"near|landmark|opposite)\b|मकान|गली|नगर|कॉलोनी|फ्लैट|தெரு|நகர்|வீடு|சாலை", re.I)

INTRO_RE = re.compile(
    r"^(?:(?:the|my|correct|new|full|right)\s+)*(?:address|addr)(?:\s+(?:is|hai))?\s*[:\-]?\s*|"
    r"^(?:it\s+is|it's|its|this\s+is|here\s+it\s+is|please\s+note)\s*[:\-]?\s*", re.I)
# sentence/clause separators that are not part of an abbreviation like "No." or "St."
SPLIT_RE = re.compile(r"(?<!\bno)(?<!\bst)(?<!\bdr)(?<!\bopp)(?<!\bnr)(?<!\brd)[.।:!?]\s+", re.I)
FILLER = re.compile(r"^(sorry|it\s+is|its|it's|is|hai|है|माफ़\s*कीजिए|माफ\s*कीजिए|மன்னிக்கவும்|correct|"
                    r"yes|ok|okay|haan|the|pincode|pin|पिनकोड|பின்கோடு|sahi|सही)$", re.I)


def find_pincodes(text: str) -> list[str]:
    """All 5-7 digit runs (not part of a 10-digit phone). Labelled ones first."""
    found: list[tuple[int, str]] = []
    for m in PIN_RE.finditer(text):
        digits = m.group(1).replace(" ", "")
        labelled = m.group(0).strip() != m.group(1).strip()
        found.append((0 if labelled else 1, digits))
    found.sort(key=lambda x: x[0])
    return [d for _, d in found]


def valid_pincode_format(pin: str) -> bool:
    return bool(re.fullmatch(r"[1-9]\d{5}", pin or ""))


CITIES = {"mumbai", "delhi", "new delhi", "bengaluru", "bangalore", "chennai", "hyderabad", "pune", "kolkata",
          "lucknow", "patna", "jaipur", "coimbatore", "madurai", "gurugram", "gurgaon", "noida", "ahmedabad",
          "मुंबई", "दिल्ली", "लखनऊ", "पटना", "जयपुर", "சென்னை", "கோயம்புத்தூர்", "மதுரை"}


def parse_address(text: str, city: str | None = None) -> dict:
    """Returns {line1, landmark, pincode, has_address}. Missing parts are None."""
    cities = CITIES | ({city.lower()} if city else set())
    # "landmark: X" / "pincode: 123456" must not be split as sentences
    text = re.sub(rf"\b(landmark|{PIN_LABEL})\s*[:\-]\s*", r"\1 ", text, flags=re.I)
    pins = find_pincodes(text)
    pincode = pins[0] if pins else None

    # keep only the clause(s) that look like an address
    parts = [p.strip() for p in SPLIT_RE.split(text.strip()) if p.strip()]
    # complaint clauses like "House no is missing." have no comma/digit: drop them
    addr_parts = [p for p in parts if "," in p or re.search(r"\d", p)]
    body = ", ".join(addr_parts) if addr_parts else text

    line_segs: list[str] = []
    landmark = None
    for raw in body.split(","):
        seg = raw.strip().strip(".।").strip()
        if not seg:
            continue
        seg = INTRO_RE.sub("", seg).strip()
        if pincode and pincode in seg.replace(" ", ""):
            seg = PIN_RE.sub("", seg).strip(" -:")
            seg = re.sub(rf"^{PIN_LABEL}$", "", seg, flags=re.I).strip()
            if not seg:
                continue
        m = LANDMARK_PREFIX.match(seg)
        if m:
            name = m.group(1).strip()
            landmark = seg if KEEP_DIRECTION.match(seg) else name
            continue
        m = LANDMARK_SUFFIX.match(seg)
        if m:
            landmark = m.group(1).strip()
            continue
        if FILLER.match(seg) or seg.lower() in cities:
            continue
        line_segs.append(seg)

    # A usable address needs a house/flat/plot number: the desk's #1 complaint is a missing one.
    has_address = any(re.search(r"\d", s) for s in line_segs)
    line1 = ", ".join(line_segs) if has_address else None
    return {"line1": line1, "landmark": landmark, "pincode": pincode, "has_address": has_address}
