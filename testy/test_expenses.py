# Expenses thread: parsing of "[d.m.] category amount [note]", ambiguous / unknown categories, bubbles, totals,
# the category bar and suggestions, the summary, and the XLSX export (checked with openpyxl and, if installed,
# recalculated by LibreOffice).
# Run:  python3 testy/test_expenses.py      (needs: playwright with Chromium, openpyxl; LibreOffice optional)
import base64, io, os, shutil, subprocess, sys, tempfile, threading, time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from playwright.sync_api import sync_playwright
import openpyxl

ROOT = Path(__file__).resolve().parent.parent
fails = []
def check(cond, msg, extra=''):
    print(('  ✓ ' if cond else '  ✗ ') + msg + (f'  | {extra}' if not cond and not (isinstance(extra, str) and extra == '') else ''), flush=True)
    if not cond: fails.append(msg)

def send(pg, text):
    pg.fill('#cInput', text); pg.dispatch_event('#cInput', 'input'); pg.click('#cSend'); pg.wait_for_timeout(250)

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
        for _ in range(100):
            if pg.evaluate('() => !!(window.__mc && __mc.S && __mc.S.threads.length)'): break
            time.sleep(0.1)

        print('parsing')
        P = "([l, d]) => __mc.expLine(l, new Date(d).getTime())"
        def parse(l, d='2026-12-10T12:00'): return pg.evaluate(P, [l, d])
        r = parse('food 250'); check(r == {'cat': 'food', 'cents': 25000, 'note': '', 'date': '2026-12-10'}, 'food 250', r)
        r = parse('rest 500 motyka'); check(r['cat'] == 'rest' and r['note'] == 'motyka', 'rest with a note', r)
        r = parse('FOO 89,50 lidl a kaufland'); check(r['cat'] == 'food' and r['cents'] == 8950 and r['note'] == 'lidl a kaufland', 'prefix, upper case, decimal comma, long note', r)
        r = parse('care 12.5'); check(r['cents'] == 1250, 'decimal point', r)
        r = parse('rest -200 boty'); check(r['cents'] == -20000, 'refund (negative)', r)
        r = parse('s 399'); check(r['cat'] == 'subs', 'one letter where unique (s = subs)', r)
        r = parse('tr 120'); check(r['err'] == 'amb' and sorted(r['cands']) == ['travel', 'treats', 'tribe'], 'tr = ambiguous', r)
        r = parse('f 10'); check(r['err'] == 'amb', 'f = ambiguous (food, film)', r)
        r = parse('ren 15000'); check(r['cat'] == 'rent', 'ren = rent', r)
        r = parse('fod 250'); check(r['err'] == 'unknown', 'unknown category', r)
        check(parse('zkontrolovat vyúčtování') is None, 'text without a number = plain note')
        r = parse('8.12. travel 120'); check(r['date'] == '2026-12-08', 'date d.m.', r)
        r = parse('8.12. travel 120', '2027-01-03T10:00'); check(r['date'] == '2026-12-08', 'December date written in January = last year', r)
        r = parse('15.12. travel 120'); check(r['err'] == 'date', 'future date refused', r)
        r = parse('31.2. travel 120'); check(r['err'] == 'date', 'impossible date refused', r)

        print('switching on')
        pg.evaluate("() => { document.querySelector('[data-act=main-menu]') }")
        pg.evaluate("() => __mc.expToggle()"); pg.wait_for_timeout(300)
        th = pg.evaluate("() => { const t = __mc.expThread(); return t && {id: t.id, kind: t.kind, name: t.name}; }")
        check(th and th['kind'] == 'expenses', 'expenses thread created', th)
        pg.evaluate("() => __mc.expToggle()"); pg.wait_for_timeout(200)
        check(pg.evaluate("() => __mc.expThread().archived"), 'switched off = archived')
        pg.evaluate("() => __mc.expToggle()"); pg.wait_for_timeout(200)
        check(pg.evaluate("() => !__mc.expThread().archived && __mc.S.threads.filter(x => x.kind === 'expenses').length === 1"), 'switched on again: the same one thread')
        kept = pg.evaluate("() => { const t = __mc.expThread(); return __mc.sanitizeData({threads: [t], notes: []}).threads[0].kind; }")
        check(kept == 'expenses', 'kind survives sanitizeData (backup, sync)', kept)

        pg.click(f'.trow[data-tid="{th["id"]}"]'); pg.wait_for_selector('#cInput')
        bar = pg.inner_text('.expbar')
        check('foo' in bar and 'tre' in bar and 's' in bar and 'res' in bar, 'category bar with short forms', bar)
        pg.click('.expbar'); pg.wait_for_timeout(150)
        check(pg.locator('.expbar.folded').count() == 1, 'tap folds the bar')
        pg.click('.expbar'); pg.wait_for_timeout(150)

        print('suggestions')
        pg.fill('#cInput', 't'); pg.dispatch_event('#cInput', 'input'); pg.wait_for_timeout(100)
        sug = pg.inner_text('#cSug'); check('travel' in sug and 'treats' in sug and 'tribe' in sug, 'typing t suggests travel / treats / tribe', sug)
        pg.fill('#cInput', 'tra'); pg.dispatch_event('#cInput', 'input'); pg.wait_for_timeout(100)
        check(pg.locator('#cSug.hidden').count() == 1, 'clear category: no suggestions')
        pg.fill('#cInput', 're'); pg.dispatch_event('#cInput', 'input'); pg.wait_for_timeout(100)
        pg.tap('#cSug [data-sug="rest"]'); pg.wait_for_timeout(100)
        check(pg.input_value('#cInput') == 'rest ', 'tapping a suggestion completes the word', pg.input_value('#cInput'))
        pg.fill('#cInput', '')

        print('sending')
        send(pg, 'food 250')
        send(pg, 'foo 180 lidl\nrest 500 motyka\ntre 65')
        send(pg, 'fod 250')
        check(pg.input_value('#cInput') == 'fod 250', 'unknown category: not saved, text stays')
        check('Unknown category' in pg.inner_text('.snack'), 'warning shown', pg.inner_text('.snack'))
        pg.click('.snack button'); pg.wait_for_timeout(250)
        check(pg.input_value('#cInput') == '', '“Save as note” saves it anyway')
        send(pg, 'tr 120')
        check(pg.locator('.sheet').count() == 1, 'ambiguous: asks which category')
        pg.click('.sheet .mi >> text=travel'); pg.wait_for_timeout(300)
        n = pg.evaluate("() => __mc.S.notes.filter(n => !n.deletedAt).map(n => n.text)")
        check('travel 120' in n, 'the chosen category is written into the note', n)
        d = pg.evaluate("() => { const x = new Date(); x.setDate(x.getDate() - 2); return `${x.getDate()}.${x.getMonth()+1}.`; }")
        send(pg, f'{d} bike 1200 řetěz')
        send(pg, 'zkontrolovat vyúčtování')
        notes = pg.locator('.note')
        check(notes.count() == 6, '6 notes in the thread', notes.count())
        t1 = pg.inner_text('.note >> nth=1')
        check('food' in t1 and '180 Kč' in t1 and 'lidl' in t1 and 'rest' in t1 and 'motyka' in t1, 'bubble shows category, amount, note', t1)
        check(pg.locator('.note .exp.bad').count() == 1, 'the note saved anyway is marked as not recognised')
        tb = pg.inner_text('.note >> nth=4')
        check('bike' in tb and d.replace('.', '. ', 1).rstrip() in tb, 'backdated expense shows its date', tb)
        check(pg.locator('.note >> nth=5').locator('.exp').count() == 0, 'a plain note looks like a normal note')
        items = pg.evaluate("() => __mc.expItems(__mc.expThread())")
        check(len(items) == 6, '6 expenses', len(items))
        sub = pg.inner_text('#thHdr .sub')
        same = pg.evaluate("() => { const x = new Date(); x.setDate(x.getDate() - 2); return x.getMonth() === new Date().getMonth(); }")
        digits = lambda s: ''.join(ch for ch in s if ch.isdigit())
        check(digits(sub).endswith('2315' if same else '1115'), 'header shows this month’s total', sub)
        day = pg.inner_text('.day >> nth=0')
        check(digits(day).endswith('1115'), 'day separator shows the day total (backdated expense not counted)', day)

        print('editing')
        nid = pg.evaluate("() => __mc.S.notes.find(n => n.text === 'food 250').id")
        pg.evaluate("(id) => { const n = __mc.S.notes.find(n => n.id === id); n.text = 'food 300'; __mc.render(); }", nid)
        check(sum(i['cents'] for i in pg.evaluate("() => __mc.expItems(__mc.expThread())")) == 30000+18000+50000+6500+12000+120000, 'edited note changes the totals')

        print('summary')
        pg.click('[data-act=exp-summary]'); pg.wait_for_timeout(200)
        sm = pg.inner_text('.expsum')
        check('rest' in sm and 'Total' in sm and ('2,365' in sm if same else '1,165' in sm), 'summary shows categories and total', sm)
        pg.click('.expsum [data-x=prev]'); pg.wait_for_timeout(100)
        check('No expenses' in pg.inner_text('.expsum') or 'bike' in pg.inner_text('.expsum'), 'previous month', pg.inner_text('.expsum'))
        pg.click('.expsum [data-x=close]')

        print('sync')
        m = pg.evaluate("""() => { const mk = (id) => ({id, name: 'Expenses', emoji: '💰', kind: 'expenses', pinned: false, archived: false, hideDone: false, createdAt: 1, lastActivity: 1, updatedAt: 5});
          const L = {threads: [mk('aaa')], notes: [{id: 'n1', threadId: 'aaa', type: 'text', text: 'food 1', createdAt: 1, updatedAt: 5}], tombs: {}};
          const R = {threads: [mk('bbb')], notes: [{id: 'n2', threadId: 'bbb', type: 'text', text: 'rest 2', createdAt: 1, updatedAt: 5}], tombs: {}};
          const o = __mc.syncMerge(L, R, {since: 0, now: 10});
          return {th: o.threads.filter(x => x.kind === 'expenses').map(x => x.id), notes: o.notes.map(n => n.threadId)}; }""")
        check(m['th'] == ['aaa'] and m['notes'] == ['aaa', 'aaa'], 'two expenses threads from two devices become one, notes kept', m)

        print('export')
        sample = [
          {'date': '2026-12-08', 'cat': 'food', 'cents': 25000, 'note': '', 'ts': 1},
          {'date': '2026-12-08', 'cat': 'food', 'cents': 18000, 'note': 'lidl', 'ts': 2},
          {'date': '2026-12-08', 'cat': 'travel', 'cents': 12000, 'note': '', 'ts': 3},
          {'date': '2026-12-08', 'cat': 'rest', 'cents': 50000, 'note': 'motyka', 'ts': 4},
          {'date': '2026-12-08', 'cat': 'rest', 'cents': 9050, 'note': 'žárovky & <spol>', 'ts': 5},
          {'date': '2026-12-09', 'cat': 'food', 'cents': 41000, 'note': '', 'ts': 6},
          {'date': '2027-01-02', 'cat': 'rent', 'cents': 1500000, 'note': '', 'ts': 7},
          {'date': '2027-01-03', 'cat': 'rest', 'cents': -20000, 'note': 'vratka', 'ts': 8},
        ]
        b64 = pg.evaluate("""async (items) => { const blob = await __mc.expXlsx(items); const u = new Uint8Array(await blob.arrayBuffer());
          let s = ''; for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000)); return btoa(s); }""", sample)
        tmp = Path(tempfile.mkdtemp()); f = tmp / 'test.xlsx'; f.write_bytes(base64.b64decode(b64))
        wb = openpyxl.load_workbook(f)
        check(wb.sheetnames == ['Overview', 'Entries', 'Summary'], 'three sheets', wb.sheetnames)
        ov = wb['Overview']
        hdr = [c.value for c in ov[1]]
        check(hdr == ['Date', 'food', 'treats', 'travel', 'subs', 'care', 'pals', 'film', 'bike', 'tribe', 'rent', 'rest', 'rest note'], 'Overview header in the agreed order', hdr)
        rows = [[c.value for c in r] for r in ov.iter_rows(min_row=2, max_row=5)]
        check(rows[0][1] == 250 and rows[0][3] == 120 and rows[0][11] == 500 and rows[0][12] == 'motyka', 'day 1, row 1', rows[0])
        check(rows[1][1] == 180 and rows[1][11] == 90.5 and rows[1][12] == 'žárovky & <spol>' and rows[1][3] is None, 'day 1, row 2 (food and rest again)', rows[1])
        check(rows[2][1] == 410, 'day 2', rows[2])
        check(ov['A2'].is_date and str(ov['A2'].value)[:10] == '2026-12-08', 'real dates', ov['A2'].value)
        check(ov['B3'].comment is not None and ov['B3'].comment.text == 'lidl', 'food note = cell comment', ov['B3'].comment)
        check(ov['L2'].comment is None, 'rest note is not a comment (own column)')
        en = wb['Entries']
        check(en.max_row == 9 and [c.value for c in en[3]][1:] == ['food', 180, 'lidl'], 'Entries: one row per expense', [c.value for c in en[3]])
        su = wb['Summary']
        check([su['A2'].value, su['A3'].value, su['A4'].value] == ['2026-12', '2027-01', 'Total'], 'Summary months + total', [su['A2'].value, su['A3'].value])
        check(str(su['B2'].value).startswith('=SUMIFS(Entries!$C:$C,Entries!$B:$B,"food"'), 'Summary uses formulas', su['B2'].value)
        if shutil.which('soffice'):
            out = tmp / 'out'
            subprocess.run(['soffice', '--headless', '--calc', '--convert-to', 'xlsx', '--outdir', str(out), str(f)], capture_output=True, timeout=180)
            g = out / 'test.xlsx'
            check(g.exists(), 'LibreOffice opens the file')
            if g.exists():
                w2 = openpyxl.load_workbook(g, data_only=True); s2 = w2['Summary']
                vals = {s2.cell(1, c).value: (s2.cell(2, c).value, s2.cell(3, c).value) for c in range(2, 14)}
                check(vals['food'] == (840, 0) and vals['rest'] == (590.5, -200) and vals['rent'] == (0, 15000) and vals['Total'] == (1550.5, 14800),
                      'LibreOffice recalculates the Summary formulas to the right totals', vals)
                o2 = w2['Overview']
                check(o2['B3'].comment is not None and 'lidl' in o2['B3'].comment.text, 'comment survives in LibreOffice', o2['B3'].comment)
        else:
            print('  (LibreOffice not installed: recalculation not checked)')
        for e in errs: check(False, 'no script errors', e)
        b.close()
    srv.shutdown()
    print('\n' + ('ALL EXPENSE TESTS PASSED' if not fails else f'{len(fails)} FAILED: ' + '; '.join(fails)))
    sys.exit(1 if fails else 0)

if __name__ == '__main__':
    main()
