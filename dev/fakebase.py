"""A small local stand-in for Supabase, for development and end-to-end tests only.

It speaks enough of the Supabase Auth (GoTrue) and PostgREST RPC protocols for the real
supabase-js client in the page to work against the real migration in local Postgres:

  /auth/v1/signup, /token (password, refresh_token), /logout, /user (GET, PUT), /recover, /verify
  /rest/v1/rpc/<function>     runs public.<function> as anon or authenticated with JWT claims, under RLS
  /dev/mail                   emails that Supabase would have sent (confirm / reset links)
  everything else             static files from web/dist

Never deploy this. In production the page talks to your Supabase project.

  python dev/fakebase.py            # http://127.0.0.1:54321
"""

import json
import os
import re
import secrets
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import jwt
import psycopg
from psycopg.rows import dict_row
from psycopg.types.datetime import TimestamptzLoader

ROOT = Path(__file__).resolve().parent.parent
PORT = int(os.environ.get("PORT", "54321"))
DSN = os.environ.get("TG_DSN", "host=127.0.0.1 port=54329 user=postgres dbname=turngap")
SECRET = os.environ.get("JWT_SECRET", "local-dev-secret-not-for-production-0123456789")
CONFIRM = os.environ.get("CONFIRM", "1") == "1"
STATIC = Path(os.environ.get("STATIC", ROOT / "web" / "dist"))
TTL = int(os.environ.get("TOKEN_TTL", "3600"))
BASE = os.environ.get("PUBLIC_URL", f"http://127.0.0.1:{PORT}")

ANON_KEY = jwt.encode({"role": "anon", "iss": "fakebase", "iat": 1700000000}, SECRET, algorithm="HS256")
MAIL: list[dict] = []
mail_lock = threading.Lock()
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class InfTimestamptzLoader(TimestamptzLoader):
    """Supabase stores a ban as banned_until = 'infinity'; Python datetimes can't hold that."""

    def load(self, data):
        if bytes(data) == b"infinity":
            return datetime.max.replace(tzinfo=timezone.utc)
        if bytes(data) == b"-infinity":
            return datetime.min.replace(tzinfo=timezone.utc)
        return super().load(data)


def db():
    conn = psycopg.connect(DSN, autocommit=True, row_factory=dict_row)
    conn.adapters.register_loader("timestamptz", InfTimestamptzLoader)
    return conn


def iso(t):
    return t.isoformat().replace("+00:00", "Z") if t else None


def user_json(u):
    return {
        "id": str(u["id"]), "aud": "authenticated", "role": "authenticated", "email": u["email"],
        "email_confirmed_at": iso(u["email_confirmed_at"]), "confirmed_at": iso(u["email_confirmed_at"]),
        "last_sign_in_at": iso(u["last_sign_in_at"]), "app_metadata": u["raw_app_meta_data"] or {},
        "user_metadata": u["raw_user_meta_data"] or {}, "identities": [], "created_at": iso(u["created_at"]),
        "updated_at": iso(u["updated_at"]),
    }


def session_for(conn, u):
    now = int(time.time())
    access = jwt.encode({"sub": str(u["id"]), "role": "authenticated", "aud": "authenticated", "email": u["email"],
                         "iat": now, "exp": now + TTL, "session_id": str(uuid.uuid4())}, SECRET, algorithm="HS256")
    refresh = secrets.token_urlsafe(24)
    conn.execute("insert into auth.refresh_tokens (token, user_id) values (%s, %s)", (refresh, u["id"]))
    return {"access_token": access, "token_type": "bearer", "expires_in": TTL, "expires_at": now + TTL,
            "refresh_token": refresh, "user": user_json(u)}


def banned(u):
    return u["banned_until"] is not None and u["banned_until"] > datetime.now(timezone.utc)


def send_mail(to, kind, link):
    with mail_lock:
        MAIL.append({"to": to, "type": kind, "link": link, "at": time.time()})
    print(f"[mail] {kind} for {to}: {link}", flush=True)


class Fail(Exception):
    def __init__(self, status, body):
        self.status, self.body = status, body


def auth_err(status, code, msg):
    return Fail(status, {"code": status, "error_code": code, "msg": msg})


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(STATIC), **kw)

    def log_message(self, fmt, *args):
        if os.environ.get("QUIET") != "1":
            sys.stderr.write("[http] " + fmt % args + "\n")

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "authorization, apikey, content-type, x-client-info, x-supabase-api-version, prefer, accept-profile, content-profile")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(204); self.end_headers()

    # ---------------------------------------------------------------- plumbing
    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        return json.loads(raw) if raw else {}

    def reply(self, status, obj=None, headers=None):
        data = b"" if obj is None else json.dumps(obj, default=str).encode()
        self.send_response(status)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        if obj is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def bearer_claims(self):
        h = self.headers.get("Authorization", "")
        token = h[7:] if h.lower().startswith("bearer ") else self.headers.get("apikey", "")
        try:
            return jwt.decode(token, SECRET, algorithms=["HS256"], options={"verify_aud": False})
        except jwt.PyJWTError:
            raise Fail(401, {"code": "PGRST301", "message": "JWT invalid or expired", "msg": "invalid JWT"})

    def user_from_token(self, conn):
        claims = self.bearer_claims()
        if claims.get("role") != "authenticated":
            raise auth_err(401, "no_authorization", "This endpoint requires a Bearer token")
        u = conn.execute("select * from auth.users where id = %s", (claims["sub"],)).fetchone()
        if not u:
            raise auth_err(403, "user_not_found", "User from sub claim in JWT does not exist")
        return u

    def route(self, method):
        url = urlparse(self.path)
        qs = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if url.path.startswith("/auth/v1/"):
                return self.auth(method, url.path[len("/auth/v1/"):], qs)
            if url.path.startswith("/rest/v1/rpc/") and method == "POST":
                return self.rpc(url.path[len("/rest/v1/rpc/"):])
            if url.path == "/dev/mail":
                with mail_lock:
                    return self.reply(200, MAIL)
            if url.path == "/dev/config.json":
                return self.reply(200, {"supabaseUrl": BASE, "supabaseAnonKey": ANON_KEY})
            if method == "GET":
                return super().do_GET()
            return self.reply(404, {"message": "not found"})
        except Fail as f:
            return self.reply(f.status, f.body)

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_PUT(self):
        self.route("PUT")

    # ---------------------------------------------------------------- auth
    def auth(self, method, path, qs):
        with db() as conn:
            if path == "settings":
                return self.reply(200, {"external": {"email": True}, "mailer_autoconfirm": not CONFIRM})

            if path == "signup" and method == "POST":
                b = self.body()
                email, pw = (b.get("email") or "").strip().lower(), b.get("password") or ""
                if not EMAIL_RE.match(email):
                    raise auth_err(400, "validation_failed", "Unable to validate email address: invalid format")
                if len(pw) < 6:
                    raise auth_err(422, "weak_password", "Password should be at least 6 characters.")
                if conn.execute("select 1 from auth.users where lower(email) = %s", (email,)).fetchone():
                    raise auth_err(422, "user_already_exists", "User already registered")
                token = secrets.token_urlsafe(18)
                u = conn.execute(
                    "insert into auth.users (email, encrypted_password, email_confirmed_at, confirmation_token) "
                    "values (%s, crypt(%s, gen_salt('bf', 6)), %s, %s) returning *",
                    (email, pw, None if CONFIRM else "now()", token if CONFIRM else None)).fetchone()
                if not CONFIRM:
                    return self.reply(200, session_for(conn, u))
                redirect = qs.get("redirect_to", BASE + "/")
                send_mail(email, "signup", f"{BASE}/auth/v1/verify?token={token}&type=signup&redirect_to={quote(redirect, safe='')}")
                return self.reply(200, user_json(u))

            if path == "token" and method == "POST":
                b = self.body()
                if qs.get("grant_type") == "password":
                    u = conn.execute("select * from auth.users where lower(email) = %s and encrypted_password = crypt(%s, encrypted_password)",
                                     ((b.get("email") or "").strip().lower(), b.get("password") or "")).fetchone()
                    if not u:
                        raise auth_err(400, "invalid_credentials", "Invalid login credentials")
                    if u["email_confirmed_at"] is None:
                        raise auth_err(400, "email_not_confirmed", "Email not confirmed")
                    if banned(u):
                        raise auth_err(400, "user_banned", "User is banned")
                    u = conn.execute("update auth.users set last_sign_in_at = now() where id = %s returning *", (u["id"],)).fetchone()
                    return self.reply(200, session_for(conn, u))
                if qs.get("grant_type") == "refresh_token":
                    row = conn.execute("update auth.refresh_tokens set revoked = true where token = %s and not revoked returning user_id",
                                       (b.get("refresh_token"),)).fetchone()
                    if not row:
                        raise auth_err(400, "refresh_token_not_found", "Invalid Refresh Token: Refresh Token Not Found")
                    u = conn.execute("select * from auth.users where id = %s", (row["user_id"],)).fetchone()
                    if not u or banned(u):
                        raise auth_err(400, "user_banned", "User is banned")
                    return self.reply(200, session_for(conn, u))
                raise auth_err(400, "unsupported_grant_type", "unsupported_grant_type")

            if path == "logout" and method == "POST":
                try:
                    u = self.user_from_token(conn)
                    conn.execute("update auth.refresh_tokens set revoked = true where user_id = %s", (u["id"],))
                except Fail:
                    pass
                return self.reply(204)

            if path == "user" and method == "GET":
                u = self.user_from_token(conn)
                if banned(u):
                    raise auth_err(403, "user_banned", "User is banned")
                return self.reply(200, user_json(u))

            if path == "user" and method == "PUT":
                u = self.user_from_token(conn)
                b = self.body()
                if "password" in b:
                    if len(b["password"] or "") < 6:
                        raise auth_err(422, "weak_password", "Password should be at least 6 characters.")
                    u = conn.execute("update auth.users set encrypted_password = crypt(%s, gen_salt('bf', 6)), updated_at = now() where id = %s returning *",
                                     (b["password"], u["id"])).fetchone()
                return self.reply(200, user_json(u))

            if path == "recover" and method == "POST":
                email = (self.body().get("email") or "").strip().lower()
                token = secrets.token_urlsafe(18)
                u = conn.execute("update auth.users set recovery_token = %s where lower(email) = %s returning *", (token, email)).fetchone()
                if u:
                    redirect = qs.get("redirect_to", BASE + "/")
                    send_mail(email, "recovery", f"{BASE}/auth/v1/verify?token={token}&type=recovery&redirect_to={quote(redirect, safe='')}")
                return self.reply(200, {})

            if path == "verify" and method == "GET":
                kind, token = qs.get("type"), qs.get("token")
                col = {"signup": "confirmation_token", "recovery": "recovery_token"}.get(kind)
                redirect = qs.get("redirect_to", BASE + "/")
                u = col and conn.execute(
                    f"update auth.users set {col} = null, email_confirmed_at = coalesce(email_confirmed_at, now()), last_sign_in_at = now() "
                    f"where {col} = %s returning *", (token,)).fetchone()
                if not u:
                    loc = f"{redirect}#error=access_denied&error_code=otp_expired&error_description=Email+link+is+invalid+or+has+expired"
                else:
                    s = session_for(conn, u)
                    loc = (f"{redirect}#access_token={s['access_token']}&expires_at={s['expires_at']}&expires_in={s['expires_in']}"
                           f"&refresh_token={s['refresh_token']}&token_type=bearer&type={kind}")
                self.send_response(303); self.send_header("Location", loc); self.send_header("Content-Length", "0"); self.end_headers()
                return
        raise auth_err(404, "not_found", "Not found")

    # ---------------------------------------------------------------- rpc
    def rpc(self, fn):
        if not re.fullmatch(r"[a-z_][a-z0-9_]*", fn):
            raise Fail(404, {"code": "PGRST202", "message": "Could not find the function"})
        claims = self.bearer_claims()
        role = claims.get("role")
        if role not in ("anon", "authenticated"):
            raise Fail(401, {"code": "PGRST301", "message": "Unknown role"})
        args = self.body()
        with db() as conn:
            sig = conn.execute(
                "select p.proargnames as names, array(select format_type(t, null) from unnest(p.proargtypes) t) as types "
                "from pg_proc p where p.pronamespace = 'public'::regnamespace and p.proname = %s", (fn,)).fetchone()
            if not sig:
                raise Fail(404, {"code": "PGRST202", "message": f"Could not find the function public.{fn}"})
            names, types = sig["names"] or [], sig["types"] or []
            parts, values = [], []
            for name, typ in zip(names, types):
                if name in args:
                    v = args[name]
                    parts.append(f"{name} => %s::{typ}")
                    values.append(json.dumps(v) if typ in ("jsonb", "json") else v)
            unknown = set(args) - set(names)
            if unknown:
                raise Fail(404, {"code": "PGRST202", "message": f"Could not find the function public.{fn}({', '.join(sorted(args))})"})
            try:
                with conn.transaction():
                    conn.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(claims),))
                    conn.execute(f"set local role {role}")
                    row = conn.execute(f"select public.{fn}({', '.join(parts)}) as r", values).fetchone()
            except psycopg.Error as e:
                code = e.sqlstate or "XX000"
                status = {"42501": 401 if role == "anon" else 403, "P0002": 404, "22023": 400, "23514": 400, "53400": 429, "P0001": 400}.get(code, 500)
                diag = e.diag
                raise Fail(status, {"code": code, "message": diag.message_primary or str(e), "details": diag.message_detail, "hint": diag.message_hint})
            r = row["r"]
            if r is None and conn.execute("select prorettype = 'void'::regtype as v from pg_proc where proname = %s and pronamespace = 'public'::regnamespace", (fn,)).fetchone()["v"]:
                return self.reply(204)
            return self.reply(200, r)


def main():
    print(f"fakebase on {BASE}  (anon key in /dev/config.json, mail in /dev/mail, confirm emails: {CONFIRM})", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
