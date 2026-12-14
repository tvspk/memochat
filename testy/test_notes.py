# Long notes fold to 10 lines with "Show more" / "Show less" (like other chat apps); short notes stay whole.
# Run:  python3 testy/test_notes.py      (needs: playwright with Chromium)
import sys, threading, time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
LONG = '\n'.join(f'Line {i}: a fairly long sentence about shopping, plans and other things to remember later.' for i in range(1, 19))
fails = []
def check(cond, msg, extra=''):
    print(('  ✓ ' if cond else '  ✗ ') + msg + (f'  | {extra}' if extra != '' and not cond else ''), flush=True)
    if not cond: fails.append(msg)

def main():
    class Q(SimpleHTTPRequestHandler):
        def log_message(self, *a): pass
    srv = ThreadingHTTPServer(('127.0.0.1', 0), partial(Q, directory=str(ROOT)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f'http://127.0.0.1:{srv.server_address[1]}/index.html'
    with sync_playwright() as p:
        b = p.chromium.launch(); ctx = b.new_context(viewport={'width': 412, 'height': 860}, has_touch=True, is_mobile=True)
        pg = ctx.new_page(); errs = []; pg.on('pageerror', lambda e: errs.append(str(e)))
        pg.add_init_script('window.__MC_TEST__ = true;')
        pg.goto(url)
        for _ in range(100):                      # wait_for_function evaluates a string, which the CSP forbids
            if pg.evaluate('() => !!(window.__mc && __mc.S && __mc.S.threads.length)'): break
            time.sleep(0.1)
        pg.evaluate("""async (txt) => { const S = __mc.S, th = S.threads.find(x => x.system === 'inbox');
          for (const [t, id] of [[txt, 'longnote'], ['Short note.', 'shortnote'], ['x'.repeat(300), 'onelong']]) {
            S.notes.push(__mc.sanitizeData({threads: [th], notes: [{id, threadId: th.id, type: 'text', text: t, createdAt: Date.now(), attachments: []}]}).notes[0]); }
          await __mc.save(); }""", LONG)
        pg.click('.trow >> nth=0'); pg.wait_for_selector('.note[data-nid="longnote"]')
        Q_ = """id => { const n = document.querySelector(`.note[data-nid="${id}"]`), p = n.querySelector('.txt');
          return {fold: p.classList.contains('fold'), h: p.clientHeight, full: p.scrollHeight, btn: (n.querySelector('.more') || {}).textContent || null}; }"""
        s = pg.evaluate(Q_, 'longnote')
        check(s['fold'] and s['h'] < s['full'] / 2 and s['btn'] == 'Show more', 'long note folded with “Show more”', s)
        check(pg.evaluate(Q_, 'shortnote')['btn'] is None, 'short note: whole, no button')
        o = pg.evaluate(Q_, 'onelong')
        check(o['btn'] is None and not o['fold'], 'long but fits in 10 lines: whole, no button', o)
        pg.tap('.note[data-nid="longnote"] .more'); pg.wait_for_timeout(200)
        s = pg.evaluate(Q_, 'longnote')
        check(not s['fold'] and s['h'] == s['full'] and s['btn'] == 'Show less', 'tap: unfolded, “Show less”', s)
        check(pg.locator('.ov').count() == 0, 'the tap on the button does not open the note menu')
        pg.evaluate('() => __mc.render()'); pg.wait_for_timeout(200)
        check(not pg.evaluate(Q_, 'longnote')['fold'], 'stays unfolded after the screen is redrawn')
        pg.tap('.note[data-nid="longnote"] .more'); pg.wait_for_timeout(200)
        check(pg.evaluate(Q_, 'longnote')['fold'], '“Show less”: folded again')
        pg.tap('.note[data-nid="shortnote"]'); pg.wait_for_timeout(300)
        check(pg.locator('.ov').count() >= 1, 'a tap on a note still opens its menu')
        for e in errs: check(False, 'no script errors', e)
        b.close()
    srv.shutdown()
    print('\n' + ('ALL NOTE TESTS PASSED' if not fails else f'{len(fails)} FAILED: ' + '; '.join(fails)))
    sys.exit(1 if fails else 0)

if __name__ == '__main__':
    main()
