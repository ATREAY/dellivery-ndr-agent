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
    r"^(?:landmark(?:\s+is)?\s*[:\-]?\s*)?(?:(near(?:by)?|nr\.?|close to|next to|beside|behind|opp\.?|opposite|"
    r"in front of|नज़दीक|नजदीक|पास में|पास|அருகில்|அருகே|பக்கத்தில்)\s+)?(.+)$", re.I)
LANDMARK_START = re.compile(r"^(?:(?:landmark|near(?:by)?|nr\.?|close to|next to|beside|behind|opp\.?|opposite|in front of)\b|"
                            r"(?:नज़दीक|नजदीक|लैंडमार्क|அருகில்|அருகே|பக்கத்தில்)\s)", re.I)
LANDMARK_ANYWHERE = re.compile(
    r"\b(?:ke\s+(?:paas|pass|pas|saamne|samne|peeche|piche|bagal)|near|opposite|behind|next to)\b|"
    r"के\s+(?:पास|सामने|पीछे|बगल)|पास में|அருகில்|அருகே|பக்கத்தில்|பக்கத்துல|கிட்ட|எதிரில்|எதிர்ல|பின்னால்|பின்னாடி", re.I)
LANDMARK_TAIL = re.compile(r"\s+(?:hai|he|h|है|இருக்கு|உள்ளது)\.?$", re.I)
LANDMARK_LABEL = re.compile(r"^(?:landmark|लैंडमार्क|லேண்ட்மார்க்)(?:\s+is|\s+hai|\s+है)?\s*[:\-–]?\s*", re.I)
LANDMARK_SUFFIX = re.compile(
    r"^(.+?)\s+(?:ke\s+paas|ke\s+pass|ke\s+pas|ke\s+saamne|ke\s+samne|ke\s+peeche|ke\s+bagal\s+mein|"
    r"के\s+पास|के\s+सामने|के\s+पीछे|के\s+बगल\s+में|அருகில்|அருகே|பக்கத்தில்|பக்கத்துல|கிட்ட|எதிரில்|எதிரே|"
    r"எதிர்ல|பின்னால்|பின்னாடி|pakkathula|pakkathil|kitta|ethirla|ethire|pinnadi)$", re.I)
KEEP_DIRECTION = re.compile(r"^(opp\.?|opposite|behind|in front of|next to|beside)\b", re.I)
# start of the real address inside a clause: "it should be Flat 302" -> "Flat 302"
HOUSE_START = re.compile(r"\b(?:flat|house|h\.?\s?no|plot|room|door|shop|block|bldg|building|makan|ghar|veedu|kadhavu)\b|हाउस|"
                         r"\bno\.?\s*\d|\b[A-Z]{1,2}-\d|\b\d|मकान|फ्लैट|फ़्लैट|प्लॉट|घर|கதவு எண்|வீட்டு எண்|எண்|வீடு|பிளாட்", re.I)
TIME_EXPR = re.compile(r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm|baje|bje)\b|\b\d{1,2}\s*(?:-|–|to)\s*\d{1,2}\b|"
                       r"\b\d\s*(?:days?|din)\b|\b(?:after|before|b4|till)\s+\d{1,2}\b|\d+\s*%|\d{1,2}\s*(?:बजे|மணி)|"
                       r"\b\d{1,2}(?:st|nd|rd|th)\b|\d{1,2}\s*(?:tarikh|tareekh|तारीख|தேதி)|\d{1,2}\s*(?:से|முதல்)\s*\d{1,2}|"
                       r"(?:₹|rs\.?|inr)\s*\d+|\b\d{2,5}\s*(?:rs|rupees|rupaye|रुपये|ரூபாய்)\b|\b\d{3,5}\s+(?:ready|cash)\b", re.I)
# a number alone is not an address: it needs a pincode, an address word or a house word
HOUSE_WORD = re.compile(r"\b(?:flat|house|h\.?\s?no|plot|room|door|shop|block|bldg|building|makan|no\.?\s*\d)|"
                        r"\b[A-Z]{1,2}-?\d|\b\d+\s*/\s*\d+|\b\d+-?[A-Za-z]\b|मकान|फ्लैट|प्लॉट|हाउस|வீடு|பிளாட்|எண்|-बी\b", re.I)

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


def find_pincodes(text: str, strict: bool = False) -> list[str]:
    """5-7 digit runs (not part of a 10-digit phone). Labelled ones first.
    strict: an unlabelled number only counts if it is exactly 6 digits ("15000 ke under" is a price)."""
    found: list[tuple[int, str]] = []
    for m in PIN_RE.finditer(text):
        digits = m.group(1).replace(" ", "")
        labelled = m.group(0).strip() != m.group(1).strip()
        if strict and not labelled and len(digits) != 6:
            before, after = text[:m.start(1)].rstrip(), text[m.end(1):].lstrip()
            standalone = (not before or before.endswith((",", ":", "-"))) and (not after or after[0] in ",.।")
            if not standalone:
                continue
        found.append((0 if labelled else 1, digits))
    found.sort(key=lambda x: x[0])
    return [d for _, d in found]


def valid_pincode_format(pin: str) -> bool:
    return bool(re.fullmatch(r"[1-9]\d{5}", pin or ""))


CITIES = {"mumbai", "delhi", "new delhi", "bengaluru", "bangalore", "chennai", "hyderabad", "pune", "kolkata",
          "lucknow", "patna", "jaipur", "coimbatore", "madurai", "gurugram", "gurgaon", "noida", "ahmedabad",
          "thane", "navi mumbai", "indore", "nagpur", "bhopal", "surat", "kanpur", "ghaziabad", "faridabad",
          "jabalpur", "varanasi", "agra", "chandigarh", "kochi", "trichy", "salem", "vizag", "visakhapatnam",
          "hyd", "blr", "vellore", "tiruppur", "erode", "tirunelveli", "mysuru", "mysore", "dehradun", "kota", "ranchi",
          "raipur", "bhubaneswar", "guwahati", "ludhiana", "amritsar", "meerut", "prayagraj", "allahabad",
          "मुंबई", "दिल्ली", "नई दिल्ली", "लखनऊ", "पटना", "जयपुर", "भोपाल", "इंदौर", "कानपुर", "नागपुर",
          "फरीदाबाद", "गुरुग्राम", "नोएडा", "गाज़ियाबाद", "गाजियाबाद", "वाराणसी", "आगरा", "कोटा", "देहरादून",
          "रांची", "रायपुर", "मेरठ", "प्रयागराज", "पुणे", "अहमदाबाद", "सूरत", "जबलपुर",
          "சென்னை", "கோயம்புத்தூர்", "மதுரை", "திருச்சி", "சேலம்", "வேலூர்", "ஈரோடு", "திருப்பூர்", "திருநெல்வேலி"}


def _landmark_from(seg: str) -> str | None:
    """'landmark: near X' -> 'X'; 'behind X' -> 'behind X'; 'X ke paas' -> 'X'; 'X ke peeche wali gali' -> whole."""
    seg = LANDMARK_TAIL.sub("", seg)
    labelled = bool(LANDMARK_LABEL.match(seg))
    if labelled:
        seg = LANDMARK_LABEL.sub("", seg).strip()
        if not seg:
            return None
    m = LANDMARK_SUFFIX.match(seg)
    if m:
        return m.group(1).strip()
    if LANDMARK_START.match(seg):
        m = LANDMARK_PREFIX.match(seg)
        direction, name = m.group(1), m.group(2).strip()
        return f"{direction} {name}" if direction and KEEP_DIRECTION.match(direction) else name
    if labelled or (LANDMARK_ANYWHERE.search(seg) and not re.search(r"\d", seg)):
        return seg
    return None


def parse_address(text: str, city: str | None = None, strict: bool = True) -> dict:
    """Returns {line1, landmark, pincode, city, has_address}. Missing parts are None.
    city is set only when the customer named a known city; it is kept out of line1."""
    cities = CITIES | ({city.lower()} if city else set())
    # "landmark: X" / "pincode: 123456" must not be split as sentences
    text = re.sub(rf"\b(landmark|{PIN_LABEL})\s*[:\-]\s*", r"\1 ", text, flags=re.I)
    # "pincode 600020, 600028 illa": a number the customer rejects is neither the pincode nor the address
    text = re.sub(r"[,.]?\s*\b\d{6}\s+(?:illa|illai|nahi|nahin|not|no|नहीं|இல்ல)\b[,.]?", ",", text, flags=re.I)
    pins = find_pincodes(text, strict=strict)
    pincode = pins[0] if pins else None

    text = re.sub(r"(?<=[\w\d])\s+(landmark|लैंडमार्क|லேண்ட்மார்க்)\b", r", \1", text, flags=re.I)
    # "Bhopal 462016 near Bittan Market": what follows the pincode is a landmark, not the city
    text = re.sub(r"(?<=\d{6})\s+(near|nr\.?|opp\.?|opposite|behind|next to|beside|landmark)\b", r", \1", text, flags=re.I)
    parts = [p.strip() for p in SPLIT_RE.split(text.strip()) if p.strip()]
    landmark = None
    found_city = None
    addr_parts = []
    for p in parts:
        # a landmark given as its own sentence: "Landmark is near Botanical Garden." / "Near the D-Mart."
        lm = _landmark_from(p.strip(".। ")) if "," not in p and (not re.search(r"\d", p) or LANDMARK_LABEL.match(p)) else None
        if lm:
            landmark = lm
        elif "," in p or re.search(r"\d", p):  # complaint clauses ("House no is missing.") have neither
            addr_parts.append(p)
    body = ", ".join(addr_parts) if addr_parts else text

    line_segs: list[str] = []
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
        lm = _landmark_from(seg)
        if lm:
            landmark = lm
            continue
        # drop a trailing city name: "Kurla west mumbai" -> "Kurla west"
        low = seg.lower()
        if low in cities:  # "New Delhi" on its own: don't let "delhi" strip leave "New"
            found_city = seg
            continue
        for c in sorted(cities, key=len, reverse=True):
            if low.endswith(" " + c) and len(low) > len(c) + 1:
                found_city = seg[len(seg) - len(c):]
                seg = seg[: len(seg) - len(c)].strip()
                break
        if seg.lower() in cities:
            found_city = seg
            continue
        if FILLER.match(seg):
            continue
        line_segs.append(seg)

    # line1 starts at the house number: drop leading chatter ("Hi, my building name was missing")
    while line_segs and not re.search(r"\d", TIME_EXPR.sub("", line_segs[0])):
        line_segs.pop(0)
    if line_segs:
        m = HOUSE_START.search(line_segs[0])
        if m and m.start() > 0:
            line_segs[0] = line_segs[0][m.start():].strip(" -:")

    # A usable address needs a house/flat/plot number (not a time like "5pm"): the desk's #1 complaint.
    has_address = any(re.search(r"\d", TIME_EXPR.sub("", s)) for s in line_segs) and \
        bool(pincode or any(ADDRESS_WORDS.search(s) or HOUSE_WORD.search(s) for s in line_segs))
    line1 = ", ".join(line_segs) if has_address else None
    return {"line1": line1, "landmark": landmark, "pincode": pincode, "has_address": has_address,
            "city": found_city.strip().title() if found_city and found_city.isascii() else found_city}
