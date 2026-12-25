"""Voice-call check with a scripted microphone: the bot hearing its own prompt (echo) must be dropped,
and a sentence arriving in partial pieces must be sent once, after the pause.
python scripts/voice_check.py http://127.0.0.1:8000 <chat_token>   (needs: pip install playwright)"""
import os, sys, time
from playwright.sync_api import sync_playwright
url, token = sys.argv[1], sys.argv[2]
STUB = r"""
window.__heard = [];          // scripted utterances; each is a list of growing partial transcripts
window.__starts = 0;
class FakeSR {
  start(){ window.__starts++; const me = this; window.__active = me;
    setTimeout(() => { me.onstart && me.onstart();
      const parts = window.__heard.shift(); if (!parts) return;
      parts.forEach((p, i) => setTimeout(() => {
        if (window.__active !== me) return;
        const res = [[{transcript: p}]]; res[0].isFinal = i === parts.length - 1;
        me.onresult && me.onresult({results: res});
      }, 150 * (i + 1)));
    }, 50); }
  stop(){ const me = this; setTimeout(() => me.onend && me.onend(), 30); }
  abort(){ const me = this; if (window.__active === me) window.__active = null; setTimeout(() => me.onend && me.onend(), 30); }
}
window.SpeechRecognition = FakeSR; window.webkitSpeechRecognition = FakeSR;
// a fake voice so speak() really waits like a speaking browser
Object.defineProperty(SpeechSynthesisUtterance.prototype, 'voice', {set(v){}, get(){ return null; }, configurable: true});
const fakeVoice = {lang: 'en-IN', name: 'fake'};
speechSynthesis.getVoices = () => [fakeVoice, {lang:'hi-IN',name:'h'}, {lang:'ta-IN',name:'t'}];
let speakingUntil = 0;
Object.defineProperty(speechSynthesis, 'speaking', {get: () => Date.now() < speakingUntil});
speechSynthesis.speak = u => { speakingUntil = Date.now() + 300; setTimeout(() => u.onend && u.onend(), 300); };
"""
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.getenv("CHROME_PATH") or None); pg = b.new_page(); errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.add_init_script(STUB)
    pg.goto(f"{url}/call/{token}")
    # 1) echo of the bot's own prompt, 2) a sentence arriving in partial pieces, 3) "yes"
    pg.evaluate("""() => { window.__heard = [
      null,
      ['tomorrow', 'tomorrow evening', 'tomorrow evening after', 'tomorrow evening after six please'],
      ['yes'] ]; }""")
    pg.click("#answer"); time.sleep(1.5)
    # inject the echo as the first heard utterance now that we know the bot's prompt
    last = pg.evaluate("lastSpoken")
    pg.evaluate("t => { window.__heard.unshift([t.split(' ').slice(0,4).join(' '), t]); }", last)
    if pg.evaluate("listening"): pg.evaluate("() => { finishing = false; stopListening(true); listen(); }")
    time.sleep(14)
    turns = pg.eval_on_selector_all("#log .t", "els => els.map(e => e.className.split(' ')[1] + ': ' + e.textContent.slice(0, 110))")
    for t in turns: print(t)
    print("note:", pg.text_content("#note")[:90])
    print("state:", pg.text_content("#state"))
    print("customer turns:", sum(t.startswith('customer') for t in turns), "| JS errors:", errs)
    b.close()
