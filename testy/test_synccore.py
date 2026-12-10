# Android background sync (android/.../SyncCore.java) on a computer, against a fake GitHub (never the real one).
# SyncCore is plain Java (no Android API); org.json comes from testy/java/org/json (a small stand-in, test only).
# Checks: first upload (state + attachment pieces), nothing uploaded twice, no upload when the app already uploaded,
# another device's state (encrypted here like js/app.js does it, gzip or plain) gives "news" and the reminders
# (tombstone, done, archived thread, past date, Inbox fallback), already merged devices are skipped, stale devices
# ignored, damaged data of another device, bad token.
# Run:  python3 testy/test_synccore.py      (needs: javac/java 11+, cryptography)
import base64, gzip, hashlib, json, os, re, subprocess, sys, tempfile, threading, time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import hashes

ROOT = Path(__file__).resolve().parent.parent
TOKEN = 'github_pat_' + 'TESTTOKEN0123456789abcdef'   # split, so the token check of the workflow does not take it as real
CODE = 'abandon ability able about above absent absorb abstract'
REPO = 'jana/memochat-sync'
MINE, OTHER = 'mc-aaaaaaaaaaaa', 'mc-bbbbbbbbbbbb'
KEY = HKDF(algorithm=hashes.SHA256(), length=32, salt=b'MemoChat sync v1', info=b'data').derive(CODE.encode())


def record(name, i, last, data):
    """One encrypted record like js/app.js encRecord: [IV 12 B][length 4 B][AES-GCM], AAD 'name|i|last'."""
    iv = os.urandom(12)
    ct = AESGCM(KEY).encrypt(iv, data, f'{name}|{i}|{1 if last else 0}'.encode())
    return iv + len(ct).to_bytes(4, 'big') + ct

def state_rec(obj, zipped=True):
    body = json.dumps({'app': 'MemoChat', 'format': 1, **obj}).encode()
    return record('state', 0, True, (b'\x01' + gzip.compress(body)) if zipped else (b'\x00' + body))


class GH:
    def __init__(s):
        s.objects, s.refs, s.log = {}, {}, []
        s.lock = threading.Lock()
    def sha(s, kind, data): return hashlib.sha1(kind.encode() + b'\0' + data).hexdigest()
    def blob(s, data):
        h = s.sha('blob', data); s.objects[h] = ('blob', data); return h
    def commit(s, tree, date=None):
        t = s.sha('tree', json.dumps(tree, sort_keys=True).encode()); s.objects[t] = ('tree', tree)
        c = s.sha('commit', (t + str(time.time())).encode())
        s.objects[c] = ('commit', {'tree': t, 'date': date or time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())})
        return c
    def branch_state(s, br):
        tree = s.objects[s.objects[s.refs[br]][1]['tree']][1]
        return {e['path']: e['sha'] for e in tree}


def handler(gh):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def reply(self, st, obj=None, raw=None):
            b = raw if raw is not None else json.dumps(obj).encode()
            self.send_response(st); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)
        def handle_any(self):
            n = int(self.headers.get('Content-Length') or 0)
            body = json.loads(self.rfile.read(n)) if n else None
            m, p = self.command, self.path
            with gh.lock: gh.log.append((m, p))
            if self.headers.get('Authorization') != 'Bearer ' + TOKEN: return self.reply(401, {'message': 'Bad credentials'})
            P = f'/repos/{REPO}'
            if not p.startswith(P): return self.reply(404, {'message': 'Not Found'})
            p = p[len(P):]
            with gh.lock:
                if p.startswith('/git/matching-refs/heads/'):
                    pre = p.split('/heads/')[1]
                    return self.reply(200, [{'ref': 'refs/heads/' + b, 'object': {'sha': c}} for b, c in gh.refs.items() if b.startswith(pre)])
                g = re.match(r'^/git/(blobs|trees|commits)/([a-f0-9]{40})$', p)
                if g and m == 'GET':
                    o = gh.objects.get(g.group(2))
                    if not o: return self.reply(404, {'message': 'Not Found'})
                    if g.group(1) == 'blobs': return self.reply(200, raw=o[1])
                    if g.group(1) == 'trees': return self.reply(200, {'sha': g.group(2), 'tree': o[1]})
                    return self.reply(200, {'sha': g.group(2), 'tree': {'sha': o[1]['tree']}, 'committer': {'date': o[1]['date']}})
                if p == '/git/blobs' and m == 'POST':
                    return self.reply(201, {'sha': gh.blob(base64.b64decode(body['content']))})
                if p == '/git/trees' and m == 'POST':
                    if any(e['sha'] not in gh.objects for e in body['tree']): return self.reply(422, {'message': 'tree.sha not found'})
                    t = gh.sha('tree', json.dumps(body['tree'], sort_keys=True).encode()); gh.objects[t] = ('tree', body['tree'])
                    return self.reply(201, {'sha': t})
                if p == '/git/commits' and m == 'POST':
                    if body.get('parents') != []: return self.reply(422, {'message': 'parents'})
                    c = gh.sha('commit', (body['tree'] + str(time.time())).encode())
                    gh.objects[c] = ('commit', {'tree': body['tree'], 'date': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())})
                    return self.reply(201, {'sha': c})
                if p == '/git/refs' and m == 'POST':
                    br = body['ref'].replace('refs/heads/', '')
                    if br in gh.refs: return self.reply(422, {'message': 'Reference already exists'})
                    gh.refs[br] = body['sha']; return self.reply(201, {'ref': body['ref']})
                r = re.match(r'^/git/refs/heads/(.+)$', p)
                if r and m in ('PATCH', 'DELETE'):
                    if r.group(1) not in gh.refs: return self.reply(422, {'message': 'Not Found'})
                    if m == 'DELETE': del gh.refs[r.group(1)]; return self.reply(204, raw=b'')
                    gh.refs[r.group(1)] = body['sha']; return self.reply(200, {'ref': r.group(1)})
            return self.reply(500, {'message': f'unsupported {m} {p}'})
        do_GET = do_POST = do_PATCH = do_DELETE = handle_any
    return H


fails = []
def check(cond, msg, extra=''):
    print(('  ✓ ' if cond else '  ✗ ') + msg + (f'  | {extra}' if extra != '' and not cond else ''), flush=True)
    if not cond: fails.append(msg)


def main():
    out = Path(tempfile.mkdtemp())
    src = [str(x) for x in (ROOT / 'testy/java/org/json').glob('*.java')] + \
          [str(ROOT / 'android/src/io/github/tvspk/memochat/SyncCore.java'), str(ROOT / 'testy/java/SyncCoreRun.java')]
    r = subprocess.run(['javac', '-nowarn', '-d', str(out)] + src, capture_output=True, text=True)
    if r.returncode: print(r.stderr); sys.exit('javac failed')
    gh = GH()
    srv = ThreadingHTTPServer(('127.0.0.1', 0), handler(gh))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    api = f'http://127.0.0.1:{srv.server_address[1]}'
    now = int(time.time() * 1000)

    def run(pack, uploaded=None, token=TOKEN, t=now):
        f = out / 'pack.json'; f.write_text(json.dumps(pack))
        r = subprocess.run(['java', '-cp', str(out), 'io.github.tvspk.memochat.SyncCoreRun', api, token, CODE, REPO, MINE, str(f), uploaded or '-', str(t)],
                           capture_output=True, text=True)
        lines = [l for l in r.stdout.splitlines() if l.startswith('{')]
        if not lines: print(r.stdout, r.stderr); raise SystemExit('runner failed')
        return json.loads(lines[-1])

    inbox = {'id': 'inbox0', 'name': 'Inbox', 'system': 'inbox', 'createdAt': 1, 'lastActivity': 1, 'updatedAt': 1}
    mine = {'threads': [inbox], 'notes': [], 'tombs': {}}
    st = state_rec(mine)
    pieces = [gh.blob(record('a-att1', j, j == 1, b'x' * 100)) for j in range(2)]
    pack = {'hash': 'h1', 'upHash': None, 'state': base64.b64encode(st).decode(), 'files': {'att1': pieces}, 'seen': {},
            'lang': 'en', 'photoMsg': 'Photo', 'allDay': 'All day'}

    print('Upload of the package')
    r1 = run(pack)
    check(r1['uploaded'] and r1['uploadedHash'] == 'h1' and r1['error'] is None, 'first run uploads', r1)
    tree = gh.branch_state(MINE) if MINE in gh.refs else {}
    check(MINE in gh.refs and gh.objects[tree.get('state', '')][1] == st, 'own branch has exactly the app’s encrypted state')
    check(tree.get('a-att1-0') == pieces[0] and tree.get('a-att1-1') == pieces[1], 'attachment pieces listed in the tree')
    n0 = len(gh.log); r2 = run(pack, uploaded='h1')
    check(not r2['uploaded'] and not any(m == 'POST' for m, _ in gh.log[n0:]), 'same package again: nothing uploaded')
    n0 = len(gh.log); r3 = run({**pack, 'hash': 'h2', 'upHash': 'h2'})
    check(not r3['uploaded'] and not any(m == 'POST' for m, _ in gh.log[n0:]), 'the app uploaded it already: nothing uploaded')
    c_before = gh.refs[MINE]; r4 = run({**pack, 'hash': 'h3'}, uploaded='h1')
    check(r4['uploaded'] and gh.refs[MINE] != c_before, 'a newer package replaces the branch (PATCH, or DELETE + POST without PATCH)')

    print('Another device: news and reminders')
    tomorrow = (datetime.now() + timedelta(days=1)).strftime('%Y-%m-%d')
    work = {'id': 'th-work', 'name': 'Work', 'createdAt': 1, 'lastActivity': 1, 'updatedAt': 5}
    old = {'id': 'th-old', 'name': 'Old', 'archived': True, 'createdAt': 1, 'lastActivity': 1, 'updatedAt': 5}
    note = lambda i, th, **k: {'id': i, 'threadId': th, 'type': 'text', 'text': f'Text {i}', 'title': '', 'createdAt': 1, 'updatedAt': 10,
                               'due': {'date': tomorrow, 'time': '10:00'}, **k}
    other = {'threads': [inbox, work, old], 'tombs': {'n-gone': 20}, 'notes': [
        note('n-ok', 'th-work'), note('n-done', 'th-work', done=True), note('n-gone', 'th-work'), note('n-arch', 'th-old'),
        note('n-past', 'th-work', due={'date': '2020-01-01', 'time': '10:00'}), note('n-lost', 'th-missing'),
        note('n-trash', 'th-work', deletedAt=30)]}
    cB = gh.commit([{'path': 'state', 'type': 'blob', 'mode': '100644', 'sha': gh.blob(state_rec(other, zipped=False))}])
    gh.refs[OTHER] = cB
    r5 = run({**pack, 'hash': 'h4'}, uploaded='h3')
    al = {a['note']: a for a in (r5['alarms'] or [])}
    check(r5['remoteNews'] and r5['error'] is None, 'news from the other device (plain, not gzip)', r5)
    want = int(datetime.strptime(tomorrow + ' 09:45', '%Y-%m-%d %H:%M').timestamp() * 1000)
    check(set(al) == {'n-ok', 'n-lost'}, 'reminders only for live, not done notes in live threads with a future date', sorted(al))
    check(al.get('n-ok', {}).get('at') == want and al['n-ok']['text'].startswith('Work · '), 'reminder 15 min before, with the thread name', al.get('n-ok'))
    check(al.get('n-lost', {}).get('text', '').startswith('Inbox · '), 'note of an unknown thread: in the Inbox', al.get('n-lost'))
    n0 = len(gh.log); r6 = run({**pack, 'hash': 'h4', 'seen': {OTHER: cB}}, uploaded='h4')
    check(not r6['remoteNews'] and r6['alarms'] is None and not any('/git/blobs/' in u for _, u in gh.log[n0:]),
          'already merged by the app: nothing downloaded, no news')
    gh.refs[OTHER] = gh.commit([{'path': 'state', 'type': 'blob', 'mode': '100644', 'sha': gh.blob(state_rec(other))}], date='2020-01-01T00:00:00Z')
    r7 = run({**pack, 'hash': 'h4'}, uploaded='h4')
    check(not r7['remoteNews'], 'a device that has not synced for 300 days is ignored')
    gh.refs[OTHER] = gh.commit([{'path': 'state', 'type': 'blob', 'mode': '100644', 'sha': gh.blob(state_rec(other))}])
    r8 = run({**pack, 'hash': 'h4'}, uploaded='h4')
    check(r8['remoteNews'] and 'n-ok' in {a['note'] for a in r8['alarms']}, 'gzip state of another device read too')

    print('Errors')
    gh.refs[OTHER] = gh.commit([{'path': 'state', 'type': 'blob', 'mode': '100644', 'sha': gh.blob(os.urandom(80))}])
    r9 = run({**pack, 'hash': 'h5'}, uploaded='h4')
    check(r9['error'] == 'damaged' and r9['uploaded'], 'damaged state of another device: “damaged”, own package still uploaded', r9)
    r10 = run({**pack, 'hash': 'h6'}, uploaded='h5', token='github_pat_' + 'x' * 30)
    check(r10['error'] == 'token' and not r10['uploaded'], 'bad token: “token”', r10)

    srv.shutdown()
    print('\n' + ('ALL SYNCCORE TESTS PASSED' if not fails else f'{len(fails)} FAILED: ' + '; '.join(fails)))
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
