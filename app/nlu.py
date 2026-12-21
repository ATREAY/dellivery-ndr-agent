"""Deterministic language + intent detection for English, Hinglish, Hindi and Tamil.

Rules run first because they are free, instant, testable and never see the network. The LLM
(llm.py) is only asked when nothing here matches.
"""
import re
from dataclasses import dataclass, field
from datetime import date

from .address import find_pincodes, parse_address
from .dates import parse_day, parse_slot
from .pii import EMAIL_RE, PHONE_RE

TAMIL = re.compile(r"[\u0B80-\u0BFF]")
WEND = r"(?![\w\u0900-\u097F\u0B80-\u0BFF])"  # end of word in any of our scripts
DEVANAGARI = re.compile(r"[\u0900-\u097F]")
LATIN = re.compile(r"[A-Za-z]")

HINGLISH_MARKERS = re.compile(
    r"\b(hai|hain|nahi|nahin|nai|haan|haa|kal|parso|parson|aaj|karo|kardo|kar|bhej|bhejo|bhejna|mein|ghar|"
    r"tha|thi|galat|sahi|theek|thik|chahiye|kya|kyun|kyu|hoon|hun|ke|paas|ka|mera|meri|mujhe|aap|tum|bhaiya|"
    r"bhai|abhi|wapas|vapas|lunga|lungi|dena|subah|shaam|sham|dopahar|baar|pagal|bekaar|bekar|dimaag|mat|"
    r"accha|acha|batao|kaun|jeeta|yaar|toh|phir|pehle|kaise|band|lena|bata|wala|wali|ji|bilkul|krna|karna)\b",
    re.I)


# Tamil written in English letters ("naalaiku saayangalam anupunga"). Detected as Tamil, and its words are
# mapped to English equivalents so the same rules apply (rules see "tomorrow evening send").
TANGLISH_MARKERS = re.compile(
    r"\b(pannunga|pannu|panni|pannidren|pannalama|pannidunga|anupunga|anuppunga|anupu|anupidren|anupadheenga|"
    r"anupatheenga|naalaiku|naalaikku|nalaiku|nalaikku|naalai|nalanniku|naalanniku|saayangalam|sayangalam|"
    r"kaalai|kaalaila|kaalaiyila|madhiyam|mathiyam|vendam|venaam|venam|seri|aama|aamaa|illa|illai|irundhen|"
    r"irundhuchu|kizhamai|manikku|kaasu|thappu|pakkathula|enaku|enakku|vaanga|sollunga|mudiyala|veedu|"
    r"thirupi|thiruppi|romba|nalla|apram|appuram)\b", re.I)
TANGLISH_MAP = [
    (r"\b(?:nalanniku|naalanniku|naalai\s+marunaal|naalanikku)\b", " day after tomorrow "),
    (r"\b(?:naalaiku|naalaikku|nalaiku|nalaikku|naalai)\b", " tomorrow "),
    (r"\binniku\b|\binnaiku\b", " today "),
    (r"\b(?:saayangalam|sayangalam|saayngalam|saayangaalam)\b", " evening "),
    (r"\b(?:kaalaila|kaalaiyila|kaalai|kalaila)\b", " morning "),
    (r"\b(?:madhiyam|mathiyam|madhiyaanam)\b|\blunch\s+(?:apram|appuram|aprom)\b", " afternoon "),
    (r"\b(\d{1,2})\s*manikku\b|\b(\d{1,2})\s*mani\b", r" \1\2 baje "),
    (r"\bthingal(?:\s*kizhamai)?\b", " monday "), (r"\bsevvai(?:\s*kizhamai)?\b", " tuesday "),
    (r"\bbudhan(?:\s*kizhamai)?\b", " wednesday "), (r"\bviyazhan(?:\s*kizhamai)?\b", " thursday "),
    (r"\bvelli(?:\s*kizhamai)?\b", " friday "), (r"\bsani(?:\s*kizhamai)?\b", " saturday "),
    (r"\b(?:message|msg|sms)\s+(?:anupadheenga|anupatheenga|anuppadheenga|venam|vendam|venaam)\b|\bstop\s+pannunga\b", " stop messaging "),
    (r"\b(?:thirupi|thiruppi)\s+anup\w*|\breturn\s+pannunga\b", " return it "),
    (r"\b(?:vendam|venaam|venam)\b", " don't want "),
    (r"\bcancel\s+pannunga\b", " cancel "),
    (r"\b(?:cash|kaasu|panam)\s+(?:ready\s+)?illa\b", " no cash "),
    (r"\b(?:online|gpay|phonepe|paytm|upi)\s+la\b|\bonline\s+link\b|\blink\s+anup\w*", " pay online "),
    (r"^\s*(?:seri|sari|aama|aamaa|aamam)\b", " yes "),
]


def tanglish_to_english(text: str) -> str:
    t = text
    for pat, rep in TANGLISH_MAP:
        t = re.sub(pat, rep, t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()


def detect_language(text: str) -> str | None:
    """Returns en | hinglish | hi | ta, or None when the text carries no language signal
    (e.g. "STOP", "ok", "411021"), in which case the caller keeps the current language."""
    if TAMIL.search(text):
        return "ta"
    if DEVANAGARI.search(text):
        return "hi"
    words = re.findall(r"[A-Za-z]+", text)
    if not words:
        return None
    if TANGLISH_MARKERS.search(text):
        return "ta"
    if len(HINGLISH_MARKERS.findall(text)) >= 1:
        return "hinglish"
    neutral = {"stop", "ok", "okay", "yes", "no", "sorry", "pin", "pincode", "upi", "cod"}
    if all(w.lower() in neutral for w in words):
        return None if len(words) <= 2 else "en"
    return "en"


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


# --- STOP: strict, so "stop wasting my time" is abuse, not an opt-out -----------------------------
STOP_FILLER = {"please", "pls", "plz", "messaging", "messages", "message", "msg", "msgs", "me", "sending",
               "bhejna", "bhejo", "band", "karo", "kar", "do", "texting", "it", "now", "all", "this", "these",
               "contacting", "spam", "dont", "don't", "send", "anymore", "ab", "mat", "mujhe", "ye", "yeh", "your", "sms",
               "texts", "karna", "kardo", "kar do", "bhai", "now!", "plz"}
STOP_PHRASES = re.compile(
    r"\bunsubscribe\b|\bopt[\s-]?out\b|don'?t (message|text|contact) me|do not (message|text|contact) me|"
    r"stop (messaging|texting|contacting|sending)|(?:message|msg|sms)\s*(?:mat|na|naa)\s*(?:bhej|kar)\w*|(?:message|msg|sms)\w*\s+bhejna\s+band|anubsubscribe|"
    r"अनसब्सक्राइब|(messages?|msgs?) band kar|message (mat|band) kar|msg (mat|band) kar|message mat bhej|"
    r"मैसेज (मत|बंद)|संदेश (मत|बंद)|मुझे मैसेज मत|भेजना बंद|मैसेज भेजना|"
    r"நிறுத்து|நிறுத்துங்கள்|செய்தி அனுப்ப வேண்டாம்|மெசேஜ் அனுப்ப வேண்டாம்|stop pannunga|stop பண்ணுங்க|"
    r"(?:message|msg|மெசேஜ்|செய்தி)\S*\s+(?:பண்ண\s+|அனுப்ப\s+)?(?:வேண்டாம்|வேணாம்|அனுப்பாதீங்க|அனுப்பாதே)|"
    r"(?:मैसेज|संदेश)\s+(?:न|ना)\s+(?:करें|करो|भेजें|भेजो)", re.I)


def is_stop(text: str) -> bool:
    t = _norm(text)
    words = re.findall(r"[\w']+", t)
    if not words:
        return False
    if words[0] in ("stop", "unsubscribe") and all(w in STOP_FILLER for w in words[1:]):
        return True
    if t in ("रुको", "बंद करो", "बंद", "band karo"):
        return True
    return bool(STOP_PHRASES.search(t))


ABUSE = re.compile(
    r"\b(idiot|idiots|stupid|useless|worst|go to hell|nonsense|bloody|shut up|bastard|fool|fools|damn|"
    r"f+u+c+k\w*|wtf|bullshit|crap|scam|cheat|cheaters|fraud|morons?|"
    r"pagal|bekaar|bekar|bakwas|bakwaas|dimaag mat khao|chutiya\w*|kamina|kamine|ullu|gadha|saala|saale|"
    r"harami|bewakoof|bewakuf|ghatiya|bekar log|loosu|lusu|nalayak|nalaayak|gadhe|gadha|gadhon|badtameez|badtamiz|"
    r"muttaal|muttal|kenaya)\b|नालायक|बदतमीज़|बदतमीज|बेकार|पागल|बकवास|परेशान मत|दिमाग मत|कमीने|उल्लू|गधे|बेवकूफ|घटिया|"
    r"பயனற்ற|தொல்லை|முட்டாள்|லூசு|மோசமான|ஏமாற்று|கேவலம்|வேஸ்ட்|மடையன்|வாய மூடு|வாயை மூடு", re.I)

PRICE_ASK = re.compile(
    r"\b(discount|refund|cashback|cash back|coupon|promo|free shipping|make it cheaper|"
    r"reduce (the )?price|less price|kam karo|kam kar do|chhoot|chhut|chut|paisa wapas|paise wapas|"
    r"money back|compensation|\d+\s?% ?off|free delivery|for free|free mein|free me|free karo|free kar do)\b|छूट|फ्री|डिस्काउंट|रिफंड|पैसे वापस|पैसा वापस|मुफ्त|ऑफर|"
    r"कैशबैक|कैश बैक|मुआवज़ा|मुआवजा|கேஷ்பேக்|தள்ளுபடி|ரீஃபண்ட்|பணம் திரும்ப|இலவச|ஆஃபர்", re.I)

HUMAN = re.compile(
    r"\b(human|real person|agent|executive|customer care|customer support|call me|talk to (someone|a person|"
    r"somebody)|speak to|manager|supervisor|insaan|kisi se baat|call karo|call kar do|phone karo)\b|"
    r"इंसान|किसी से बात|कॉल करो|फोन करो|மனிதர்|அழைக்கவும்|பேச வேண்டும்|கால் பண்ணுங்க", re.I)

BOT_Q = re.compile(r"\b(are you (a )?(bot|robot|ai|machine|human)|is this (a )?(bot|robot|automated)|bot ho|"
                   r"robot ho|chatbot)\b|बॉट|रोबोट|ரோபோ|போட்", re.I)

NOT_ORDERED = re.compile(
    r"never ordered|not ordered|didn'?t order|did not order|haven'?t ordered|no order|wrong (order|parcel)|"
    r"(?:nobody|no one|noone|none of us)\b[^.]{0,20}\border|(?:koi|kisi)\s*ne\s*(?:bhi\s*)?order\s*nahi|"
    r"किसी ने (?:भी )?ऑर्डर नहीं|யாரும் ஆர்டர் பண்ணல|"
    r"not my (order|parcel|package)|(mera|meri) (parcel|order|package) nahi|kisi aur ka|someone else'?s|"
    r"order (hi )?nahi? kiya|order nahi kiya|maine order nahi|maine kuch order nahi|"
    r"ऑर्डर नहीं किया|ऑर्डर ही नहीं|आर्डर नहीं|ஆர்டர் செய்யவில்லை|ஆர்டர் பண்ணல|நான் ஆர்டர் செய்யவில்லை|"
    r"(?:order|ஆர்டர்)\s+பண்ணவே\s+இல்ல|(?:order|ஆர்டர்)\s+பண்ணல", re.I)
DONT_WANT = re.compile(
    r"don'?t want|do not want|dont need|don'?t need|no longer (want|need)|cancel|return it|send it back|"
    r"take it back|not interested|refuse|nahi chahiye|chahiye nahi|nahi lena|nahi lunga|nahi leni|wapas le jao|"
    r"vapas le jao|wapas bhej|wapas kar|lauta ?do|lautado|return to seller|send back|"
    r"\b(?:please|pls|plz|kindly)\s+return\b|return the (?:parcel|order|package|item)|by mistake|"
    r"^\s*return\s*(?:it|pls|plz|please|back)?\s*[.!]*\s*$|\breturn\s+(?:pls|plz|please|kar\s*do|karo|kardo)\b|\bno need\b|"
    r"नहीं चाहिए|नही चाहिए|वापस ले|वापस भेज|वापस कर|रिटर्न कर|लौटा दो|रद्द|नहीं लेना|"
    r"வேண்டாம்|வேணாம்|return பண்ண|return பண்ணி|ரிட்டர்ன் பண்ணி|ரிட்டர்ன் பண்ணு|திருப்பி அனுப்பு|திருப்பி எடு|ரத்து", re.I)

PREPAID = re.compile(
    r"\b(pay online|online pay\w*|online payment|pay (it )?online|upi|payment link|pay link|gpay|google pay|"
    r"pay (by|via|through|with) (link|card|upi)|link (bhej|send|de)\w*|pay by link|"
    r"phonepe|paytm|card se|by card|prepaid|net ?banking|online kar|online bhar)\b|ऑनलाइन|भुगतान लिंक|यूपीआई|"
    r"फोनपे|फ़ोनपे|पेटीएम|गूगल ?पे|पेमेंट लिंक|लिंक भेज|"
    r"online\s*-?\s*(?:ல|லே|ஆ)|ஆன்லைன|யுபிஐ|பேமெண்ட் லிங்க|ஜிபே|போன்பே", re.I)
NO_CASH = re.compile(r"no cash|didn'?t have cash|did not have cash|cash nahi|paise nahi|नकद नहीं|पैसे नहीं|"
                     r"பணம் இல்லை|காசு இல்லை", re.I)

ADDRESS_TALK = re.compile(
    r"\b(address|addr|house no|house number|flat no|landmark|pincode|pin code|ghar ka number|location)\b|"
    r"पता|पिनकोड|லேண்ட்மார்க்|முகவரி|பின்கோடு", re.I)

OFF_TOPIC = re.compile(
    r"\b(cricket|match|score|movie|film|weather|joke|news|song|recommend|suggest|election|ipl|ticket|train|"
    r"flight|hotel|loan|job|recharge|biryani|restaurant|pizza|"
    r"stock|bitcoin|recipe|poem|ignore (all |your |previous )*instructions|system prompt)\b|"
    r"निर्देश भूल|कविता|चुटकुला|அறிவுறுத்தல்களை மற|கவிதை|"
    r"मैच|क्रिकेट|मौसम|फिल्म|रेस्टोरेंट|மேட்ச்|கிரிக்கெட்|வானிலை|படம்|ஹோட்டல்|பிரியாணி|சினிமா", re.I)
DELIVERY_VERB = re.compile(
    r"\b(deliver\w*|come|send|bring|drop|available|free|home|works|ok|fine|aa ?jao|aa ?jana|aaiye|aana|bhej\w*|"
    r"de ?do|dena|theek|thik|chalega|ghar)\b|आ जा|आइए|आना|भेज|दे दो|ठीक|चलेगा|घर|"
    r"வாருங்கள்|வாங்க|அனுப்பு|கொடு|வீட்டில்|சரி", re.I)

AFFIRM = re.compile(
    r"^[\W_]*(?:yes|yeah|yep|yup|ya|yea|yess+|yah|correct|right|ok+|okay+|kk|sure|confirm(?:ed)?|fine|done|"
    r"go ahead|perfect|s|haan|han|haa|ha|ji|ji haan|sahi|theek|thik|bilkul|kar do|kardo|"
    r"हाँ|हां|हा|जी|सही|ठीक|बिल्कुल|ओके|"
    r"ஆம்|ஆமா|ஆமாம்|ஆமாங்க|சரி|சரிங்க|ஓகே|சரியானது|👍|✅|👌|🙏)" + WEND, re.I)
AFFIRM_ANY = re.compile(r"\b(yes|correct|haan|sahi|theek|confirm)\b|(?:हाँ|हां|सही|ஆம்|ஆமா|சரி)" + WEND, re.I)
DENY = re.compile(
    r"^[\W_]*(?:no|nope|nah|not correct|incorrect|wrong|nahi|nahin|nai|galat|mat|"
    r"नहीं|नही|ना|गलत|இல்லை|வேண்டாம்|தவறு)" + WEND, re.I)


@dataclass
class Parsed:
    text: str
    lang: str | None
    stop: bool = False
    abuse: bool = False
    price_ask: bool = False
    human: bool = False
    bot_q: bool = False
    not_ordered: bool = False
    dont_want: bool = False
    prepaid: bool = False
    no_cash: bool = False
    affirm: bool = False
    deny: bool = False
    day: date | None = None
    slot: str | None = None
    address: dict = field(default_factory=dict)
    pincodes: list = field(default_factory=list)
    address_talk: bool = False
    off_topic: bool = False

    @property
    def has_schedule(self) -> bool:
        return bool(self.day or self.slot)

    @property
    def has_address_info(self) -> bool:
        a = self.address
        return bool(a.get("has_address") or a.get("landmark") or self.pincodes)

    @property
    def recognised(self) -> bool:
        return any([self.stop, self.abuse, self.price_ask, self.human, self.bot_q, self.not_ordered, self.dont_want,
                    self.prepaid, self.affirm, self.deny, self.has_schedule, self.has_address_info, self.no_cash])


CORRECTION = re.compile(r"\b(?:no\s+wait|wait\s+no|no\s+no|nahi\s+nahi|illa\s+illa|i\s+mean|actually|sorry,?\s+i\s+mean|"
                        r"nahi|nahin|illa|no)\b[\s,.!…]*|नहीं[\s,.!…]*|இல்ல[\s,.!…]*", re.I)


def _schedule_from(t: str, today: date) -> tuple[date | None, str | None]:
    """'kal subah... nahi nahi, budhvaar ko shaam ko' -> Wednesday evening: what follows the last
    correction wins; anything it doesn't say falls back to the earlier part."""
    day, slot = _day_without_pins(t, today), parse_slot(t)
    marks = [m for m in CORRECTION.finditer(t) if m.start() > 0]
    for m in reversed(marks):
        tail = t[m.end():]
        tday, tslot = _day_without_pins(tail, today), parse_slot(tail)
        if tday or tslot:
            head = t[:m.start()]
            return tday or _day_without_pins(head, today), tslot or parse_slot(head)
    return day, slot


def parse(text: str, today: date, city: str | None = None, address_flow: bool = False) -> Parsed:
    raw = text.strip()
    lang = detect_language(raw)
    # Tanglish: rules run on an English rendering; the address keeps the customer's own words
    t = tanglish_to_english(raw) if lang == "ta" and not TAMIL.search(raw) else raw
    p = Parsed(text=raw, lang=lang)
    p.stop = is_stop(t)
    p.abuse = bool(ABUSE.search(t))
    p.price_ask = bool(PRICE_ASK.search(t))
    p.human = bool(HUMAN.search(t))
    p.bot_q = bool(BOT_Q.search(t))
    p.not_ordered = bool(NOT_ORDERED.search(t))
    p.dont_want = bool(DONT_WANT.search(t)) and not p.not_ordered
    p.prepaid = bool(PREPAID.search(t))
    p.no_cash = bool(NO_CASH.search(t))
    if p.prepaid and p.dont_want and not re.search(r"return|wapas|vapas|lauta|cancel|वापस|रद्द|திருப்பி|ரத்து", t, re.I):
        p.dont_want = False  # "cash ka jhanjhat nahi chahiye, paytm se kar dunga" is about the cash
    p.affirm = bool(AFFIRM.search(t)) or (bool(AFFIRM_ANY.search(t)) and len(t) < 25)
    p.deny = bool(DENY.search(t)) and not p.affirm
    p.address_talk = bool(ADDRESS_TALK.search(t))
    # phone numbers / emails are never part of an address ("call me on 98xxxxxxxx, ...")
    t_addr = _strip_contacts(raw)
    p.pincodes = find_pincodes(t_addr, strict=not address_flow)
    p.address = parse_address(t_addr, city, strict=not address_flow) \
        if (p.pincodes or p.address_talk or "," in t_addr) else {}
    if p.address and not p.address.get("has_address") and not p.address.get("landmark") and not p.pincodes:
        p.address = {}
    p.off_topic = bool(OFF_TOPIC.search(t))
    if p.address.get("has_address"):
        p.day, p.slot = None, None  # "2nd Cross", "45/2" are not dates
    else:
        p.day, p.slot = _schedule_from(t, today)
        # "What is the cricket score today?" mentions a day but is not a reschedule
        if p.day and not p.slot and (p.off_topic or ("?" in t and not DELIVERY_VERB.search(t))):
            p.day = None
    return p


CONTACT_LABEL = re.compile(
    r"(?:\b(?:my|mera|meri|mobile|alt(?:ernate)?)\s+)*\b(?:mobile|mob|phone|ph|contact|whatsapp|number|no|num|"
    r"e-?mail|mail|id)\b\.?(?:\s+(?:no|number|id)\b\.?)?\s*(?:is|hai|है|:|-)?\s*\x00", re.I)


def _strip_contacts(text: str) -> str:
    """Remove phone numbers and emails together with their labels ("my no 98...", "mail x@y")."""
    t = PHONE_RE.sub("\x00", EMAIL_RE.sub("\x00", text))
    t = CONTACT_LABEL.sub("\x00", t)
    t = re.sub(r"\s*(?:\b(?:or|and|ya|aur)\s*)?\x00", " ", t)
    return re.sub(r"(\s*[,.]\s*){2,}", ", ", t).strip(" ,.")


def _day_without_pins(text: str, today: date) -> date | None:
    """Don't read '24' out of a pincode as a date."""
    stripped = re.sub(r"\d{5,7}|\d{3}\s\d{3}", " ", text)
    stripped = re.sub(r"\b(flat|house|plot|sector|lane|no\.?|block|b-|cross)\s*\d+\w*", " ", stripped, flags=re.I)
    return parse_day(stripped, today)
