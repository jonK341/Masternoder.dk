"""CI guard: fail if wallet files or private-key material are committed.

Scans every file tracked by git (``git ls-files``). It looks for:
  * wallet files (wallet.dat and backups of it),
  * wallet dumps (the header line dumpwallet writes),
  * WIF-style private keys assigned to key-like names
    (privkey / private_key / masternodeprivkey / wif = <51-52 base58 chars>),
  * PEM private key blocks.
Matches are reported by path and line number only; the secret itself is never printed.
Vendored upstream sources (``external/``) are skipped; they contain test vectors.
"""
from __future__ import annotations

import os
import re
import subprocess
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

SKIP_PREFIXES = ("external/",)
WALLET_FILE_RE = re.compile(r"(^|/)wallet[^/]*\.dat([.][^/]*)?$|\.wallet$", re.IGNORECASE)
WIF_ASSIGN_RE = re.compile(
    r"(masternodeprivkey|privkey|private_key|priv_key|\bwif\b)[\"' ]*[:=][\"' ]*[1-9A-HJ-NP-Za-km-z]{51,52}\b",
    re.IGNORECASE,
)
PEM_RE = re.compile(r"-----BEGIN (RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")
DUMP_RE = re.compile(r"# Wallet dump" r" created by")  # split so this file does not match itself


def _tracked_files():
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
        ).stdout
    except Exception:  # not a git checkout (e.g. sdist) -> nothing to check
        return []
    return [p for p in out.decode("utf-8", "replace").split("\0") if p]


def find_violations(paths=None, root=ROOT):
    violations = []
    for rel in paths if paths is not None else _tracked_files():
        if rel.startswith(SKIP_PREFIXES):
            continue
        if WALLET_FILE_RE.search(rel):
            violations.append(f"{rel}: wallet file is tracked")
            continue
        full = os.path.join(root, rel)
        try:
            if os.path.getsize(full) > 5_000_000:
                continue
            with open(full, "rb") as fh:
                raw = fh.read()
        except OSError:
            continue
        if b"\0" in raw[:4096]:
            continue
        text = raw.decode("utf-8", "replace")
        for no, line in enumerate(text.splitlines(), 1):
            if WIF_ASSIGN_RE.search(line):
                violations.append(f"{rel}:{no}: private key (WIF) assigned")
            elif PEM_RE.search(line):
                violations.append(f"{rel}:{no}: PEM private key block")
            elif DUMP_RE.search(line):
                violations.append(f"{rel}:{no}: wallet dump")
    return violations


class NoCommittedSecretsTest(unittest.TestCase):
    def test_no_wallet_files_or_private_keys_tracked(self):
        violations = find_violations()
        self.assertEqual(violations, [], "Remove these from git and rotate the keys:\n" + "\n".join(violations))

    def test_detector_catches_samples(self, tmp_name="sample_secret.txt"):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            fake_wif = "7" + "a" * 50  # base58-shaped, not a real key
            with open(os.path.join(d, tmp_name), "w") as fh:
                fh.write(f"masternodeprivkey={fake_wif}\n")
            open(os.path.join(d, "wallet.dat"), "w").close()
            found = find_violations([tmp_name, "wallet.dat", "backups/wallet.dat.2026-12-08"], root=d)
        self.assertTrue(any("WIF" in v for v in found))
        self.assertTrue(any("wallet.dat: wallet file" in v for v in found))
        self.assertTrue(any("backups/wallet.dat.2026-12-08" in v for v in found))


if __name__ == "__main__":
    unittest.main()
