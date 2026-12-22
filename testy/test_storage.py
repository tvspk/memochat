# Notes must never be lost: two windows open at once, a failed read at start, an edit just before leaving the app.
# Run:  python3 testy/test_storage.py      (needs: playwright with Chromium)
import sys, threading, time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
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
    errs = []
    with sync_playwright() as p:
        b = p.chromium.launch()
        def context():
            c = b.new_context(service_workers='block', locale='en-GB', viewport={'width': 1200, 'height': 800})
            c.add_init_script('window.__MC_TEST__ = true;'); return c
        def ready(pg):
            for _ in range(100):
                if pg.evaluate('() => !!(window.__mc && __mc.Store.ready && document.querySelector("#cInput"))'): return
                time.sleep(0.05)
            raise SystemExit('the app did not start')
        def opened(c, script=None, wait=True):
            pg = c.new_page(); pg.on('pageerror', lambda e: errs.append(str(e)))
            if script: pg.add_init_script(script)
            pg.goto(url)
            if wait: ready(pg)
            return pg
        def add(pg, txt, wait=500): pg.fill('#cInput', txt); pg.click('#cSend'); pg.wait_for_timeout(wait)
        texts = lambda pg: sorted(pg.evaluate('() => __mc.S.notes.map(n => n.text)'))
        blocked = lambda pg: pg.locator('.blocked').count() == 1

        print('Two windows')
        c = context(); A = opened(c); add(A, 'one'); add(A, 'two', 0)          # "two" is not saved yet when B opens
        A.fill('#cInput', 'unsent draft')
        B = opened(c)
        check(texts(B) == ['one', 'two'], 'the new window has everything, also a note written a moment ago', texts(B))
        A.wait_for_timeout(300); check(blocked(A) and not blocked(B), 'the older window is covered, the new one works')
        add(B, 'three')
        A.evaluate("() => { __mc.S.notes.length = 0; return __mc.save(); }")
        A.evaluate("() => { Object.defineProperty(document, 'visibilityState', {value: 'hidden', configurable: true}); document.dispatchEvent(new Event('visibilitychange')); }")
        A.wait_for_timeout(300)
        A.click('.blocked button'); A.wait_for_timeout(300); ready(A)
        check(texts(A) == ['one', 'three', 'two'], '“Use here”: all notes are there', texts(A))
        check(A.input_value('#cInput') == 'unsent draft', 'the unsent text came along')
        B.wait_for_timeout(300); check(blocked(B), 'now the other window is covered')

        print('A window that slept through the takeover')
        A.evaluate("() => __mc.Store.kvPut('owner', 'somebody-else')")
        A.evaluate("() => { __mc.S.notes.length = 0; return __mc.save(); }"); A.wait_for_timeout(200)
        check(blocked(A), 'it finds out when saving')
        D = opened(c); check(texts(D) == ['one', 'three', 'two'], 'and overwrites nothing', texts(D))
        t0 = time.time(); D.reload(); ready(D); check(time.time() - t0 < 1.3, 'a reload does not wait for itself', round(time.time() - t0, 2))
        c.close()

        print('Failed read at start')
        c = context(); A = opened(c); add(A, 'important'); A.close()
        BAD = """const g = IDBObjectStore.prototype.get; let n = %d;
          IDBObjectStore.prototype.get = function (k) { if (k === 'state' && n-- > 0) throw new DOMException('simulated', 'UnknownError'); return g.call(this, k); };"""
        X = opened(c, BAD % 1); check(texts(X) == ['important'], 'one failure: the second attempt succeeds', texts(X)); X.close()
        X = opened(c, BAD % 99, wait=False); X.wait_for_timeout(2000)
        check(blocked(X) and X.locator('.blocked button').inner_text() == 'Try again', 'permanent failure: a message, no empty app')
        X.close()
        X = opened(c, "IDBFactory.prototype.open = () => { throw new DOMException('simulated', 'UnknownError'); };", wait=False); X.wait_for_timeout(600)
        check(blocked(X), 'the database does not open: a message, no empty app'); X.close()
        X = opened(c); check(texts(X) == ['important'], 'the notes are still there', texts(X)); X.close(); c.close()

        print('Edit just before leaving')
        c = context(); A = opened(c); add(A, 'before')
        n = A.evaluate('() => { const n = __mc.S.notes[0]; return {id: n.id, at: n.updatedAt}; }')
        A.dblclick(f'.note[data-nid="{n["id"]}"] .txt'); A.fill('#cInput', 'after')
        A.evaluate("""async () => { document.querySelector('#cSend').click(); await new Promise(r => setTimeout(r, 20)); Object.defineProperty(document, 'visibilityState', {value: 'hidden', configurable: true});
          document.dispatchEvent(new Event('visibilitychange')); }""")
        A.close(); X = opened(c)
        m = X.evaluate('() => ({text: __mc.S.notes[0].text, at: __mc.S.notes[0].updatedAt})')
        check(m['text'] == 'after' and m['at'] > n['at'], 'saved, with the time of the change', [n, m])
        for e in errs: check(False, 'no script errors', e)
        b.close()
    srv.shutdown()
    print('\n' + ('ALL STORAGE TESTS PASSED' if not fails else f'{len(fails)} FAILED: ' + '; '.join(fails)))
    sys.exit(1 if fails else 0)

if __name__ == '__main__':
    main()
