"""Check a running deployment from outside. Changes nothing and needs no log-in.

    uv run python scripts/smoke_test.py https://api.peachclub.live https://peachclub.live

Exits with 1 if anything is wrong. Give the site's address twice if site and API share one.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from urllib.parse import parse_qs, urlsplit

import httpx

API = "/api/v1"


def main(api: str, site: str) -> int:
    api, site = api.rstrip("/"), site.rstrip("/")
    https = api.startswith("https://")
    failures = 0

    def check(name: str, test: Callable[[], bool]) -> None:
        nonlocal failures
        try:
            passed, note = test(), ""
        except Exception as error:
            passed, note = False, f" ({type(error).__name__})"
        failures += not passed
        print(f"{'ok  ' if passed else 'FAIL'} {name}{note}")

    with httpx.Client(base_url=api, timeout=10) as client:
        ready = client.get(f"{API}/health/ready")
        check("API, database and Redis are ready", lambda: ready.status_code == 200)
        check("API answers are never cached", lambda: "no-store" in ready.headers["cache-control"])
        check("security headers", lambda: ready.headers["x-content-type-options"] == "nosniff")
        if https:
            check("HTTPS only", lambda: "max-age" in ready.headers["strict-transport-security"])

        cors = client.get(f"{API}/auth/providers", headers={"Origin": site})
        platforms = [name for name in ("instagram", "youtube") if cors.json()[name]["enabled"]]
        check(f"platforms switched on: {', '.join(platforms) or 'none'}", lambda: bool(platforms))
        if api != site:
            check("the site may call the API", lambda: cors.headers["access-control-allow-origin"] == site)
            foreign = client.get(f"{API}/auth/providers", headers={"Origin": "https://example.com"})
            check("other sites may not", lambda: "access-control-allow-origin" not in foreign.headers)

        def check_platform(platform: str) -> None:
            start = client.get(f"{API}/auth/{platform}/start?mode=login")
            cookie = start.headers.get("set-cookie", "")
            target = urlsplit(start.headers.get("location", ""))
            flags = ("__Host-pc_oauth=", "Secure") if https else ("pc_oauth=",)
            check(
                f"{platform}: log-in goes to the platform",
                lambda: start.status_code == 302 and "state=" in target.query,
            )
            check(
                f"{platform}: it returns to this API",
                lambda: parse_qs(target.query)["redirect_uri"] == [f"{api}{API}/auth/{platform}/callback"],
            )
            check(f"{platform}: cookie flags", lambda: all(part in cookie for part in (*flags, "HttpOnly", "Path=/")))
            state = parse_qs(target.query).get("state", [""])[0]
            back = client.get(f"{API}/auth/{platform}/callback", params={"state": state, "error": "access_denied"})
            check(
                f"{platform}: the cookie survives the round trip",
                lambda: back.headers["location"] == f"{site}/login/?error=access_denied",
            )
            stolen = client.get(f"{API}/auth/{platform}/start?mode=signup", headers={"Sec-Fetch-Site": "cross-site"})
            check(f"{platform}: no sign-up from other sites", lambda: "error=forbidden" in stolen.headers["location"])

        for name in platforms:
            check_platform(name)
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1], sys.argv[2]))
