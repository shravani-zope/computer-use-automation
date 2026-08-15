"""Summit Core MIS — a deliberately hostile stand-in for a legacy servicing console.

Design choices that match the real environment:
- Frameset chrome + work area (no single clean DOM)
- Nested tables, inline styles, no test IDs, no SPA
- Same vendor product, two tenants with different labels
- Runtime exceptions: not-found, permission denied, interstitial, session expiry
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from apps.core_servicing.data import MEMBERS, TENANTS

DEFAULT_PORT = 8765


def _html(body: str, title: str = "Summit Core MIS") -> bytes:
    page = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <title>{title}</title>
  <style>
    body {{ background:#d4d0c8; color:#000; font:11px Tahoma, Verdana, sans-serif; margin:0; }}
    table.layout {{ width:100%; border-collapse:collapse; }}
    td {{ font:11px Tahoma, Verdana, sans-serif; }}
    input, button, select {{ font:11px Tahoma, Verdana, sans-serif; }}
    .hdr {{ background:#003366; color:#fff; font-weight:bold; padding:6px 10px; }}
    .sub {{ background:#8ca0b4; color:#000; padding:3px 10px; }}
    .alert {{ background:#fff3cd; border:1px solid #856404; padding:6px; margin:8px 0; }}
    .deny {{ background:#f8d7da; border:1px solid #721c24; padding:6px; margin:8px 0; }}
    .grid {{ border:1px solid #808080; background:#fff; }}
    .grid td, .grid th {{ border:1px solid #808080; padding:3px 8px; }}
    .grid th {{ background:#ece9d8; }}
    a {{ color:#000080; }}
  </style>
</head>
<body>
{body}
</body>
</html>"""
    return page.encode("utf-8")


def _tenant_from(handler: BaseHTTPRequestHandler) -> str:
    qs = parse_qs(urlparse(handler.path).query)
    if "tenant" in qs:
        value = qs["tenant"][0]
        if value in TENANTS:
            return value
    cookie = handler.headers.get("Cookie", "")
    for part in cookie.split(";"):
        part = part.strip()
        if part.startswith("tenant="):
            value = part.split("=", 1)[1]
            if value in TENANTS:
                return value
    return "lakeside"


def _force_flags(handler: BaseHTTPRequestHandler) -> dict[str, bool]:
    qs = parse_qs(urlparse(handler.path).query)
    cookie = handler.headers.get("Cookie", "")
    def flagged(name: str) -> bool:
        if qs.get(name, [""])[0] in {"1", "true", "yes"}:
            return True
        return f"{name}=1" in cookie.replace(" ", "")
    return {
        "interstitial": flagged("interstitial"),
        "expired": flagged("expired"),
    }


def _set_cookies(handler: BaseHTTPRequestHandler, tenant: str, extra: dict[str, str] | None = None) -> None:
    handler.send_header("Set-Cookie", f"tenant={tenant}; Path=/")
    if extra:
        for k, v in extra.items():
            handler.send_header("Set-Cookie", f"{k}={v}; Path=/")


def _chrome(tenant: str) -> bytes:
    inst = TENANTS[tenant]["institution"]
    body = f"""
    <div class="hdr">Summit Core &mdash; Member Information System</div>
    <div class="sub">{inst} &nbsp;|&nbsp; Operator: DEMO &nbsp;|&nbsp; <a href="/logged-off" target="_top">Log Off</a> &nbsp;|&nbsp; Help</div>
    """
    return _html(body, "Summit Core")


def _interstitial() -> bytes:
    body = """
    <div role="dialog" aria-label="Scheduled maintenance">
      <div class="alert" role="alert">
        Scheduled maintenance window. Some inquiries may be delayed.
        <div style="margin-top:8px">
          <a href="?dismiss=1"><button type="button">Dismiss</button></a>
        </div>
      </div>
    </div>
    """
    return _html(body, "Maintenance")


def _expired() -> bytes:
    body = """
    <div class="deny" role="alert">Your session has expired. Please sign on again.</div>
    <p><a href="/login" target="_top">Return to sign-on</a></p>
    """
    return _html(body, "Session expired")


def _search(tenant: str, member_q: str | None) -> bytes:
    labels = TENANTS[tenant]
    body = f"""
    <table class="layout" cellpadding="8"><tr><td>
      <form action="/work/search" method="get">
        <table>
          <tr>
            <td><label for="member">{labels["member_label"]}</label></td>
            <td><input id="member" type="text" name="member" value="{member_q or ""}" maxlength="12"></td>
            <td><button type="submit">{labels["search_label"]}</button></td>
          </tr>
        </table>
      </form>
    """
    if member_q is not None and member_q != "":
        rec = MEMBERS.get(member_q)
        if rec is None:
            body += """
            <div class="alert" role="alert">No member found for that number.</div>
            """
        else:
            body += f"""
            <table class="grid" aria-label="{labels["results_caption"]}">
              <caption>{labels["results_caption"]}</caption>
              <tr>
                <th>{labels["member_label"]}</th>
                <th>Name</th>
                <th>Status</th>
                <th></th>
              </tr>
              <tr>
                <td>{member_q}</td>
                <td>{rec["name"]}</td>
                <td>{rec["status"]}</td>
                <td><a href="/work/member/{member_q}">{labels["open_label"]}</a></td>
              </tr>
            </table>
            """
    body += "</td></tr></table>"
    return _html(body, "Member search")


def _member(tenant: str, member_id: str) -> bytes:
    rec = MEMBERS.get(member_id)
    if rec is None:
        return _html(
            '<div class="alert" role="alert">No member found for that number.</div>',
            "Member",
        )
    if rec["status"] == "locked":
        return _html(
            '<div class="deny" role="alert">Access denied: this member record is locked. Supervisor permission required.</div>',
            "Access denied",
        )
    rows = "".join(
        f"<tr><td>{a['type']}</td><td>{a['id']}</td><td>{a['balance']}</td></tr>"
        for a in rec["accounts"]
    )
    body = f"""
    <table class="layout" cellpadding="8"><tr><td>
      <h1>Member {member_id}</h1>
      <p>Name: {rec["name"]}</p>
      <table class="grid" aria-label="Accounts">
        <caption>Accounts</caption>
        <tr><th>Type</th><th>Account</th><th>Balance</th></tr>
        {rows}
      </table>
      <p><a href="/work/search">Back to search</a></p>
    </td></tr></table>
    """
    return _html(body, f"Member {member_id}")


def _frameset() -> bytes:
    # Intentionally old: this is the kind of surface that has no "clean DOM".
    page = """<!DOCTYPE html>
<html>
<head><title>Summit Core MIS</title></head>
<frameset rows="52,*" border="1">
  <frame src="/chrome" name="chrome" noresize>
  <frame src="/work/search" name="work">
</frameset>
</html>"""
    return page.encode("utf-8")


def _login() -> bytes:
    body = """
    <table class="layout" cellpadding="12"><tr><td>
      <div class="hdr">Summit Core sign-on</div>
      <p>Demo tenant — credentials are injected by the auth hook, never by the model.</p>
      <form action="/" method="get">
        <table>
          <tr><td><label for="user">Operator ID</label></td>
              <td><input id="user" name="user" type="text"></td></tr>
          <tr><td><label for="password">Password</label></td>
              <td><input id="password" name="password" type="password"></td></tr>
          <tr><td></td><td><button type="submit">Sign on</button></td></tr>
        </table>
      </form>
    </td></tr></table>
    """
    return _html(body, "Sign-on")


def _logged_off() -> bytes:
    return _html('<div class="alert" role="alert">You have been logged off.</div>', "Logged off")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        # Keep demo output quiet; cua evidence logger is the source of truth.
        return

    def _send(
        self,
        body: bytes,
        status: int = 200,
        content_type: str = "text/html; charset=utf-8",
        tenant: str = "lakeside",
        extra_cookies: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        _set_cookies(self, tenant, extra_cookies)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        tenant = _tenant_from(self)
        flags = _force_flags(self)
        extra: dict[str, str] = {}
        if flags["interstitial"] and qs.get("dismiss", [""])[0] != "1":
            extra["interstitial"] = "1"
        if qs.get("dismiss", [""])[0] == "1":
            extra["interstitial"] = "0"
            flags["interstitial"] = False
        if flags["expired"]:
            extra["expired"] = "1"

        if path in {"/health", "/healthz"}:
            payload = json.dumps({"ok": True, "app": "summit_core_mis", "tenant": tenant})
            self._send(payload.encode(), content_type="application/json", tenant=tenant, extra_cookies=extra)
            return

        if path == "/login":
            self._send(_login(), tenant=tenant, extra_cookies=extra)
            return

        if path == "/logged-off":
            self._send(_logged_off(), tenant=tenant, extra_cookies=extra)
            return

        if path in {"/", "/index.html"}:
            self._send(_frameset(), tenant=tenant, extra_cookies=extra)
            return

        if path == "/chrome":
            self._send(_chrome(tenant), tenant=tenant, extra_cookies=extra)
            return

        if flags["expired"] and path.startswith("/work"):
            self._send(_expired(), tenant=tenant, extra_cookies=extra)
            return

        if flags["interstitial"] and path.startswith("/work"):
            self._send(_interstitial(), tenant=tenant, extra_cookies=extra)
            return

        if path == "/work/search":
            member = qs.get("member", [None])[0]
            self._send(_search(tenant, member), tenant=tenant, extra_cookies=extra)
            return

        if path.startswith("/work/member/"):
            member_id = path.rsplit("/", 1)[-1]
            self._send(_member(tenant, member_id), tenant=tenant, extra_cookies=extra)
            return

        self._send(_html("<p>Not found</p>"), status=404, tenant=tenant, extra_cookies=extra)


def serve(host: str = "127.0.0.1", port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer((host, port), Handler)
    return httpd


def main() -> None:
    import argparse
    import os

    parser = argparse.ArgumentParser(description="Summit Core MIS stand-in")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("CUA_APP_PORT", DEFAULT_PORT)))
    args = parser.parse_args()
    httpd = serve(args.host, args.port)
    print(f"Summit Core MIS on http://{args.host}:{args.port}  (tenants: lakeside, riverside)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
