"""All configuration comes from environment variables (see .env.example)."""
import os


def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


class Settings:
    def __init__(self) -> None:
        self.database_url = os.getenv("DATABASE_URL", "sqlite:///./dellivery.db")
        self.tms_base_url = os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net").rstrip("/")
        # Our own tenant key, used by the poller and the ops console. Eval calls bring their own key.
        self.tms_api_key = os.getenv("TMS_API_KEY", "")
        self.tms_rate_per_min = float(os.getenv("TMS_RATE_PER_MIN", "25"))  # TMS allows 30; keep headroom
        self.tms_max_retries = int(os.getenv("TMS_MAX_RETRIES", "4"))
        self.tms_timeout_s = float(os.getenv("TMS_TIMEOUT_S", "8"))
        # Max seconds a live customer reply / eval hook may spend on TMS calls before deferring to the outbox
        self.live_budget_s = float(os.getenv("LIVE_BUDGET_S", "20"))

        self.enable_eval_hooks = _bool("ENABLE_EVAL_HOOKS", True)
        self.enable_poller = _bool("ENABLE_POLLER", False)
        self.enable_jobs = _bool("ENABLE_JOBS", True)
        self.poll_interval_s = int(os.getenv("POLL_INTERVAL_S", "120"))
        # Only auto-open chats for NDRs this fresh; older ones go to the ops backlog.
        self.auto_contact_max_age_h = float(os.getenv("AUTO_CONTACT_MAX_AGE_H", "2"))
        self.public_url = os.getenv("PUBLIC_URL", "").rstrip("/")

        self.reminder_after_min = float(os.getenv("REMINDER_AFTER_MIN", "30"))
        self.handoff_after_reminder_min = float(os.getenv("HANDOFF_AFTER_REMINDER_MIN", "60"))

        # Optional LLM fallback (any OpenAI-compatible endpoint: Groq, Gemini, Ollama...)
        self.llm_base_url = os.getenv("LLM_BASE_URL", "").rstrip("/")
        self.llm_api_key = os.getenv("LLM_API_KEY", "")
        self.llm_model = os.getenv("LLM_MODEL", "")
        # Notional list price, INR per 1M tokens, for honest cost-per-rescue reporting
        self.llm_inr_per_m_in = float(os.getenv("LLM_INR_PER_M_IN", "8.5"))
        self.llm_inr_per_m_out = float(os.getenv("LLM_INR_PER_M_OUT", "34"))

        # STOP scope. "phone" blocks the person across all future shipments (right for production).
        # "shipment" matches the TMS model (opt-out is per AWB) and is the default because the
        # sandbox reuses the same fake phone numbers for every NDR. See docs/decisions.md.
        self.opt_out_scope = os.getenv("OPT_OUT_SCOPE", "shipment")
        # bonus: place a (browser-simulated) voice call when a customer stays silent after the reminder
        self.voice_calls = _bool("VOICE_CALLS", True)

        self.ops_user = os.getenv("OPS_USER", "ops")
        self.ops_password = os.getenv("OPS_PASSWORD", "dellivery-demo")
        self.session_secret = os.getenv("SESSION_SECRET", "change-me-in-prod")
        self.brands_file = os.getenv("BRANDS_FILE", os.path.join(os.path.dirname(__file__), "..", "config", "brands.yaml"))

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_base_url and self.llm_model)


settings = Settings()
