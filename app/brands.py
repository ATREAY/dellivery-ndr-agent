import functools

import yaml

from .config import settings


@functools.lru_cache(maxsize=1)
def _load() -> dict:
    try:
        with open(settings.brands_file, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except FileNotFoundError:
        return {}


def brand_config(brand: str | None) -> dict:
    data = _load()
    cfg = dict(data.get("default") or {})
    cfg.setdefault("tone", "friendly")
    cfg.setdefault("allowed_actions", ["reattempt", "address", "payment_mode", "rto"])
    cfg.setdefault("languages", ["en", "hinglish", "hi", "ta"])
    cfg.setdefault("support_contact", "support@dellivery.example")
    cfg.setdefault("quiet_hours", None)
    cfg.setdefault("max_unclear_before_handoff", 3)
    cfg.update((data.get("brands") or {}).get(brand or "", {}) or {})
    return cfg


def all_brands() -> dict:
    return _load()
