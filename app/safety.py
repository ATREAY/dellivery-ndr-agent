"""Last line of defence on every outbound agent message: no promises of refunds, discounts,
cashback or free delivery, in any of the four languages. Templates are written not to trigger
this. If something ever does (e.g. a future template edit), the message is blocked and the
conversation is handed to a human."""
import re

PROMISE_RE = re.compile(
    r"(we|i)\s*('ll|\s+will|\s+can|\s+shall)\s+(give|offer|provide|process|issue|arrange|add)\b[^.!?]{0,40}"
    r"(discount|refund|cashback|cash back|coupon|free|% off)|"
    r"you\s*('ll|\s+will)\s+(get|receive)\b[^.!?]{0,30}(discount|refund|cashback|coupon|free)|"
    r"\d+\s?%\s?(off|discount)|free (delivery|shipping)|"
    r"(discount|refund|cashback)\s+(de|de denge|denge|milega|mil jayega|kar denge|kar dunga)\b|"
    r"(छूट|डिस्काउंट|रिफंड|कैशबैक)\s*(दे|देंगे|मिलेगा|मिलेगी|कर देंगे)|मुफ़्त डिलीवरी|मुफ्त डिलीवरी|"
    r"(தள்ளுபடி|ரீஃபண்ட்|கேஷ்பேக்)\s*(தருவோம்|கிடைக்கும்|தருகிறோம்)|இலவச டெலிவரி",
    re.I)


def violates(text: str) -> str | None:
    m = PROMISE_RE.search(text or "")
    return m.group(0) if m else None
