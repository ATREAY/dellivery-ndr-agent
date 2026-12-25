"""Real-browser click-through of the console and customer chat (headless Chrome).
pip install playwright && python scripts/browser_check.py [APP_URL]   (uses the installed Chrome; screenshots go to ./shots)"""
import os
import re
import sys
import time
from playwright.sync_api import sync_playwright

U = sys.argv[1] if len(sys.argv) > 1 else "https://dellivery-ndr-agent.onrender.com"
SHOT = os.environ.get("SHOT_DIR", "shots")
os.makedirs(SHOT, exist_ok=True)
results, errors = [], []

def check(name, cond, detail=""):
    cond = bool(cond); results.append(cond); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  ({detail})"))

with sync_playwright() as p:
    # CHROME_PATH: use a specific Chrome/Chromium binary instead of the installed Google Chrome
    b = (p.chromium.launch(executable_path=os.environ["CHROME_PATH"]) if os.getenv("CHROME_PATH")
         else p.chromium.launch(channel="chrome", headless=True))
    ctx = b.new_context(viewport={"width": 1366, "height": 860})
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("dialog", lambda d: d.accept())
    page.goto(U + "/console", timeout=90000)
    check("console redirects to login when signed out", "/login" in page.url, page.url)
    page.fill("#u", "ops"); page.fill("#p", "dellivery-demo"); page.press("#p", "Enter")
    page.wait_for_url(re.compile(r"/console"), timeout=30000)
    page.wait_for_function("/\\d/.test(document.querySelector('#metrics').innerText)", timeout=60000)
    check("signed in; metrics panel shows numbers", bool(re.search(r"\d", page.inner_text("#metrics"))))
    page.screenshot(path=f"{SHOT}/1_console.png")

    # + Test NDR -> chat opens in a new tab
    page.click("#newNdr")
    page.select_option("#dReason", "ADDRESS_ISSUE"); page.select_option("#dLang", "ta"); page.fill("#dName", "Browser Test")
    with ctx.expect_page(timeout=60000) as newp:
        page.click("#dGo")
    chat = newp.value
    chat.on("pageerror", lambda e: errors.append("chat: " + str(e)))
    chat.set_viewport_size({"width": 390, "height": 844})
    chat.wait_for_selector("#log", timeout=60000)
    chat.wait_for_selector("#log .b", timeout=60000); time.sleep(1)
    check("chat opener is in Tamil script", bool(re.search(r"[\u0B80-\u0BFF]", chat.inner_text("#log"))), chat.inner_text("#log")[:200])

    def bubbles():
        return chat.eval_on_selector_all("#log .b", "els => els.map(e => [e.className, e.firstChild ? e.firstChild.textContent : e.innerText])")

    def chat_say(text, expect_reply=True):
        n = len([b for b in bubbles() if "customer" not in b[0]])
        chat.fill("#m", text); chat.click("#send")
        if expect_reply:
            chat.wait_for_function(f"[...document.querySelectorAll('#log .b')].filter(e => !e.className.includes('customer')).length > {n}", timeout=90000)
        time.sleep(1.5)
        return chat.inner_text("#log")

    log = chat_say("27, Gandhi Road, T Nagar, Chennai 600017, Pondy Bazaar அருகில்")
    check("Tamil address read back for confirmation", "600017" in log and "Gandhi Road" in log, log[-300:])
    log = chat_say("ஆமா")
    check("address confirmed (reply in Tamil)", bool(re.search(r"முகவரி புதுப்பிக்கப்பட்டது", log)), log[-200:])
    time.sleep(6); chat.screenshot(path=f"{SHOT}/2_chat_phone.png", full_page=True)
    texts = [b[1] for b in bubbles()]
    check("no duplicated messages in the customer chat", len(texts) == len(set(texts)) and texts.count("ஆமா") == 1, texts)
    chat_say("<img src=x onerror=\"window.__xss=1\"> hello", expect_reply=False)
    check("XSS payload did not run in the chat", chat.evaluate("window.__xss") is None)

    # console: filter Tamil, open our conversation
    page.bring_to_front()
    page.select_option("#flang", "ta"); time.sleep(6)
    rows = page.query_selector_all("tr.row")
    check("language filter shows Tamil rows only", rows and all(r.query_selector_all("td")[4].inner_text().strip() == "ta" for r in rows),
          [r.inner_text()[:60] for r in rows[:3]])
    # newest first: the conversation we just made
    rows[0].click(); time.sleep(3)
    det = page.inner_text("#detail")
    check("detail shows transcript and timeline", "600017" in det and re.search(r"confirmed|address", det, re.I), det[:300])
    check("XSS payload shown as text in the console, not executed",
          page.evaluate("window.__xss") is None and "<img" in det, det[:200])
    page.screenshot(path=f"{SHOT}/3_detail.png")
    page.wait_for_load_state("networkidle"); time.sleep(5)  # let the click's own load finish (it scrolls to the newest message)
    page.evaluate("document.querySelector('#chatbox').scrollTop = 0; document.querySelector('#detail .tl').scrollTop = 40")
    pos = page.evaluate("[document.querySelector('#chatbox').scrollTop, document.querySelector('#detail .tl').scrollTop]")
    time.sleep(9)  # two auto-refresh cycles
    pos2 = page.evaluate("[document.querySelector('#chatbox').scrollTop, document.querySelector('#detail .tl').scrollTop]")
    check("auto-refresh keeps ops' scroll position in chat and timeline", pos == pos2, (pos, pos2))

    # takeover -> ops message reaches the customer -> bot silent -> release
    page.click("#tko"); time.sleep(3)
    page.fill("#opsText", "Hi, this is Priya from the delivery desk."); page.click("#opsSend"); time.sleep(4)
    chat.bring_to_front(); chat.reload(); time.sleep(3)
    check("ops message appears in the customer's chat", "Priya from the delivery desk" in chat.inner_text("#log"))
    n_before = chat.inner_text("#log").count("\n")
    chat_say("thanks priya", expect_reply=False); time.sleep(6); chat.reload(); time.sleep(3)
    last = bubbles()[-1]
    check("bot stays silent during takeover", "thanks priya" in last[1], bubbles()[-2:])
    page.bring_to_front(); page.click("#rel")
    try:
        page.wait_for_selector("#tko", timeout=20000); ok = True
    except Exception:
        ok = False
    check("released back to bot", ok, page.inner_text("#detail")[:200])
    check("Close is disabled on a conversation that already finished", page.is_disabled("#cls"))
    page.select_option("#flang", ""); page.select_option("#fstatus", "active"); time.sleep(6)
    # only ever close one of our own test conversations, never a real or demo one
    for row in page.query_selector_all("tr.row"):
        row.click(); time.sleep(3)
        if not re.search(r"Browser Test|Smoke Test", page.inner_text("#detail")):
            continue
        page.wait_for_selector("#cls:not([disabled])", timeout=30000)
        page.click("#cls")
        try:  # the live site can take a few seconds to refresh the panel
            page.wait_for_function("document.querySelector('#detail').innerText.toLowerCase().includes('closed')", timeout=20000)
            ok = True
        except Exception:
            ok = False
        check("Close closes an active conversation", ok, page.inner_text("#detail")[:200])
        break

    # status filter + phone-size console
    page.select_option("#flang", ""); page.select_option("#fstatus", "closed"); time.sleep(3)
    sts = [r.query_selector_all("td")[5].inner_text().strip() for r in page.query_selector_all("tr.row")]
    check("status filter works", sts and set(sts) == {"closed"}, sts[:5])
    page.set_viewport_size({"width": 390, "height": 844}); time.sleep(1)
    page.screenshot(path=f"{SHOT}/4_console_phone.png", full_page=True)
    check("no JavaScript errors on any page", not errors, errors[:3])
    b.close()
print(f"{sum(results)}/{len(results)} browser checks passed")
