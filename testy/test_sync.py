# Sync between devices through a fake GitHub (never the real one). Each device = its own browser context.
# Checks: setup (bad token, public repo, empty repo, new code), joining (wrong code, first 4 letters), notes arrive on the
# other device, only encrypted data on GitHub, nothing uploaded without a change, both devices edit the same note (newer
# wins, the other text goes to the history), Trash and deleted forever, attachments in pieces, a damaged state of another
# device, an expired token, a third device joining with its own notes, and the merge rules directly (tie, restore everywhere).
# Run:  python3 testy/test_sync.py      (needs: playwright with Chromium, cryptography)
import base64, gzip, hashlib, json, re, sys, threading, time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import hashes
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
TOKEN = 'github_pat_' + 'TESTTOKEN0123456789abcdef'   # split, so the token check of the workflow does not take it as real
TOKEN_C = 'github_pat_' + 'TESTTOKENCCCC456789abcdef'
REPO = 'jana/memochat-sync'
PART = 100000                                           # small attachment pieces, so splitting is tested


class FakeGitHub:
    def __init__(self):
        self.objects = {}      # sha → ('blob', bytes) | ('tree', list) | ('commit', dict)
        self.refs = {}         # branch → commit sha
        self.contents = {}     # path → bytes
        self.tokens = {TOKEN, TOKEN_C}
        self.private = True
        self.empty = False
        self.log = []
        self.lock = threading.RLock()

    def sha(self, kind, data):
        return hashlib.sha1(kind.encode() + b'\0' + data).hexdigest()

    def handle(self, route):
        req = route.request
        cors = {'access-control-allow-origin': '*', 'access-control-allow-headers': 'authorization, content-type, accept',
                'access-control-allow-methods': 'GET, POST, PUT, PATCH, OPTIONS'}
        if req.method == 'OPTIONS':
            return route.fulfill(status=204, headers=cors)
        path = re.sub(r'^https://api\.github\.com', '', req.url)
        with self.lock:
            self.log.append((req.method, path))
        j = lambda obj, status=200: route.fulfill(status=status, body=json.dumps(obj), headers={**cors, 'content-type': 'application/json'})
        if req.headers.get('authorization', '').replace('Bearer ', '') not in self.tokens:
            return j({'message': 'Bad credentials'}, 401)
        body = json.loads(req.post_data) if req.post_data else None
        with self.lock:
            if path == '/user':
                return j({'login': 'jana'})
            if path == f'/repos/{REPO}':
                return j({'full_name': REPO, 'private': self.private})
            P = f'/repos/{REPO}'
            if not path.startswith(P):
                return j({'message': 'Not Found'}, 404)
            if self.empty:
                return j({'message': 'Git Repository is empty.'}, 409)
            p = path[len(P):]
            if p.startswith('/contents/'):
                name = p[len('/contents/'):]
                if req.method == 'GET':
                    if name not in self.contents: return j({'message': 'Not Found'}, 404)
                    return j({'content': base64.b64encode(self.contents[name]).decode()})
                if req.method == 'PUT':
                    if name in self.contents: return j({'message': 'sha required'}, 422)
                    self.contents[name] = base64.b64decode(body['content'])
                    return j({'content': {'path': name}}, 201)
            if p.startswith('/git/matching-refs/heads/'):
                pre = p.split('/heads/')[1]
                return j([{'ref': f'refs/heads/{b}', 'object': {'sha': s}} for b, s in self.refs.items() if b.startswith(pre)])
            m = re.match(r'^/git/(blobs|trees|commits)/([a-f0-9]{40})$', p)
            if m and req.method == 'GET':
                kind, sha = m.groups()
                o = self.objects.get(sha)
                if not o: return j({'message': 'Not Found'}, 404)
                if kind == 'blobs':
                    return route.fulfill(status=200, body=o[1], headers={**cors, 'content-type': 'application/octet-stream'})
                if kind == 'trees':
                    return j({'sha': sha, 'tree': o[1]})
                return j({'sha': sha, 'tree': {'sha': o[1]['tree']}, 'committer': {'date': o[1]['date']}})
            if p == '/git/blobs' and req.method == 'POST':
                data = base64.b64decode(body['content'])
                sha = self.sha('blob', data); self.objects[sha] = ('blob', data)
                return j({'sha': sha}, 201)
            if p == '/git/trees' and req.method == 'POST':
                if any(e['sha'] not in self.objects for e in body['tree']):
                    return j({'message': 'tree.sha not found'}, 422)
                data = json.dumps(body['tree'], sort_keys=True).encode()
                sha = self.sha('tree', data); self.objects[sha] = ('tree', body['tree'])
                return j({'sha': sha}, 201)
            if p == '/git/commits' and req.method == 'POST':
                if body['parents'] != []: return j({'message': 'parents expected empty'}, 422)
                date = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
                data = json.dumps(body, sort_keys=True).encode() + str(time.time()).encode()
                sha = self.sha('commit', data); self.objects[sha] = ('commit', {**body, 'date': date})
                return j({'sha': sha, 'committer': {'date': date}}, 201)
            if p == '/git/refs' and req.method == 'POST':
                br = body['ref'].replace('refs/heads/', '')
                if br in self.refs: return j({'message': 'Reference already exists'}, 422)
                self.refs[br] = body['sha']
                return j({'ref': body['ref']}, 201)
            m = re.match(r'^/git/refs/heads/(.+)$', p)
            if m and req.method == 'PATCH':
                if m.group(1) not in self.refs: return j({'message': 'Not Found'}, 422)
                self.refs[m.group(1)] = body['sha']
                return j({'ref': m.group(1)})
        return j({'message': f'unsupported {req.method} {p}'}, 500)

    def tree(self, branch):
        return self.objects[self.objects[self.refs[branch]][1]['tree']][1]

    def state(self, branch, code):
        """Decrypts a device's state like another device would (checks the format and the encryption)."""
        e = next(x for x in self.tree(branch) if x['path'] == 'state')
        raw = self.objects[e['sha']][1]
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=b'MemoChat sync v1', info=b'data').derive(code.encode())
        n = int.from_bytes(raw[12:16], 'big'); assert 16 + n == len(raw), 'record length'
        plain = AESGCM(key).decrypt(raw[:12], raw[16:], b'state|0|1')
        return json.loads(gzip.decompress(plain[1:]) if plain[0] == 1 else plain[1:])

    def uploads(self):
        return sum(1 for m, u in self.log if m == 'POST' and u.endswith('/git/blobs'))


fails = []
def check(cond, msg, extra=''):
    print(('  ✓ ' if cond else '  ✗ ') + msg + (f'  | {extra}' if extra != '' and not cond else ''), flush=True)
    if not cond: fails.append(msg)

def wait(page, js, timeout=15000):
    # polls with evaluate: wait_for_function evaluates a string, which the page's CSP forbids (no 'unsafe-eval')
    end = time.time() + timeout / 1000
    while time.time() < end:
        if page.evaluate(f'() => !!({js})'): return True
        page.wait_for_timeout(100)
    raise AssertionError(f'timed out: {js}')

errors = []
def device(browser, url, gh, label):
    ctx = browser.new_context(viewport={'width': 412, 'height': 860}, locale='en-GB')
    page = ctx.new_page()
    page.on('pageerror', lambda e: errors.append(f'{label}: {e}'))
    page.route('https://api.github.com/**', gh.handle)
    page.add_init_script(f'window.__MC_TEST__ = true; window.__mcSyncPart = {PART};')
    page.goto(url + 'index.html')
    wait(page, 'window.__mc && window.__mc.S && window.__mc.S.threads.length')
    page.wait_for_timeout(500)
    return page

def open_setup(page, token, repo='memochat-sync'):
    if not page.locator('[data-act=sync-setup]').count():
        page.click('[data-act=main-menu]'); page.click('text=Backup & settings')
    wait(page, "!document.querySelector('.dlg')")          # an earlier dialog has gone (it fades out)
    page.click('[data-act=sync-setup]')
    wait(page, "document.querySelectorAll('#syTok').length === 1")
    wait(page, "document.activeElement && document.activeElement.id === 'syTok'")   # the dialog focuses the field after 30 ms; filling earlier mixes the two fields
    page.locator('#syTok').last.fill(token); page.locator('#syRepo').last.fill(repo); page.locator('.dlg [data-x=ok]').last.click()

def setup_err(page):
    # the dialog of an earlier attempt may still be fading out: look at the newest one
    last = "[...document.querySelectorAll('#syErr')].pop()"
    try: wait(page, f"{last} && {last}.textContent.trim()", 30000)
    except AssertionError: pass
    t = page.evaluate(f"() => {last}.textContent")
    page.locator('.dlg [data-x=no]').last.click()
    return t

NOTE = """async ([text, title]) => { const S = __mc.S, th = S.threads.find(x => x.system === 'inbox' && !x.deletedAt);
  const raw = {id: __mc.uid(), threadId: th.id, type: 'text', text, title: title || '', createdAt: Date.now(), attachments: []};
  const n = __mc.sanitizeData({threads: [th], notes: [raw]}).notes[0]; S.notes.push(n); await __mc.save(); return n.id; }"""
GET = "id => { const n = __mc.S.notes.find(x => x.id === id); return n ? {text: n.text, deletedAt: n.deletedAt || null, history: (n.history || []).map(v => v.text), att: (n.attachments || []).map(a => a.id)} : null; }"
EDIT = "async ([id, text]) => { const n = __mc.S.notes.find(x => x.id === id); n.text = text; n.editedAt = Date.now(); await __mc.save(); }"
SYNC = "() => __mc.syncNow(false)"


def main():
    class Q(SimpleHTTPRequestHandler):
        def log_message(self, *a): pass
    srv = ThreadingHTTPServer(('127.0.0.1', 0), partial(Q, directory=str(ROOT)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f'http://127.0.0.1:{srv.server_address[1]}/'
    gh = FakeGitHub()
    with sync_playwright() as p:
        b = p.chromium.launch()
        A = device(b, url, gh, 'A')

        print('Setup on A')
        open_setup(A, 'github_pat_' + 'x' * 30)
        t = setup_err(A); check('token is invalid' in t, 'invalid token refused', t)
        gh.private = False; open_setup(A, TOKEN)
        t = setup_err(A); check('must be private' in t, 'public repository refused', t)
        gh.private = True; gh.empty = True; open_setup(A, TOKEN)
        t = setup_err(A); check('repository is empty' in t.lower(), 'empty repository: README hint', t + ' | dialogs: ' + str(A.locator('.dlg').count()))
        gh.empty = False
        nA = A.evaluate(NOTE, ['Note from A', ''])
        open_setup(A, TOKEN)
        A.wait_for_selector('.codewords li')
        code = ' '.join(A.locator('.codewords li').all_inner_texts())
        check(len(code.split()) == 8, 'new pairing code: 8 words')
        A.click('.dlg [data-x=ok]')
        wait(A, '__mc.cfg() && __mc.cfg().lastSync > 0 && !__mc.busy()')
        brA = next(iter(gh.refs))
        check('memochat-sync.json' in gh.contents and re.match(r'^mc-[a-f0-9]{12}$', brA), f'mailbox created, own branch {brA}')
        st = gh.state(brA, code)
        check(st['app'] == 'MemoChat' and any(n['text'] == 'Note from A' for n in st['notes']), 'state decrypts with the code and holds the note')
        allbytes = b''.join(o[1] if o[0] == 'blob' else json.dumps(o[1]).encode() for o in gh.objects.values()) + b''.join(gh.contents.values())
        check(b'Note from A' not in allbytes and TOKEN.encode() not in allbytes and ' '.join(code.split()[:3]).encode() not in allbytes,
              'GitHub sees no text, token or code in plain form')

        print('B joins')
        B = device(b, url, gh, 'B')
        open_setup(B, TOKEN)
        B.wait_for_selector('#syCode')
        B.fill('#syCode', 'abandon ability able about above absent absorb abstract'); B.click('.dlg [data-x=ok]')
        try: wait(B, "document.querySelector('#syCErr') && document.querySelector('#syCErr').style.display === 'block'", 8000)
        except AssertionError: pass
        check(B.is_visible('#syCErr'), 'wrong code refused')
        B.fill('#syCode', ' '.join(w[:4].upper() for w in code.split())); B.click('.dlg [data-x=ok]')
        wait(B, '__mc.cfg() && __mc.cfg().joined && __mc.cfg().lastSync > 0 && !__mc.busy()')
        check(B.evaluate(GET, nA) is not None and B.evaluate(GET, nA)['text'] == 'Note from A', 'code by its first 4 letters works; A’s note is on B')
        check(len(gh.refs) == 2, 'two branches')
        inbox = "() => __mc.S.threads.filter(x => x.system === 'inbox' && !x.deletedAt).length"
        check(B.evaluate(inbox) == 1, 'one Inbox on B')

        print('Notes both ways, no upload without a change')
        nB = B.evaluate(NOTE, ['Note from B', 'Title B']); B.evaluate(SYNC); A.evaluate(SYNC)
        check(A.evaluate(GET, nB) and A.evaluate(GET, nB)['text'] == 'Note from B', 'B’s note is on A')
        A.evaluate(SYNC); u0 = gh.uploads(); A.evaluate(SYNC); B.evaluate(SYNC)
        check(gh.uploads() == u0, 'sync again: nothing uploaded', gh.uploads() - u0)

        print('Both devices edit the same note: the later edit wins, the other text goes to the history')
        A.evaluate(EDIT, [nA, 'Edited on A'])
        A.wait_for_timeout(2500)           # GitHub's clock is known to about a second: edits closer than that may go either way
        B.evaluate(EDIT, [nA, 'Edited on B'])
        for d in (A, B, A): d.evaluate(SYNC)
        ga, gb = A.evaluate(GET, nA), B.evaluate(GET, nA)
        check(ga['text'] == gb['text'] == 'Edited on B', 'later edit (B) on both', (ga, gb))
        check('Edited on A' in ga['history'] and 'Edited on A' in gb['history'], 'A’s text kept in the history on both', (ga, gb))

        print('Trash and deleted forever')
        A.evaluate("async id => { const n = __mc.S.notes.find(x => x.id === id); n.deletedAt = Date.now(); await __mc.save(); }", nB)
        A.evaluate(SYNC); B.evaluate(SYNC)
        check((B.evaluate(GET, nB) or {}).get('deletedAt'), 'note put in the Trash on A is in the Trash on B')
        A.evaluate("async id => { __mc.S.notes.splice(__mc.S.notes.findIndex(x => x.id === id), 1); await __mc.save(); }", nB)
        A.evaluate(SYNC); B.evaluate(SYNC)
        check(B.evaluate(GET, nB) is None and B.evaluate(f"() => !!__mc.S.tombs['{nB}']"), 'deleted forever on A: gone on B (tombstone)')
        B.evaluate(SYNC); A.evaluate(SYNC)
        check(A.evaluate(GET, nB) is None, 'and it does not come back to A')

        print('Attachment in pieces')
        nF = A.evaluate("""async part => { const S = __mc.S, th = S.threads.find(x => x.system === 'inbox' && !x.deletedAt);
          const u8 = new Uint8Array(part * 2 + 12345); for (let i = 0; i < u8.length; i++) u8[i] = (i * 7919) % 251;
          const id = __mc.uid(); await __mc.Store.putFile(id, new Blob([u8], {type: 'application/octet-stream'}));
          const raw = {id: __mc.uid(), threadId: th.id, type: 'text', text: 'With a file', createdAt: Date.now(),
            attachments: [{id, name: 'data.bin', type: 'application/octet-stream', size: u8.length}]};
          const n = __mc.sanitizeData({threads: [th], notes: [raw]}).notes[0]; S.notes.push(n); await __mc.save(); return [n.id, id]; }""", PART)
        A.evaluate(SYNC)
        parts = sorted(e['path'] for e in gh.tree(brA) if e['path'].startswith('a-'))
        check(len(parts) == 3 and all(x.startswith('a-' + nF[1]) for x in parts), f'file uploaded as 3 pieces: {parts}')
        B.evaluate(SYNC)
        DIGEST = """async id => { const b = await __mc.Store.getFile(id); if (!b) return null;
          return [...new Uint8Array(await crypto.subtle.digest('SHA-256', await b.arrayBuffer()))].map(x => x.toString(16).padStart(2, '0')).join(''); }"""
        da, db = A.evaluate(DIGEST, nF[1]), B.evaluate(DIGEST, nF[1])
        check(da and da == db, 'B has the same file')
        brB = next(x for x in gh.refs if x != brA)
        check(sorted(e['path'] for e in gh.tree(brB) if e['path'].startswith('a-')) == parts, 'B lists the pieces too (uploaded once)')

        print('Damaged data of another device, expired token')
        bad = gh.sha('blob', b'\x00' * 60); gh.objects[bad] = ('blob', b'\x00' * 60)
        t = gh.sha('tree', bad.encode()); gh.objects[t] = ('tree', [{'path': 'state', 'type': 'blob', 'sha': bad, 'mode': '100644'}])
        cm = gh.sha('commit', t.encode()); gh.objects[cm] = ('commit', {'tree': t, 'date': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())})
        gh.refs['mc-0000000000bb'] = cm
        nA2 = A.evaluate(NOTE, ['After damage', '']); A.evaluate(SYNC); B.evaluate(SYNC)
        check(B.evaluate("() => __mc.cfg().lastError") == 'damaged' and B.evaluate(GET, nA2), 'damaged state: message, the rest synced')
        del gh.refs['mc-0000000000bb']; B.evaluate("() => __mc.syncNow(true)")
        gh.tokens.discard(TOKEN)
        check(A.evaluate(SYNC) is False and A.evaluate("() => __mc.cfg().lastError") == 'token', 'expired token: error “token”')
        gh.tokens.add(TOKEN); A.evaluate(SYNC)

        print('A third device with its own notes joins')
        C = device(b, url, gh, 'C')
        nC = C.evaluate(NOTE, ['Note from C', ''])
        open_setup(C, TOKEN_C); C.wait_for_selector('#syCode'); C.fill('#syCode', code); C.click('.dlg [data-x=ok]')
        wait(C, '__mc.cfg() && __mc.cfg().joined && __mc.cfg().lastSync > 0 && !__mc.busy()')
        A.evaluate(SYNC); B.evaluate(SYNC)
        check(all(d.evaluate(GET, nC) for d in (A, B)) and C.evaluate(GET, nA), 'C’s own note reaches A and B, C gets theirs')
        check(all(d.evaluate(inbox) == 1 for d in (A, B, C)), 'still one Inbox on every device')

        print('Merge rules (syncMerge directly)')
        r = A.evaluate("""() => {
          const th = {id: 'inbox1', name: 'Inbox', system: 'inbox', createdAt: 1, lastActivity: 1};
          const n = (id, text, up) => ({id, threadId: 'inbox1', type: 'text', text, title: '', items: [], createdAt: 1, updatedAt: up, history: [], attachments: []});
          const L = {threads: [th], notes: [n('x', 'left', 500)], tombs: {}}, R = {threads: [th], notes: [n('x', 'right', 500)], tombs: {}};
          const a = __mc.syncMerge(L, R, {since: 0, now: 1000}).notes[0].text, b = __mc.syncMerge(R, L, {since: 0, now: 1000}).notes[0].text;
          const ep = {id: 'restore1', at: 900};
          const R2 = {threads: [th], notes: [n('y', 'from backup', 900)], tombs: {}, epoch: ep};
          const L2 = {threads: [th], notes: [n('z', 'only here', 800)], tombs: {}, epoch: null};
          const m = __mc.syncMerge(L2, R2, {since: 100, now: 1000});
          const back = __mc.syncMerge({...m}, {threads: [th], notes: [n('z', 'old copy', 700)], tombs: {}, epoch: null}, {since: 100, now: 1100});
          return {a, b, adopt: m.notes.map(x => [x.id, !!x.deletedAt]).sort(), epoch: m.epoch && m.epoch.id, back: back.notes.map(x => [x.id, x.text, !!x.deletedAt]).sort()};
        }""")
        check(r['a'] == r['b'], 'same time: every device picks the same version', r)
        check(r['adopt'] == [['y', False], ['z', True]] and r['epoch'] == 'restore1', '“restore everywhere” from another device: its data, the rest to the Trash', r)
        check(r['back'] == [['y', 'from backup', False], ['z', 'only here', True]], 'an older device cannot undo the restore', r)

        for msg in errors: check(False, 'no script errors', msg)
        b.close()
    srv.shutdown()
    print('\n' + ('ALL SYNC TESTS PASSED' if not fails else f'{len(fails)} FAILED: ' + '; '.join(fails)))
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
