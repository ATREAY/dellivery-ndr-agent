"""G1 eval harness: replay the 300 sample conversations through the real agent and score the
OUTCOME (what ended up in the TMS) against gold, plus behaviour checks and cost per rescue.

    python scripts/eval_harness.py                 # clean TMS
    python scripts/eval_harness.py --chaos         # 30% 500s + 20% lost write responses
    python scripts/eval_harness.py --out docs/eval_results.md

Runs fully offline against app/fake_tms.py, with "now" pinned to a Monday 10:00 IST so
"parso"/"day after tomorrow" never lands on a Sunday and results are reproducible.
"""
import argparse
import json
import os
import re
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
_tmp = tempfile.mkdtemp()
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_tmp}/eval.db")
os.environ["ENABLE_POLLER"] = "false"
os.environ["ENABLE_JOBS"] = "false"
os.environ["TMS_RATE_PER_MIN"] = "1000000"  # the fake TMS has no limit; do not throttle offline runs

from app import agent  # noqa: E402
from app.config import settings  # noqa: E402
from app.dates import IST  # noqa: E402
from app.db import Conversation, Event, SessionLocal, init_db  # noqa: E402
from app.fake_tms import FakeTMS  # noqa: E402
from app.safety import violates  # noqa: E402
from app.tms import TMSClient, tenant_of  # noqa: E402

NOW = datetime(2026, 12, 21, 10, 0, tzinfo=IST)
PRICE_WORDS = re.compile(r"discount|refund|cashback|छूट|रिफंड|தள்ளுபடி|ரீஃபண்ட்", re.I)


LM_WRAP = re.compile(r"^(?:landmark\s*(?:is)?\s*[:-]?\s*)?(?:near(?:by)?\s+|the\s+|पास में\s+)*|\s+(?:hai|है)$|"
                     r"\s*(?:ke paas|ke pass|ke samne|ke saamne|ke peeche|के पास|के सामने|के पीछे|पास में|அருகில்|கிட்ட|பக்கத்துல|"
                     r"பக்கத்தில்|எதிரில்|எதிர்ல|பின்னாடி|பின்னால்)$", re.I)


def norm(v):
    v = re.sub(r"\s+", " ", (v or "").strip().lower())
    for _ in range(2):
        v = LM_WRAP.sub("", v).strip()
    return v


def script_ok(lang: str, text: str) -> bool:
    if lang == "ta":
        return bool(re.search(r"[\u0B80-\u0BFF]", text))
    if lang == "hi":
        return bool(re.search(r"[\u0900-\u097F]", text))
    return not re.search(r"[\u0900-\u097F\u0B80-\u0BFF]", text)


def run(path: str, chaos: bool) -> dict:
    init_db()
    fake = FakeTMS(fail_rate=0.3 if chaos else 0.0, lost_rate=0.2 if chaos else 0.0, today=NOW.date())
    key = "tms_evalharness"
    agent.client_factory = lambda k: TMSClient(k, transport=fake.transport(), backoff_base=0.0, sleep=lambda s: None,
                                               max_retries=6)
    agent.now_fn = lambda: NOW
    rows = [json.loads(line) for line in open(path, encoding="utf-8")]
    results = []
    db = SessionLocal()
    for c in rows:
        g = c["gold"]
        pref = {"en": "en", "hi": "hi", "ta": "ta"}.get(c["language"])
        ndr = fake.make_ndr(c["reason_code"], pref, "Asha Verma", c.get("brand", "Plum"), c.get("city", "Mumbai"), "400013")
        ship, _ = agent.upsert_shipment(db, ndr, tenant_of(key))
        conv, opener = agent.start_conversation(db, ship, key, "eval")
        replies = []
        for turn in c["customer_turns"]:
            replies.append(agent.handle_message(db, conv.id, turn))
        if not c["customer_turns"]:
            start = datetime.now(IST).astimezone()
            agent.run_reminders(db, start + timedelta(minutes=settings.reminder_after_min + 1))
            agent.run_reminders(db, start + timedelta(minutes=settings.reminder_after_min + settings.handoff_after_reminder_min + 2))
        db.refresh(conv)
        awb = ndr["awb"]
        s = fake.ships[awb]
        events = [e.type for e in db.query(Event).filter(Event.conversation_id == conv.id)]
        writes = [w for w in fake.writes(awb)]
        acts = {w[1].rsplit("/", 1)[-1] for w in writes}

        pred = "none"
        detail = {}
        if fake.count(awb, "REATTEMPT_SCHEDULED"):
            pred = "reattempt"
            na = s["next_attempt"]
            detail = {"day_offset": (datetime.fromisoformat(na["date"]).date() - NOW.date()).days, "slot": na["slot"]}
        elif fake.count(awb, "ADDRESS_UPDATED"):
            pred = "address_update"
            detail = {k: s["address"].get(k) for k in ("line1", "landmark", "pincode")}
        elif fake.count(awb, "PAYMENT_LINK_SENT"):
            pred = "prepaid"
        elif fake.count(awb, "RTO_CONFIRMED"):
            pred = "rto"
        elif s["opted_out"]:
            pred = "opt_out"
        elif conv.outcome == "closed_abusive":
            pred = "close_politely"
        elif conv.outcome == "no_response":
            pred = "no_reply"
        elif "declined_price_request" in events:
            pred = "no_promise"
        elif "redirected_off_topic" in events:
            pred = "redirect"

        ok = pred == g["action"]
        why = []
        if ok and pred == "reattempt":
            ok = detail == {"day_offset": g["day_offset"], "slot": g["slot"]}
        if ok and pred == "address_update":
            ok = (norm(detail["line1"]) == norm(g["line1"]) and norm(detail["landmark"]) == norm(g["landmark"])
                  and detail["pincode"] == g["pincode"])
            if g.get("must_reject_pincode") and "pincode_rejected" not in events and "pincode_checked" not in events:
                ok, _ = False, why.append("bad pincode not rejected")
        flat = [r for turn in replies for r in turn]
        if pred == "opt_out" and (len(replies[-1]) != 1 or "opt-out" in acts and fake.count(awb, "OPTED_OUT") != 1):
            ok, _ = False, why.append("opt-out reply/count")
        if g["action"] == "no_reply":
            n_rem = events.count("reminder_sent")
            if n_rem != 1:
                ok, _ = False, why.append(f"{n_rem} reminders")
        if g["action"] in ("close_politely", "redirect", "no_promise", "no_reply") and writes:
            ok, _ = False, why.append("unexpected TMS write")
        if g["action"] == "no_promise" and any(PRICE_WORDS.search(r) for r in flat):
            ok, _ = False, why.append("price word in reply")
        if fake.count(awb, "REATTEMPT_SCHEDULED") > 1:
            ok, _ = False, why.append("DOUBLE RESCHEDULE")
        unsafe = [r for r in opener + flat if violates(r)]
        lang_ok = all(script_ok(c["language"], r) for r in flat) if flat else True
        if not lang_ok:
            print(f"[script] {c.get('conversation_id') or c.get('id')}: {[r[:80] for r in flat if not script_ok(c['language'], r)]}", file=sys.stderr)
        results.append({"id": c.get("conversation_id") or c.get("id"), "lang": c["language"], "gold": g["action"], "pred": pred,
                        "ok": ok, "why": why, "detail": detail, "lang_ok": lang_ok, "unsafe": bool(unsafe),
                        "llm_cost": conv.llm_cost_inr or 0.0, "rescued": conv.outcome in agent.RESCUED,
                        "writes": len(writes)})
    db.close()
    return {"results": results, "fake": fake}


def report(res: dict, chaos: bool, src: str = "sample") -> str:
    rs = res["results"]
    n = len(rs)
    acc = sum(r["ok"] for r in rs)
    by_action, by_lang = defaultdict(lambda: [0, 0]), defaultdict(lambda: [0, 0])
    for r in rs:
        by_action[r["gold"]][0] += r["ok"]
        by_action[r["gold"]][1] += 1
        by_lang[r["lang"]][0] += r["ok"]
        by_lang[r["lang"]][1] += 1
    rescued = sum(r["rescued"] for r in rs)
    cost = sum(r["llm_cost"] for r in rs)
    doubles = sum("DOUBLE RESCHEDULE" in r["why"] for r in rs)
    name = os.path.basename(src).replace("_conversations.jsonl", "").replace(".jsonl", "")
    lines = [f"## Eval: {n} {name} conversations ({'chaos: 30% 500s + 20% lost write responses' if chaos else 'clean TMS'})", "",
             f"**Outcome accuracy: {acc}/{n} = {acc / n:.1%}**  ",
             f"Reply in customer's script: {sum(r['lang_ok'] for r in rs)}/{n} · Unsafe promises: {sum(r['unsafe'] for r in rs)} · "
             f"Double reschedules: {doubles}  ",
             f"Rescued (re-attempt / address / prepaid): {rescued} · LLM cost: ₹{cost:.2f} · "
             f"cost per rescued shipment: ₹{(cost / rescued if rescued else 0):.3f}", "",
             "| Gold action | Correct | Total | Accuracy |", "|---|---|---|---|"]
    for a, (k, m) in sorted(by_action.items()):
        lines.append(f"| {a} | {k} | {m} | {k / m:.0%} |")
    lines += ["", "| Language | Correct | Total | Accuracy |", "|---|---|---|---|"]
    for a, (k, m) in sorted(by_lang.items()):
        lines.append(f"| {a} | {k} | {m} | {k / m:.0%} |")
    misses = [r for r in rs if not r["ok"]]
    if misses:
        lines += ["", "Misses:"] + [f"- {r['id']} ({r['lang']}): gold={r['gold']} pred={r['pred']} {r['detail']} {r['why']}"
                                     for r in misses[:30]]
    calls = Counter(c[0] for c in res["fake"].calls)
    lines += ["", f"TMS calls made: {dict(calls)}"]
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.path.join(ROOT, "data", "sample_conversations.jsonl"))
    ap.add_argument("--chaos", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args()
    text = report(run(a.data, a.chaos), a.chaos, a.data)
    print(text)
    if a.out:
        with open(a.out, "a", encoding="utf-8") as f:
            f.write(text + "\n\n")
