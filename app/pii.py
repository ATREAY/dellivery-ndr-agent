"""PII masking for anything that leaves our process (LLM prompts) or lands in logs.

Policy (see docs/decisions.md):
- Phone numbers, emails, 6-digit pincodes and other long digit runs -> placeholders.
- Known customer name -> [NAME].
- Address text is never sent to the LLM at all: address extraction is done locally (address.py),
  and the LLM only ever sees a masked message to classify intent.
"""
import hashlib
import logging
import re

PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{9}(?!\d)")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
API_KEY_RE = re.compile(r"tms_[A-Za-z0-9]{8,}")
DIGITS_RE = re.compile(r"\d{4,}")
HOUSE_RE = re.compile(r"(?i)\b(flat|house|h\.?no\.?|plot|door|no\.?)\s*[-#]?\s*[A-Z]?-?\d+[A-Z]?\b")


def mask(text: str, names: list[str] | None = None) -> str:
    if not text:
        return text
    out = EMAIL_RE.sub("[EMAIL]", text)
    out = API_KEY_RE.sub("[API_KEY]", out)
    out = PHONE_RE.sub("[PHONE]", out)
    out = HOUSE_RE.sub("[HOUSE_NO]", out)
    out = DIGITS_RE.sub("[NUM]", out)
    for n in names or []:
        for part in {n, *n.split()}:
            if part and len(part) > 2:
                out = re.sub(re.escape(part), "[NAME]", out, flags=re.IGNORECASE)
    return out


def phone_hash(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")[-10:]
    return hashlib.sha256(("dlv:" + digits).encode()).hexdigest()[:24]


def mask_phone_display(phone: str) -> str:
    d = re.sub(r"\D", "", phone or "")
    return ("XXXXXX" + d[-4:]) if len(d) >= 4 else "XXXX"


class PIIFilter(logging.Filter):
    """Masks every log record, so a stray f-string with a phone number can't leak."""

    def filter(self, record: logging.LogRecord) -> bool:
        # Mask the template and each argument separately: some formatters (uvicorn's access log)
        # read record.args directly, so they must stay a tuple of the same length.
        if isinstance(record.msg, str):
            record.msg = mask(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(mask(a) if isinstance(a, str) else a for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: mask(v) if isinstance(v, str) else v for k, v in record.args.items()}
        return True


def setup_logging() -> None:
    root = logging.getLogger()
    if not any(isinstance(f, PIIFilter) for h in root.handlers for f in h.filters):
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        handler.addFilter(PIIFilter())
        root.handlers = [handler]
        root.setLevel(logging.INFO)
    for name in ("uvicorn.access", "httpx"):
        # httpx logs full URLs; uvicorn access logs paths. Both go through the PII filter.
        for h in logging.getLogger(name).handlers:
            h.addFilter(PIIFilter())
    logging.getLogger("httpx").setLevel(logging.WARNING)
