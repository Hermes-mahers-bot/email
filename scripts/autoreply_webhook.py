#!/usr/bin/env python3
"""Signed Resend inbound webhook that sends a threaded auto-reply.

Standard library only. No dependencies, no framework.

What it does, per request:
  1. verifies the Svix signature over the raw body, rejects replays
  2. dedupes on email_id in SQLite
  3. fetches the full message (body + headers) from the Resend Receiving API
  4. applies loop guards: own domain, Auto-Submitted, Precedence, List-Id,
     no-reply senders, existing Re: subject, empty return path, DMARC fail
  5. throttles to one reply per sender per window
  6. sends the reply with In-Reply-To, References, and Auto-Submitted

Usage:
    export RESEND_API_KEY=re_...
    export RESEND_WEBHOOK_SECRET=whsec_...
    ./autoreply_webhook.py --from "Support <support@mail.example.com>" \
        --own-domain example.com --port 8787

Testing without a Resend account:
    ./autoreply_webhook.py --dry-run --api-base http://127.0.0.1:9999 \
        --secret whsec_$(python3 -c 'import base64,os;print(base64.b64encode(os.urandom(24)).decode())')

Exit codes: 0 clean shutdown, 2 missing configuration.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from email.utils import parseaddr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CONFIG: dict = {}

GUARD_LOCAL_PARTS = {
    "no-reply", "noreply", "do-not-reply", "donotreply", "mailer-daemon",
    "postmaster", "bounce", "bounces", "abuse",
}
GUARD_HEADERS = ("auto-submitted", "list-id", "x-auto-response-suppress")
GUARD_PRECEDENCE = {"bulk", "list", "junk"}


# ---------------------------------------------------------------- helpers

def hdr(headers: dict, name: str) -> str:
    """Case-insensitive header lookup on a normalized dict."""
    return (headers.get(name.lower()) or "").strip()


def normalize_headers(raw) -> dict:
    """Resend returns headers as an object; tolerate a list of {name,value} too."""
    out: dict[str, str] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            out[str(k).lower()] = str(v)
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and "name" in item:
                out[str(item["name"]).lower()] = str(item.get("value", ""))
    return out


def verify_signature(secret: str, svix_id: str, svix_ts: str, signature: str, body: bytes) -> bool:
    if not (secret and svix_id and svix_ts and signature):
        return False
    key_b64 = secret.split("_", 1)[1] if secret.startswith("whsec_") else secret
    try:
        key = base64.b64decode(key_b64)
    except Exception:  # noqa: BLE001
        return False
    signed = f"{svix_id}.{svix_ts}.".encode() + body
    expected = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
    for part in signature.split():
        candidate = part.split(",", 1)[1] if "," in part else part
        if hmac.compare_digest(expected, candidate):
            return True
    return False


def api_request(method: str, path: str, payload: dict | None = None) -> dict:
    url = CONFIG["api_base"].rstrip("/") + path
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {CONFIG['api_key']}")
    if data:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read()
    return json.loads(raw or b"{}")


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(CONFIG["db"], timeout=10)
    conn.execute("CREATE TABLE IF NOT EXISTS handled (email_id TEXT PRIMARY KEY, sender TEXT, at TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS replies (sender TEXT PRIMARY KEY, at REAL)")
    return conn


def already_handled(conn: sqlite3.Connection, email_id: str) -> bool:
    try:
        conn.execute("INSERT INTO handled (email_id, sender, at) VALUES (?,?,?)",
                     (email_id, "", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))
        conn.commit()
        return False
    except sqlite3.IntegrityError:
        return True


def sender_throttled(conn: sqlite3.Connection, sender: str) -> bool:
    row = conn.execute("SELECT at FROM replies WHERE sender=?", (sender,)).fetchone()
    if not row:
        return False
    return (time.time() - float(row[0])) < CONFIG["window_hours"] * 3600


def record_reply(conn: sqlite3.Connection, sender: str) -> None:
    conn.execute(
        "INSERT INTO replies (sender, at) VALUES (?,?) "
        "ON CONFLICT(sender) DO UPDATE SET at=excluded.at",
        (sender, time.time()),
    )
    conn.commit()


def decide(event: dict, content: dict) -> tuple[bool, str]:
    """Return (should_reply, reason)."""
    data = event.get("data", {})
    sender_name, sender_addr = parseaddr(str(data.get("from", "")))
    sender_addr = sender_addr.lower()
    local, _, domain = sender_addr.partition("@")

    if not sender_addr or "@" not in sender_addr:
        return False, "no valid sender"
    if domain in CONFIG["own_domains"]:
        return False, "sender is on our own domain"
    if sender_addr in {parseaddr(CONFIG["from_addr"])[1].lower(), ""}:
        return False, "sender is the reply address"
    if local in GUARD_LOCAL_PARTS or local.startswith(("no-reply", "noreply", "do-not-reply", "bounce")):
        return False, f"automated sender local part: {local}"
    if str(data.get("subject", "")).strip().lower().startswith(("re:", "automatic reply", "out of office")):
        return False, "subject already looks like a reply"

    headers = normalize_headers(content.get("headers"))
    for name in GUARD_HEADERS:
        if hdr(headers, name):
            return False, f"header present: {name}"
    if hdr(headers, "precedence").lower() in GUARD_PRECEDENCE:
        return False, "precedence is bulk/list/junk"
    if "return-path" in headers and hdr(headers, "return-path") in ("", "<>"):
        return False, "null return path (bounce)"

    auth = content.get("authentication") or {}
    if str(auth.get("dmarc", "")).lower() == "fail":
        return False, "dmarc fail"

    if not content.get("message_id") and not data.get("message_id"):
        return False, "no message_id to thread against"

    recipients = {a.lower() for a in (data.get("to") or []) + (data.get("received_for") or [])}
    if CONFIG["addresses"] and not (recipients & CONFIG["addresses"]):
        return False, f"not addressed to us: {sorted(recipients)}"

    return True, "ok"


def build_reply(event: dict, content: dict) -> dict:
    data = event["data"]
    _, sender_addr = parseaddr(str(data.get("from", "")))
    subject = str(data.get("subject", "")).strip() or "your message"
    message_id = content.get("message_id") or data.get("message_id")
    references = hdr(normalize_headers(content.get("headers")), "references")
    refs = (references + " " + message_id).strip() if references else message_id

    payload = {
        "from": CONFIG["from_addr"],
        "to": [sender_addr],
        "subject": f"Re: {subject}",
        "html": CONFIG["reply_html"],
        "text": CONFIG["reply_text"],
        "headers": {
            "In-Reply-To": message_id,
            "References": refs,
            "Auto-Submitted": "auto-replied",
        },
    }
    return payload


def process(event: dict) -> tuple[int, str]:
    data = event.get("data", {})
    email_id = str(data.get("email_id", "")).strip()
    if not email_id:
        return 200, "ignored: no email_id"

    conn = db()
    try:
        if already_handled(conn, email_id):
            return 200, "duplicate ignored"

        try:
            content = api_request("GET", f"/emails/receiving/{email_id}")
        except Exception as exc:  # noqa: BLE001
            conn.execute("DELETE FROM handled WHERE email_id=?", (email_id,))
            conn.commit()
            return 500, f"content fetch failed: {exc}"

        ok, reason = decide(event, content)
        if not ok:
            return 200, f"skipped: {reason}"

        _, sender_addr = parseaddr(str(data.get("from", "")))
        sender_addr = sender_addr.lower()
        if sender_throttled(conn, sender_addr):
            return 200, f"skipped: replied to {sender_addr} within {CONFIG['window_hours']}h"

        reply = build_reply(event, content)
        if CONFIG["dry_run"]:
            print("[dry-run] would send " + json.dumps(reply), flush=True)
        else:
            result = api_request("POST", "/emails", reply)
            print(f"[sent] {result.get('id')} to {sender_addr}", flush=True)

        record_reply(conn, sender_addr)
        return 200, "replied"
    finally:
        conn.close()


# ---------------------------------------------------------------- server

class Handler(BaseHTTPRequestHandler):
    server_version = "autoreply/1.0"

    def _json(self, code: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:  # noqa: N802
        if self.path.rstrip("/") not in ("", "/webhook", "/hook"):
            self._json(404, {"error": "not found"})
            return

        body = self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))
        svix_id = self.headers.get("svix-id", "")
        svix_ts = self.headers.get("svix-timestamp", "")
        svix_sig = self.headers.get("svix-signature", "")

        try:
            age = abs(time.time() - int(svix_ts))
        except ValueError:
            age = 10**9
        if age > CONFIG["tolerance"]:
            self._json(400, {"error": "stale or missing timestamp"})
            return

        if not verify_signature(CONFIG["secret"], svix_id, svix_ts, svix_sig, body):
            self._json(400, {"error": "invalid signature"})
            return

        try:
            event = json.loads(body)
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid json"})
            return

        if event.get("type") != "email.received":
            self._json(200, {"ok": True, "ignored": event.get("type")})
            return

        code, note = process(event)
        print(f"[event] {note}", flush=True)
        self._json(code, {"ok": code == 200, "note": note})

    def log_message(self, fmt: str, *args) -> None:
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Resend inbound auto-reply webhook")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--from", dest="from_addr", default=os.environ.get("REPLY_FROM", ""),
                        help='reply sender, for example "Support <support@mail.example.com>"')
    parser.add_argument("--own-domain", action="append", default=[],
                        help="domain to never reply to, repeatable")
    parser.add_argument("--address", action="append", default=[],
                        help="only reply when the message was addressed to one of these, repeatable")
    parser.add_argument("--secret", default=os.environ.get("RESEND_WEBHOOK_SECRET", ""))
    parser.add_argument("--api-key", default=os.environ.get("RESEND_API_KEY", ""))
    parser.add_argument("--api-base", default=os.environ.get("RESEND_API_BASE", "https://api.resend.com"))
    parser.add_argument("--db", default="autoreply.sqlite3")
    parser.add_argument("--window-hours", type=float, default=24.0)
    parser.add_argument("--tolerance", type=int, default=300, help="max webhook timestamp age in seconds")
    parser.add_argument("--reply-text", default="Thanks for your message. This is an automated reply, a human will follow up if needed.")
    parser.add_argument("--reply-html", default="<p>Thanks for your message.</p><p>This is an automated reply, a human will follow up if needed.</p>")
    parser.add_argument("--dry-run", action="store_true", help="log the reply instead of sending it")
    args = parser.parse_args()

    if not args.secret:
        print("missing --secret or RESEND_WEBHOOK_SECRET", file=sys.stderr)
        return 2
    if not args.from_addr:
        print("missing --from or REPLY_FROM", file=sys.stderr)
        return 2
    if not args.dry_run and not args.api_key:
        print("missing --api-key or RESEND_API_KEY", file=sys.stderr)
        return 2

    own = {d.strip().lower() for d in args.own_domain if d.strip()}
    own |= {parseaddr(args.from_addr)[1].split("@")[-1].lower()}

    CONFIG.update(
        api_base=args.api_base,
        api_key=args.api_key or "dry-run",
        secret=args.secret,
        from_addr=args.from_addr,
        own_domains=own,
        addresses={a.strip().lower() for a in args.address if a.strip()},
        db=str(Path(args.db)),
        window_hours=args.window_hours,
        tolerance=args.tolerance,
        dry_run=args.dry_run,
        reply_text=args.reply_text,
        reply_html=args.reply_html,
    )

    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"listening on http://{args.host}:{args.port}/webhook dry_run={args.dry_run}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
