#!/usr/bin/env python3
"""DARPA dashboard backend - read-only, standard library only.

Auth: a session token. On login we redirect to /dashboard?t=<token>; the
frontend passes that token back on /api/data?t=<token>. A cookie is also set
as a convenience but nothing depends on it. Static assets are public.

Environment:
  DASH_USER (default "admin"), DASH_PASS (default "admin")
  DASH_HOST (default "0.0.0.0"), DASH_PORT (default "8080")
  DASH_SESSION_HOURS (default "12")
"""

import hmac
import http.cookies
import json
import os
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DASH_USER = os.environ.get("DASH_USER", "admin")
DASH_PASS = os.environ.get("DASH_PASS", "admin")
HOST = os.environ.get("DASH_HOST", "0.0.0.0")
PORT = int(os.environ.get("DASH_PORT", "8080"))
SESSION_SECONDS = int(float(os.environ.get("DASH_SESSION_HOURS", "12")) * 3600)

COOKIE_NAME = "dash_session"
SESSIONS = {}  # token -> expiry unix seconds (in-memory)

# Public static assets. "/" is handled specially (login gate).
STATIC_ROUTES = {
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/dashboard": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/chart.umd.js": ("chart.umd.js", "application/javascript; charset=utf-8"),
    "/clientco-logo-white.svg": ("clientco-logo-white.svg", "image/svg+xml"),
    "/clientco-logo-red.svg": ("clientco-logo-red.svg", "image/svg+xml"),
    "/clientco-mark-red.png": ("clientco-mark-red.png", "image/png"),
}

LOGIN_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DARPA Dashboard - Sign in</title>
<style>
  body {{ margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center;
         background:#0f1115; color:#e6e8ec;
         font:15px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; }}
  form {{ background:#171a21; border:1px solid #262b36; border-radius:10px; padding:28px 26px;
          width:300px; box-shadow:0 12px 30px rgba(0,0,0,.35); }}
  h1 {{ margin:0 0 18px; font-size:16px; font-weight:600; letter-spacing:.02em; }}
  label {{ display:block; font-size:12px; text-transform:uppercase; letter-spacing:.06em;
           color:#8b93a7; margin:0 0 6px; }}
  input {{ width:100%; box-sizing:border-box; padding:9px 10px; margin:0 0 14px;
           background:#0f1115; border:1px solid #2b3140; border-radius:6px;
           color:#e6e8ec; font-size:14px; }}
  input:focus {{ outline:none; border-color:#3d7dff; }}
  button {{ width:100%; padding:10px; border:0; border-radius:6px; background:#3d7dff;
            color:#fff; font-size:14px; font-weight:600; cursor:pointer; }}
  button:hover {{ background:#2f6ce8; }}
  .err {{ background:#3a1518; border:1px solid #6d2228; color:#ff9aa2; border-radius:6px;
          padding:8px 10px; margin:0 0 14px; font-size:13px; }}
</style>
</head>
<body>
<form method="POST" action="/api/login" autocomplete="on">
  <h1>DARPA Dashboard</h1>
  {error}
  <label for="u">Username</label>
  <input id="u" name="username" type="text" autocomplete="username" autofocus required>
  <label for="p">Password</label>
  <input id="p" name="password" type="password" autocomplete="current-password" required>
  <button type="submit">Sign in</button>
</form>
</body>
</html>
"""


def _prune_sessions():
    now = time.time()
    for tok in [t for t, exp in SESSIONS.items() if exp <= now]:
        SESSIONS.pop(tok, None)


def _check_credentials(username, password):
    user_ok = hmac.compare_digest(username.encode("utf-8", "replace"),
                                  DASH_USER.encode("utf-8", "replace"))
    pass_ok = hmac.compare_digest(password.encode("utf-8", "replace"),
                                  DASH_PASS.encode("utf-8", "replace"))
    return user_ok and pass_ok


def _valid_token(tok):
    if not tok:
        return False
    exp = SESSIONS.get(tok)
    if exp is None:
        return False
    if exp <= time.time():
        SESSIONS.pop(tok, None)
        return False
    return True


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = "DARPA-Dashboard/1.0"
    protocol_version = "HTTP/1.1"

    def _cookie_token(self):
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        jar = http.cookies.SimpleCookie()
        try:
            jar.load(raw)
        except http.cookies.CookieError:
            return None
        morsel = jar.get(COOKIE_NAME)
        return morsel.value if morsel else None

    def _query_token(self):
        return (parse_qs(urlparse(self.path).query).get("t") or [""])[0]

    def _authed(self):
        return _valid_token(self._cookie_token()) or _valid_token(self._query_token())

    def _send(self, code, body, ctype="text/plain; charset=utf-8", extra_headers=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _redirect(self, location, extra_headers=None):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()

    def _login_page(self, error=False, status=200):
        err = '<div class="err">Invalid username or password.</div>' if error else ""
        self._send(status, LOGIN_PAGE.format(error=err),
                   "text/html; charset=utf-8", [("Cache-Control", "no-store")])

    def _serve_static(self, filename, ctype):
        path = os.path.join(BASE_DIR, filename)
        if os.path.basename(path) != filename:
            self._send(404, "Not found")
            return
        try:
            with open(path, "rb") as fh:
                payload = fh.read()
        except FileNotFoundError:
            self._send(404, "%s has not been built yet" % filename)
            return
        except OSError as exc:
            self._send(500, "cannot read %s: %s" % (filename, exc))
            return
        self._send(200, payload, ctype, [("Cache-Control", "no-cache")])

    def _serve_data(self):
        path = os.path.join(BASE_DIR, "data.json")
        try:
            with open(path, "rb") as fh:
                payload = fh.read()
        except FileNotFoundError:
            self._send(503, json.dumps({"error": "data.json not generated yet"}),
                       "application/json", [("Cache-Control", "no-store")])
            return
        except OSError as exc:
            self._send(500, json.dumps({"error": "cannot read data.json: %s" % exc}),
                       "application/json", [("Cache-Control", "no-store")])
            return
        try:
            json.loads(payload.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._send(503, json.dumps({"error": "data.json is not valid JSON"}),
                       "application/json", [("Cache-Control", "no-store")])
            return
        self._send(200, payload, "application/json", [("Cache-Control", "no-store")])

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def do_GET(self):
        path = urlparse(self.path).path
        _prune_sessions()

        # public static assets
        if path in STATIC_ROUTES:
            self._serve_static(*STATIC_ROUTES[path])
            return

        if path == "/":
            if self._authed():
                self._serve_static("index.html", "text/html; charset=utf-8")
            else:
                self._redirect("/api/login")
            return

        if path == "/api/login":
            self._login_page()
            return

        if path == "/logout":
            tok = self._cookie_token()
            if tok:
                SESSIONS.pop(tok, None)
            cookie = ("%s=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax" % COOKIE_NAME)
            self._redirect("/api/login", [("Set-Cookie", cookie)])
            return

        if path == "/api/data":
            if self._authed():
                self._serve_data()
            else:
                self._send(401, json.dumps({"error": "authentication required"}),
                           "application/json", [("Cache-Control", "no-store")])
            return

        self._send(404, "Not found", "text/plain; charset=utf-8")

    def do_POST(self):
        path = urlparse(self.path).path
        _prune_sessions()

        if path != "/api/login":
            self._send(404, "Not found", "text/plain; charset=utf-8")
            return

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length < 0 or length > 65536:
            self._send(413, "Payload too large")
            return
        raw = self.rfile.read(length).decode("utf-8", "replace") if length else ""

        fields = parse_qs(raw, keep_blank_values=True)
        username = (fields.get("username") or [""])[0]
        password = (fields.get("password") or [""])[0]

        if not username and not password:
            try:
                _j = json.loads(raw)
                if isinstance(_j, dict):
                    username = str(_j.get("username") or "")
                    password = str(_j.get("password") or "")
            except Exception:
                pass

        if not _check_credentials(username, password):
            self._login_page(error=True, status=401)
            return

        token = secrets.token_urlsafe(32)
        SESSIONS[token] = time.time() + SESSION_SECONDS
        cookie = ("%s=%s; Path=/; Max-Age=%d; HttpOnly" % (COOKIE_NAME, token, SESSION_SECONDS))
        # Redirect to /dashboard?t=<token>; the token rides in the URL, so the
        # dashboard and its /api/data fetch don't depend on cookie handling.
        self._redirect("/dashboard?t=%s" % token, [("Set-Cookie", cookie)])


def main():
    if DASH_USER == "admin" and DASH_PASS == "admin":
        sys.stderr.write("[warn] Using default credentials admin/admin - set DASH_USER/DASH_PASS.\n")
    httpd = ThreadingHTTPServer((HOST, PORT), DashboardHandler)
    httpd.daemon_threads = True
    sys.stderr.write("DARPA dashboard serving %s on http://%s:%d/\n" % (BASE_DIR, HOST, PORT))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        sys.stderr.write("\nshutting down\n")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
