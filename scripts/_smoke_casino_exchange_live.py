"""Live smoke for casino + exchange after deploy."""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = "https://masternoder.dk"
checks: list[tuple[str, bool, str]] = []


def get(path: str, timeout: int = 45):
    url = BASE + path
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, r.headers.get("Content-Type", ""), r.read()
    except urllib.error.HTTPError as e:
        body = e.read() if e.fp else b""
        return e.code, e.headers.get("Content-Type", ""), body
    except Exception as e:
        return None, "", str(e).encode()


def ok(name: str, cond: bool, detail: str = "") -> None:
    checks.append((name, bool(cond), detail))


def main() -> int:
    st, _ct, body = get("/casino/")
    html = body.decode("utf-8", "replace") if isinstance(body, bytes) else ""
    ok("casino HTML 200", st == 200, f"status={st}")
    ok(
        "casino Fund & Play",
        "casino-fund-play" in html and ("Fund &amp; Play" in html or "Fund & Play" in html),
    )
    ok("casino Hot tables", "Hot tables" in html)
    ok("casino All games tab", "casino-tab-all-games" in html)
    ok("casino Free play tab", "casino-tab-free-play" in html)
    ok("casino Lounge tab", "casino-tab-lounge" in html)
    ok("casino.js cache", "casino.js?v=20261122fix" in html)

    st, _ct, body = get("/api/casino/config")
    cfg = json.loads(body.decode()) if body and st == 200 else {}
    ids = [x.get("id") for x in (cfg.get("featured_games") or [])]
    ok("casino config 200", st == 200, f"status={st}")
    ok(
        "casino hot featured",
        ids == ["dice", "keno", "slots", "coin-flip", "crash", "roulette"],
        str(ids),
    )

    st, _ct, body = get("/api/casino/balance?user_id=smoke_user")
    bal = json.loads(body.decode()) if body and st == 200 else {}
    ok(
        "casino balance 200",
        st == 200 and bal.get("success"),
        str(bal.get("error") or bal.get("balance")),
    )

    st, _ct, body = get("/api/casino/deposit/packs?user_id=smoke_user")
    packs = json.loads(body.decode()) if body and st == 200 else {}
    ok(
        "casino deposit packs",
        st == 200 and packs.get("success") and len(packs.get("packs") or []) >= 1,
        f"n={len(packs.get('packs') or [])}",
    )

    st, _ct, body = get("/api/casino/mn2/buyin-packs?user_id=smoke_user")
    mn2 = json.loads(body.decode()) if body and st == 200 else {}
    ok(
        "casino mn2 buyin packs",
        st == 200 and mn2.get("success") and len(mn2.get("packs") or []) >= 3,
        f"n={len(mn2.get('packs') or [])} enabled={mn2.get('enabled')}",
    )

    st, _ct, _body = get("/api/casino/ops/income-summary")
    ok("casino ops fail-closed 403", st == 403, f"status={st}")

    st, _ct, body = get("/api/casino/revenue/report/today")
    rev = json.loads(body.decode()) if body and st == 200 else {}
    ok(
        "casino revenue today",
        st == 200 and rev.get("success") and "house_edge_by_rail" in rev,
        str(list((rev.get("house_edge_by_rail") or {}).keys())),
    )

    st, _ct, body = get("/command-center/")
    cc = body.decode("utf-8", "replace") if isinstance(body, bytes) else ""
    ok("command-center 200", st == 200)
    ok("command-center cashflow UI", "cc-casino-cashflow" in cc or "cc-ops-token" in cc)

    st, _ct, body = get("/exchange/")
    ex = body.decode("utf-8", "replace") if isinstance(body, bytes) else ""
    ok("exchange HTML 200", st == 200, f"status={st}")
    ok("exchange hub/js", "crypto-exchange.js" in ex or "exchange-hub.js" in ex)

    probed = False
    for path, name in [
        ("/api/exchange/health", "exchange health"),
        ("/api/crypto-exchange/health", "crypto-exchange health"),
        ("/api/exchange/controller/hub?user_id=smoke_user", "exchange controller hub"),
        ("/api/exchange/hub", "exchange hub"),
    ]:
        st, _ct, body = get(path)
        if st == 200:
            try:
                data = json.loads(body.decode())
            except Exception:
                data = {}
            keys = list(data)[:8] if isinstance(data, dict) else type(data).__name__
            ok(name, True, f"keys={keys}")
            probed = True
            break
        if st not in (None, 404):
            ok(name, False, f"status={st}")
            probed = True
            break
    if not probed:
        ok("exchange API probe", False, "no known health endpoint responded")

    st, _ct, body = get("/api/exchange/controller/catalog")
    ok("exchange controller catalog", st in (200, 400, 401, 403), f"status={st}")
    if st == 200:
        try:
            cat = json.loads(body.decode())
            ok(
                "exchange catalog payload",
                bool(cat),
                f"keys={list(cat)[:8] if isinstance(cat, dict) else '?'}",
            )
        except Exception as e:
            ok("exchange catalog payload", False, str(e))

    # Stable markets / price battle if exposed
    for path, name in [
        ("/api/exchange/stable-markets", "exchange stable-markets"),
        ("/api/exchange/price-battle/status", "exchange price-battle"),
        ("/api/exchange/multi-wallet/status?user_id=smoke_user", "exchange multi-wallet"),
    ]:
        st, _ct, body = get(path)
        if st == 404:
            continue
        detail = f"status={st}"
        if st == 200 and body:
            try:
                data = json.loads(body.decode())
                detail += f" keys={list(data)[:6] if isinstance(data, dict) else '?'}"
            except Exception:
                pass
        ok(name, st in (200, 400, 401, 403), detail)

    st, _ct, body = get("/api/casino/exchange-bridge?user_id=smoke_user")
    br = json.loads(body.decode()) if body and st == 200 else {}
    ok(
        "casino exchange-bridge",
        st == 200 and (br.get("success") is True or "mn2_balance" in br),
        f"status={st} keys={list(br)[:8]}",
    )

    print("=== SMOKE RESULTS ===")
    failed = 0
    for name, passed, detail in checks:
        mark = "PASS" if passed else "FAIL"
        if not passed:
            failed += 1
        print(f"{mark}: {name}" + (f" — {detail}" if detail else ""))
    print(f"=== {len(checks) - failed}/{len(checks)} passed ===")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
