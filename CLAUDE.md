# Rules for working on MemoChat (this repository is PUBLIC)

Reply to the user in Czech. The user is not a programmer: give GitHub steps one at a time and wait for "hotovo".
How the app works and how a change is released: `README.md`.

## Never
- **One of the original threads was removed for good and must never come back** (the owner asked for this explicitly): not among
  the default threads (only those listed below are allowed), not in tests, sample data, docs, commit messages or release notes.
  Do not name its topic anywhere either.
  `scripts/build_sw.py` and the GitHub Actions workflow stop with an error if its name appears anywhere in the repository.
- No personal data (real names, ages, family) and no secrets: signing key (`*.jks`), keystore password, GitHub token,
  pairing code (8 words). The key lives only in Secrets `MEMOCHAT_KEYSTORE` (base64) and `MEMOCHAT_KEYSTORE_PASSWORD`;
  another key = the update does not install over the old app. The workflow checks for keys and tokens;
  `android/build.sh` stops when the certificate is not the original one (SHA-256 `f1bf74a7…f8b2b2`).

## Build and release
- No build step: `index.html`, `css/app.css`, `js/app.js` (the whole app), `js/qr.js`. After every change
  `python3 scripts/build_sw.py` regenerates `sw.js` (offline file list + version, so installed apps offer the update).
  The hook `.claude/hooks/build.sh` runs it after every reply; the workflow fails when `sw.js` is out of date.
  Edit `sw.js.template`, never `sw.js`.
- New APK: raise `APP_VERSION` in `js/app.js` (1.7.6 → 1.7.7; versionCode is derived from it), push to `main`.
  Actions builds the APK and releases `v<version>` with `memochat.apk` and `version.json`; installed apps offer it.
- The default threads are: Inbox, Work, Home, Shopping, Ideas, Korean, Welsh, Claude, Copilot, AI general, NHL, Cycling, Skiing.
- Expenses (block "Expenses" in `js/app.js`): a thread with `kind:'expenses'` (one only, merged in `syncMerge` like the Inbox);
  expenses are parsed from the notes' text each time, nothing extra is stored. Categories are fixed (`EXP_CATS`).
- Every UI text exists in English and Czech: add it to both `T.en` and `T.cs` (`t('key')`).

## Data and sync
- State `S` = `{threads, notes, tombs, settings}` in IndexedDB (`Store`). Every change goes through `persist()`, which stamps
  `updatedAt` (`stampChanges`, clock corrected to GitHub's) and schedules sync. After replacing data as a whole
  (restore, sync) call `resetSigs()` so it is not stamped as changed.
- One window at a time: the newest window becomes the `owner` (in 'kv'), older ones save, hand over and show “Use here”.
  `Store.save` refuses to write before the data was read (`Store.ready`) or when another window is the owner. If the data can't be
  read, `boot` shows “Try again” and writes nothing; never fall back to `seed()` after an error. Save at once = `saveNow()`.
- Sync (block "Sync" in `js/app.js`, comment at its top): private mailbox repository of the user (Claude has no access
  and must not get it), branch `mc-<12 hex>` per device with one encrypted file `state` (commit without parents),
  attachments as pieces `a-<id>-<n>` ≤ 8 MiB, AES-256-GCM, HKDF salt `MemoChat sync v1`, 8 BIP39 words, QR `MEMOCHAT:` + words
  (`js/qr.js`, `window.MemoQR`). Merge (`syncMerge`): per item the newer `updatedAt` wins, the losing text of a note
  changed on both sides goes to its history, tombstones (`tombs`, kept `TOMB_DAYS`) keep deletions, a newer
  "restore everywhere" mark (`epoch`) takes the other device's data whole. Language and appearance are not synced.
  This is the reference protocol for Gorsaf, Želví sudoku, Moonlight Mart, Gamgol and Alaw (skill "synchronizace-pres-github").
- Android background sync (`android/.../SyncCore.java`, `SyncJob.java`) uploads the package the web app prepared and
  never merges. A change to the mailbox layout (branch, file names, pieces, `memochat-sync.json`) must be made in
  `SyncCore.java` too.

## Checking a change
- `node --check js/app.js`, then the tests (fake GitHub, never the real API):
  - `python3 -u testy/test_sync.py > /tmp/t.log` – sync between 3 devices (setup, join, notes, edits on both sides,
    Trash, deleted forever, attachments in pieces, errors) and `syncMerge` directly. Uses the test hook `window.__mc`
    (only when the page is loaded with `window.__MC_TEST__`, see the end of `js/app.js`).
  - `python3 -u testy/test_synccore.py` – Android background sync (`SyncCore.java`) on a computer (javac/java;
    org.json is a small test-only stand-in in `testy/java/org/json`, the app uses Android's).
  - `python3 -u testy/test_notes.py` – long notes fold to 10 lines with Show more / Show less (`foldLong`, `ui.open`).
  - `python3 -u testy/test_expenses.py` – expenses thread: parsing, warnings, bubbles, totals, summary, XLSX export
    (openpyxl; recalculated by LibreOffice when installed).
  - `python3 -u testy/test_storage.py` – two windows, failed read at start, an edit just before leaving the app.
  - Other screens: load the page (`python3 -m http.server`) in Playwright and look at the changed screen.
- The APK cannot be run here: say so and let the owner check it on the phone.
