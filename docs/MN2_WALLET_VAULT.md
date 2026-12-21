# MN2 wallet vault and Process tab

**Site vault:** `/vault` and `/vault#local-pay`  
**Qt source:** `external/MasterNoder2` on `release/v1.3.2.0-p0-stability`  
**Source test version:** `1.3.3.0` (not published)  
**Published wallet binaries:** `v1.3.2.0` — these do **not** include the Process tab

The vault encrypts a chosen snapshot with **AES-256-GCM** and seals the ciphertext with **SHA-256**. **SHA256CSM** is the MasterNoder2 chain hash. It is not the vault cipher.

Process analysis is metadata only: PID, name, path, threads, parent, and optional start time, owner, and executable SHA-256. Process memory is not captured.

---

## What the system does today

| Surface | Role |
| --- | --- |
| Website `/vault` | Choose a site process, encrypt, open a package |
| Website `/vault#local-pay` | Paste or upload a Qt process snapshot and pay the MN2 fee |
| Profile wallet vault tab | Same site-process encrypt flow, plus a pay link |
| Qt **Data vault...** | Local AES-256-GCM seal of wallet/transactions/addresses/custom file |
| Qt **Process** tab | List, analyze, save, or copy a local process snapshot |

Fee: **0.001 MN2 per started megabyte** from the site MN2 balance. Decrypt is free. The passphrase is never stored.

JSON is useful for pasting a package, but it is not the best file for storing encrypted process data. The downloadable seal is a compact `.mn2vault` file (`MN2V` magic, version, KDF iterations, salt, nonce, SHA-256, ciphertext). JSON packages still open. The site account store keeps the same fields so older seals remain readable.

Website payment is live on masternoder.dk. The Desktop wallet `OneDrive\Skrivebord\masternoder2-qt.exe` is the 1.3.3.0 test build with the Process tab and matching snapshot hashes. The previous enrichment binary is kept beside it as `masternoder2-qt.exe.v1.3.3.0-pre-hashfix.bak`.

---

## How to test the Qt wallet version

This Windows machine currently has no native C++/Qt toolchain (`gcc`, `make`, `qmake`, `cmake` missing) and WSL has no installed distro. A local compile cannot finish here until one of those is installed.

Open the Desktop test wallet:

```powershell
& "$env:USERPROFILE\OneDrive\Skrivebord\masternoder2-qt.exe"
```

Help → About should show `v1.3.3.0`. The left toolbar includes **Process**. The previous release binary is `masternoder2-qt.exe.v1.3.2.0-20261218.bak`.

### Compile a test wallet

Do **not** build on Windows native. Use Linux, WSL, or the production Linux host.

**Linux / WSL Qt build (fast, system libs):**

```bash
cd /path/to/Masternoder.dk
VERSION=v1.3.3.0 CHECKOUT_BRANCH=release/v1.3.2.0-p0-stability \
  USE_DEPENDS=0 bash scripts/mn2_build_qt_release.sh --target linux
```

The remote builder checks out a GitHub branch. Until the Process/vault source is pushed to `jonK341/MasterNoder2`, a remote checkout of `release/v1.3.2.0-p0-stability` will **not** include the new tab. Build from the local `external/MasterNoder2` tree, or apply `docs/patches/mn2-qt-v1.3.3.0-wallet-vault.patch` after checkout. Apply that patch on the GitHub branch as-is. Do not apply it after the older 1.3.0 / 1.3.1 version patches, because those rewrite `configure.ac`.

**From the local nested source (Linux/WSL):**

```bash
cd external/MasterNoder2
./autogen.sh
./configure --with-gui=qt5 --disable-tests --disable-bench --with-unsupported-ssl
make -j"$(nproc)" src/qt/masternoder2-qt
QT_QPA_PLATFORM=offscreen ./src/qt/masternoder2-qt -version
```

Expect version **1.3.3.0**.

On the HT builder, keep `/usr/local` protobuf first at link time. The host also has a newer system `libprotobuf`, and a later `-L/usr/lib/x86_64-linux-gnu` can otherwise steal `-lprotobuf`:

```bash
./configure --with-gui --disable-tests --disable-bench --with-unsupported-ssl \
  LDFLAGS="-L/usr/local/lib -Wl,-rpath,/usr/local/lib"
```

**Windows zip via Linux/HT cross-compile:**

```powershell
python scripts/mn2_build_qt_release_remote.py --target win --ask-pass
```

Needs SSH to the build host. Windows Qt requires depends; do not pass `--fast`.

**macOS:** follow `docs/MN2_MACOS_BUILD.md`, but check out this local source or apply the 1.3.3.0 patch first.

### Manual Qt test checklist

1. Start the newly built `masternoder2-qt`.
2. Confirm **Help → About** shows `1.3.3.0`.
3. Open **Process** (`Alt+8`).
4. Refresh, filter, select a process, click **Analyze**.
5. Confirm the JSON has `"memory_captured": false` and no memory dump fields.
6. **Save snapshot** to `local-process.json`.
7. Confirm the quote shows bytes, billed MB, and the website MN2 fee before paying.
8. **Upload snapshot to website** sends the JSON to a pending id and opens `/vault?pending=...#local-pay`. **Pay and encrypt on website** still copies the JSON and opens `/vault#local-pay`. For a local Flask test, start the wallet with `MN2_VAULT_URL=http://127.0.0.1:5003` or set QSettings `mn2VaultUrl`.
9. On the website, sign in, review PID/name/path, pay, then **Download .mn2vault**.
10. Open a seal with the passphrase and the `.mn2vault` file, or paste a JSON package. Qt **Open package** still accepts the JSON package.

### Website / unit tests (no Qt compile required)

```powershell
.venv\Scripts\python.exe -m pytest tests/unit/test_mn2_wallet_vault.py tests/unit/test_mn2_wallet_vault_components.py tests/unit/test_mn2_wallet_vault_all_components.py tests/unit/test_mn2_wallet_vault_benchmark.py -q
```

Local pay UI: `http://127.0.0.1:5003/vault#local-pay`

---

## Optional vault enrichments

These stay optional. The original pay-and-encrypt flow still works. Rules stay the same: metadata analysis, optional paid encrypt, no process-memory dumps.

1. **Direct Qt upload** — Process tab **Upload snapshot to website** posts to `/api/mn2/vault/pending` and opens `/vault?pending=ID#local-pay`. Copy-paste remains available.
2. **Configurable pay URL** — `MN2_VAULT_URL` or QSettings `mn2VaultUrl`. Production default remains `https://masternoder.dk`.
3. **Quote before pay** — Process tab and `/vault#local-pay` show bytes, billed MB, and MN2 fee before charging.
4. **Open package in Qt** — Data vault and Process tab can paste a website seal and decrypt locally. Opening is free.
5. **Richer safe metadata** — start time, executable SHA-256, and owner when the OS allows it. Still no memory pages.
6. **Snapshot preview on the website** — `/api/mn2/vault/preview-snapshot` shows PID/name/path and rejects bad JSON before charging.
7. **Signed snapshot** — analysis includes `snapshot_sha256`. The hash is SHA-256 of compact JSON with sorted keys, skipping `snapshot_sha256`, `signature`, and `signed_address`. Optional **Sign snapshot** adds wallet `signmessage` over that hash. The site verifies the hash and, when RPC is available, the signature.
8. **ISO report on `/vault`** — `/api/mn2/vault/iso-report` shows the last time-behaviour numbers.
9. **Production deploy** — `/vault`, APIs, and static JS on masternoder.dk, including the enrichment endpoints.
10. **1.3.3.0 test binaries** — local Linux tar and Windows zip. `docs/MN2_DOWNLOADS.md` stays on published `v1.3.2.0` until 1.3.3.0 is released.

---

## Final todo list

Last issues we can name from the current source, tests, and this PC:

1. **Push Qt source** — `external/MasterNoder2` is gitignored here. Commit and push Process tab, Data vault, Makefile/CMake wiring, and `configure.ac` `1.3.3.0` to `jonK341/MasterNoder2`.
2. **Compile a test wallet** — done. Linux tar: `dist/MasterNoder2-qt-linux-1.3.3.0.tar.gz`. Windows zip: `dist/MasterNoder2-qt-win-1.3.3.0.zip`.
3. **Replace the Desktop binary** — done. Desktop exe is 1.3.3.0. Old binary kept as `.bak`.
4. **Deploy the website vault** — done on masternoder.dk: `/vault`, vault APIs, and `profile-mn2-wallet.js`.
5. **Qt pay URL for local tests** — done in the 1.3.3.0 GUI. Default remains `https://masternoder.dk/vault`.
6. **Install a build environment on this PC** — this PC still has no local compiler. Builds used the HT remote builder.
7. **Keep `TARGET_VERSION` at `v1.3.2.0`** until 1.3.3.0 is published. Test binaries exist locally; they are not the GitHub release assets yet.
8. **Run the manual Qt checklist** — started the 1.3.3.0 wallet, confirmed About `v1.3.3.0-359aeda-dirty`, opened Process, listed processes, analyzed `masternoder2-qt.exe` with path/owner/start/`exe_sha256` and `"memory_captured": false`.
9. **Optional enrichments** — implemented as optional vault extras. The Desktop 1.3.3.0 binary now includes the Process-tab buttons, richer metadata, and a snapshot hash that matches the website preview.

Done already: website pay flow, vault unit/component/ISO benchmark tests, Process tab source, local Flask pay verification, Linux and Windows 1.3.3.0 test builds, optional vault enrichments on the site, and Qt snapshot hashes accepted by `/api/mn2/vault/preview-snapshot`.
