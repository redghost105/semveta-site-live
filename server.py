#!/usr/bin/env python3
"""
Semveta Wellness booking server.

Serves the static site and accepts booking requests at POST /api/book.
Every request is written to bookings.jsonl, emailed to BOOK_TO (Gmail SMTP),
and pushed to a Telegram chat. No third-party services, no database, stdlib only.

    python3 server.py               # serve on PORT (default 4322)
    python3 server.py --whoami      # find the Telegram chat id for the bot
    python3 server.py --test        # send a test message to email + Telegram

Environment (put these in .env, loaded by run.sh):
    TG_BOT_TOKEN   from @BotFather
    TG_CHAT_ID     your numeric chat id
    SMTP_USER      the Gmail address that sends (semvetawellness@gmail.com)
    SMTP_PASS      a 16-character Gmail app password, not the account password
    BOOK_TO        where bookings land (default semvetawellness@gmail.com)
    PORT           default 4322
"""

import datetime
import hashlib
import hmac
import json
import os
import re
import smtplib
import sys
import threading
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage
from email.utils import formataddr, formatdate
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import aeo

ROOT = Path(__file__).resolve().parent
BOOKINGS = ROOT / "bookings.jsonl"
ENV_PATH = ROOT / ".env"

def load_env(path):
    """Read simple KEY=value lines so the server works however it is started."""
    try:
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip()
            # a value pasted from a dashboard often arrives as KEY="..." with quotes,
            # or as the entire KEY="..." line pasted into the value box
            for _ in range(2):
                if value.startswith(key + "="):
                    value = value[len(key) + 1:].strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1].strip()
            os.environ.setdefault(key, value)
    except FileNotFoundError:
        pass


load_env(ROOT / ".env")

TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()
TG_CHAT_ID = os.environ.get("TG_CHAT_ID", "").strip()
SMTP_USER = os.environ.get("SMTP_USER", "").strip()
SMTP_PASS = os.environ.get("SMTP_PASS", "").strip().replace(" ", "")
BOOK_TO = os.environ.get("BOOK_TO", "semvetawellness@gmail.com").strip()
PORT = int(os.environ.get("PORT", "4322"))
ADMIN_KEY = os.environ.get("ADMIN_KEY", "").strip()
STRIPE_SECRET = os.environ.get("STRIPE_SECRET", "").strip()
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "").strip()
BASE_URL = os.environ.get("BASE_URL", "https://semvetawellness.com").rstrip("/")
UPSTASH_URL = os.environ.get("UPSTASH_REDIS_REST_URL", "").strip()
UPSTASH_TOKEN = os.environ.get("UPSTASH_REDIS_REST_TOKEN", "").strip()
BOOK_KEY = os.environ.get("BOOK_KEY", "semveta:bookings").strip()
# Where /review sends a client. Set once the Google Business Profile exists: Render env var
# GOOGLE_REVIEW_URL, the "Ask for reviews" link from the profile. Until then it falls back home.
GOOGLE_REVIEW_URL = os.environ.get("GOOGLE_REVIEW_URL", "").strip()
RESEND_KEY = os.environ.get("RESEND_API_KEY", "").strip()
MAIL_FROM = os.environ.get("MAIL_FROM", "Semveta Wellness <bookings@semvetawellness.com>").strip()
HOLD_MINUTES = 30

# The sessions the site sells. The server owns duration, place and price so a
# booking can never be written with values the browser made up.
SERVICES = {
    "eh":       {"name": "Energy Healing",                   "place": "studio", "dur": 60},
    "mat":      {"name": "Energy Healing on the Mat",        "place": "studio", "dur": 60},
    "snd30":    {"name": "Sound Bowl + Energy Healing",      "place": "studio", "dur": 30},
    "landeh":   {"name": "Guided Energy Healing Meditation", "place": "land",   "dur": 60},
    "landsnd":  {"name": "Sound Bowl + Guided Meditation",   "place": "land",   "dur": 120},
    "online":   {"name": "Distance Energy Healing",          "place": "online", "dur": 60},
}

PLACE_LABEL = {"studio": "Studio", "land": "On the land", "online": "Online"}

# Minutes kept clear after a session so a land booking is never followed
# immediately by another one that needs the same drive and setup.
BUFFER = {"studio": 0, "land": 60, "online": 0}

BOOK_LOCK = threading.Lock()

DOW = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS = ["January", "February", "March", "April", "May", "June",
          "July", "August", "September", "October", "November", "December"]

BLOCKED = {"/server.py", "/bookings.jsonl", "/.env", "/run.sh", "/SETUP.md", "/PRICING.md"}

# ------------------------------------------------------------- agent experience
# Recognised AI crawlers and assistants get a simplified, machine-first version of
# the home page at the same URL. Humans get the designed site. The facts are
# identical, so this is a formatting difference, not cloaking.
AI_AGENTS = (
    "gptbot", "oai-searchbot", "chatgpt-user", "claudebot", "claude-user",
    "claude-searchbot", "anthropic-ai", "perplexitybot", "perplexity-user",
    "google-extended", "applebot-extended", "meta-externalagent", "facebookexternalhit",
    "amazonbot", "bytespider", "ccbot", "cohere-ai", "youbot", "diffbot",
    "timpibot", "omgilibot", "grokbot", "mistralai", "duckassistbot",
)
AGENT_TALLY_KEY = "semveta:agenthits" + (":dev" if BOOK_KEY.endswith(":dev") else "")


def agent_name(ua):
    """The matching agent token for a User-Agent, or None for a human browser."""
    low = (ua or "").lower()
    if not low:
        return None
    for token in AI_AGENTS:
        if token in low:
            return token
    return None


def tally_agent(who):
    """Count one agent fetch in Redis, off the request thread."""
    def work():
        try:
            redis_call("HINCRBY", AGENT_TALLY_KEY, who, "1")
            redis_call("HINCRBY", AGENT_TALLY_KEY, "_total", "1")
        except Exception:  # noqa: BLE001
            pass
    try:
        threading.Thread(target=work, daemon=True).start()
    except Exception:  # noqa: BLE001
        pass
BLOCKED_PREFIX = ("/_qa", "/.env", "/bookings")


def log(msg):
    print(time.strftime("[%Y-%m-%d %H:%M:%S]"), msg, flush=True)


# ---------------------------------------------------------------- channels

def telegram(text):
    """Send a message to the configured chat. Returns True on success."""
    if not (TG_BOT_TOKEN and TG_CHAT_ID):
        log("telegram: not configured, skipped")
        return False
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    data = urllib.parse.urlencode({
        "chat_id": TG_CHAT_ID,
        "text": text,
        "disable_web_page_preview": "true",
    }).encode()
    try:
        with urllib.request.urlopen(url, data=data, timeout=15) as r:
            body = json.loads(r.read().decode())
        if body.get("ok"):
            log("telegram: sent")
            return True
        log(f"telegram: rejected {body}")
    except Exception as e:  # noqa: BLE001
        log(f"telegram: failed {e}")
    return False


def send_mail(to, subject, body, reply_to=""):
    """Send one message. Resend over HTTPS when configured, Gmail SMTP otherwise."""
    if RESEND_KEY:
        payload = {"from": MAIL_FROM, "to": [to], "subject": subject, "text": body}
        if reply_to:
            payload["reply_to"] = reply_to
        req = urllib.request.Request(
            "https://api.resend.com/emails",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": "Bearer " + RESEND_KEY,
                     "Content-Type": "application/json",
                     # Cloudflare in front of api.resend.com 403s a bare urllib UA (error 1010)
                     "User-Agent": "SemvetaBooking/1.0 (+https://semvetawellness.com)"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                if 200 <= r.status < 300:
                    log("email: sent via resend")
                    return True
                log(f"email: resend returned {r.status}")
                return False
        except Exception as e:  # noqa: BLE001
            log(f"email: resend failed {e}")
            return False
    if not (SMTP_USER and SMTP_PASS):
        log("email: not configured, skipped")
        return False
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr(("Semveta Wellness", SMTP_USER))
    msg["To"] = to
    msg["Date"] = formatdate(localtime=True)
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(body)
    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=10) as s:
            s.starttls()
            s.login(SMTP_USER, SMTP_PASS)
            s.send_message(msg)
        log("email: sent")
        return True
    except Exception as e:  # noqa: BLE001
        log(f"email: failed {e}")
    return False


def email(subject, body, reply_to=""):
    """Send the booking notice to the business inbox."""
    return send_mail(BOOK_TO, subject, body, reply_to=reply_to)


def quote(sid, people):
    """Server-side price, in dollars, for a session and party size."""
    if sid == "mat":
        return 222
    if sid == "online":
        return 111
    if sid == "landsnd":
        return 222 if people <= 2 else 111 * people
    if sid == "landeh":
        return 222 * people
    if sid in ("eh", "snd30"):
        return 111 * people
    return 0


def when_text(date, start):
    """'Saturday, December 12 at 10:00 AM' from a wall clock date and minutes."""
    y, m, d = (int(x) for x in date.split("-"))
    day = datetime.date(y, m, d)
    h, mm = divmod(start, 60)
    ampm = "PM" if h >= 12 else "AM"
    hour = h % 12 or 12
    return f"{DOW[day.weekday()]}, {MONTHS[m - 1]} {d} at {hour}:{mm:02d} {ampm}"


def redis_call(*parts):
    """One REST command against Upstash. Raises on any failure."""
    req = urllib.request.Request(
        UPSTASH_URL,
        data=json.dumps(list(parts)).encode("utf-8"),
        headers={"Authorization": "Bearer " + UPSTASH_TOKEN,
                 "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        body = json.loads(r.read().decode())
    if "error" in body:
        raise RuntimeError(body["error"])
    return body.get("result")


def store_ready():
    return bool(UPSTASH_URL and UPSTASH_TOKEN)


def read_file_records():
    out = []
    try:
        with BOOKINGS.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except Exception:  # noqa: BLE001
                    continue
    except FileNotFoundError:
        pass
    return out


def store_read():
    """The booking ledger. Redis when configured, the local file otherwise."""
    if store_ready():
        try:
            raw = redis_call("GET", BOOK_KEY)
            if raw:
                data = json.loads(raw)
                if isinstance(data, list):
                    return data
            # First run against an empty key: seed from whatever the file holds.
            seed = read_file_records()
            if seed:
                store_write(seed)
            return seed
        except Exception as e:  # noqa: BLE001
            log(f"redis: read failed, using file ({e})")
    return read_file_records()


def store_write(records):
    """Persist the whole ledger. Returns True when Redis holds it."""
    if store_ready():
        try:
            redis_call("SET", BOOK_KEY, json.dumps(records, ensure_ascii=False))
            return True
        except Exception as e:  # noqa: BLE001
            log(f"redis: write failed, falling back to file ({e})")
    try:
        with BOOKINGS.open("w", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as e:  # noqa: BLE001
        log(f"store: file write failed ({e})")
    return False


def append_record(rec):
    records = store_read()
    records.append(rec)
    return store_write(records)


def read_bookings():
    return [r for r in store_read()
            if r.get("date") and isinstance(r.get("start"), int)]


def read_raw():
    """Every record, including holds and legacy rows."""
    return store_read()


def booked_intervals():
    """(date, start, end, place) for every stored booking."""
    out = []
    now = time.time()
    for rec in read_bookings():
        if rec.get("status") == "cancelled":
            continue
        if rec.get("status") == "pending" and float(rec.get("expires") or 0) < now:
            continue
        svc = SERVICES.get(rec.get("serviceId"), {})
        dur = int(rec.get("dur") or svc.get("dur") or 60)
        start = int(rec["start"])
        out.append((rec["date"], start, start + dur, rec.get("placeKey") or svc.get("place") or "studio"))
    return out


def clash(date, start, dur, place):
    """True when a requested window collides with a booking already on the books."""
    end = start + dur
    for bdate, bstart, bend, bplace in booked_intervals():
        if bdate != date:
            continue
        pad = max(BUFFER.get(place, 0), BUFFER.get(bplace, 0))
        if start < bend + pad and bstart < end + pad:
            return True
    return False


def compose(p):
    return "\n".join([
        "NEW BOOKING REQUEST",
        "",
        f"Session:  {p['service']}",
        f"Where:    {p['place']}" + (f" ({p['trail']})" if p.get("trail") else ""),
        f"When:     {p['when']} (MST)",
        f"Price:    {p['price']}",
        "",
        f"Name:     {p['name']}",
        f"Email:    {p['email']}",
        f"Phone:    {p.get('phone') or 'not given'}",
        f"People:   {p.get('people') or '1'}",
        f"Reach by: {p.get('pref') or 'Email'}", 
        "",
        "Notes:",
        p.get("note") or "(none)",
        "",
        f"Received: {p.get('sentAt', '')}",
    ])


# ---------------------------------------------------------------- stripe

def stripe_post(path, params):
    body = urllib.parse.urlencode(params, doseq=True).encode()
    req = urllib.request.Request(
        "https://api.stripe.com/v1/" + path,
        data=body,
        headers={"Authorization": f"Bearer {STRIPE_SECRET}"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def verify_stripe_sig(payload, header):
    """Check Stripe's t=..,v1=.. signature over the raw body."""
    if not STRIPE_WEBHOOK_SECRET or not header:
        return False
    parts = {}
    for chunk in header.split(","):
        if "=" in chunk:
            k, v = chunk.split("=", 1)
            parts.setdefault(k.strip(), v.strip())
    t, v1 = parts.get("t"), parts.get("v1")
    if not t or not v1:
        return False
    signed = f"{t}.".encode() + payload
    expected = hmac.new(STRIPE_WEBHOOK_SECRET.encode(), signed, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, v1)


def update_booking(bid, **fields):
    """Rewrite one record in place. Returns the updated record or None."""
    with BOOK_LOCK:
        recs = read_raw()
        found = None
        for rec in recs:
            if rec.get("id") == bid:
                rec.update(fields)
                found = rec
                break
        if found is None:
            return None
        store_write(recs)
    return found


def confirmation(rec):
    """What the client receives once a payment clears."""
    lines = [
        "You are booked. Thank you.",
        "",
        f"Session:  {rec['service']}",
        f"When:     {rec['when']} (Mountain Standard Time)",
        f"Where:    {rec['place']}" + (f" · {rec['trail']}" if rec.get("trail") else ""),
        f"People:   {rec.get('people') or '1'}",
        f"Paid:     {rec.get('price') or ''}",
        "",
    ]
    if rec.get("placeKey") == "studio":
        lines += ["The studio is at 1485 W State Route 89A, Suite 5, Sedona.",
                  "Park in front and come in. Everything happens fully clothed, on a heated table."]
    elif rec.get("placeKey") == "land":
        lines += ["I will send the trailhead and a pin the day before, along with what to bring.",
                  "We go in most weather. If a trail closes, we move to another permitted area or reschedule."]
    else:
        lines += ["I will send the video link before we meet. Find a quiet room and headphones."]
    lines += [
        "",
        "Cancel or move up to 24 hours ahead at no cost. Inside 24 hours, half the session is charged.",
        "",
        "Semveta Wellness",
        "semvetawellness@gmail.com · (928) 224-8272",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------- validation

def build_clean(payload):
    """Validate a booking payload. Returns (clean, None) or (None, (code, msg))."""
    sid = str(payload.get("serviceId", "")).strip()
    svc = SERVICES.get(sid)
    date = str(payload.get("date", "")).strip()
    try:
        start = int(payload.get("start"))
    except (TypeError, ValueError):
        start = -1
    try:
        people = max(1, min(10, int(payload.get("people") or 1)))
    except (TypeError, ValueError):
        people = 1

    if not svc:
        return None, (400, "unknown session")
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        return None, (400, "missing date")
    if not (0 <= start <= 24 * 60):
        return None, (400, "missing time")

    clean = {}
    for k in ("trail", "pref", "name", "email", "phone", "note"):
        v = payload.get(k, "")
        if not isinstance(v, str):
            v = str(v)
        clean[k] = v.strip()[:600]

    if not clean["name"] or not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", clean["email"]):
        return None, (400, "name and email required")

    dur = svc["dur"]
    place = svc["place"]
    total = quote(sid, people)
    clean.update({
        "serviceId": sid,
        "service": svc["name"],
        "place": PLACE_LABEL[place],
        "placeKey": place,
        "date": date,
        "start": start,
        "dur": dur,
        "when": when_text(date, start),
        "people": str(people),
        "price": f"${total:,}",
        "total": total,
        "sentAt": str(payload.get("sentAt", ""))[:60],
    })
    return clean, None


# ---------------------------------------------------------------- handler

class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT), **kw)

    def log_message(self, fmt, *args):
        log("%s %s" % (self.address_string(), fmt % args))

    def _json(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _text(self, body, ctype="text/plain; charset=utf-8", code=200,
              vary="User-Agent", extra=None):
        raw = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "public, max-age=300")
        if vary:
            self.send_header("Vary", vary)
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(raw)

    def _markdown_headers(self, md):
        """Declared intent plus a token estimate, so an agent knows what it is buying."""
        return {
            "Content-Signal": aeo.CONTENT_SIGNAL,
            "x-markdown-tokens": str(max(1, len(md) // 4)),
        }

    def _home(self, agent_hit):
        """One URL, three renderings.

        Markdown when the client asks for it, semantic HTML for known agents, the
        designed page for everyone else. Identical facts in all three, so this is
        content negotiation, not cloaking.
        """
        who = agent_name(self.headers.get("User-Agent", ""))
        signal = {
            "Content-Signal": aeo.CONTENT_SIGNAL,
            # RFC 8288: lets a client that only reads headers find the markdown copy.
            "Link": '</index.md>; rel="alternate"; type="text/markdown"',
        }
        if "text/markdown" in (self.headers.get("Accept") or "").lower():
            if who:
                tally_agent(who)   # a markdown fetch is still an agent fetch
            md = aeo.markdown(SERVICES, quote)
            return self._text(md, "text/markdown; charset=utf-8",
                              vary="Accept, User-Agent", extra=self._markdown_headers(md))
        if who or agent_hit:
            if who:
                tally_agent(who)
            return self._text(aeo.page(SERVICES, quote), "text/html; charset=utf-8",
                              extra=signal)
        try:
            body = (Path(__file__).parent / "index.html").read_bytes()
        except OSError:
            return self._json(500, {"ok": False, "error": "index missing"})
        return self._text(body, "text/html; charset=utf-8", extra=signal)

    def _blocked(self, path):
        return path in BLOCKED or path.startswith(BLOCKED_PREFIX)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/availability":
            return self._json(200, {
                "ok": True,
                "booked": [
                    {"date": d, "start": s, "end": e, "place": pl}
                    for d, s, e, pl in booked_intervals()
                ],
                "buffer": BUFFER,
            })
        if path == "/setup":
            return self.setup_page(None)
        if path == "/setup-email":
            return self.setup_email(None)
        if path == "/api/booking":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            bid = (qs.get("id") or [""])[0]
            rec = next((r for r in read_raw() if r.get("id") == bid), None)
            if not rec:
                return self._json(404, {"ok": False, "error": "unknown booking"})
            return self._json(200, {
                "ok": True,
                "status": rec.get("status", "confirmed"),
                "service": rec.get("service", ""),
                "when": rec.get("when", ""),
                "place": rec.get("place", ""),
                "trail": rec.get("trail", ""),
                "people": rec.get("people", "1"),
                "price": rec.get("price", ""),
            })
        if path == "/api/health":
            return self._json(200, {
                "ok": True,
                "telegram": bool(TG_BOT_TOKEN and TG_CHAT_ID),
                "email": bool(SMTP_USER and SMTP_PASS),
                "book_to": BOOK_TO,
                "payments": bool(STRIPE_SECRET),
                "webhook": bool(STRIPE_WEBHOOK_SECRET),
                "storage": "redis" if store_ready() else "file",
                "mail_via": "resend" if RESEND_KEY else "smtp",
                "bookings_file": str(BOOKINGS),
            })
        if path in ("/", "/index.html"):
            return self._home(False)
        if path == "/index.md":
            md = aeo.markdown(SERVICES, quote)
            return self._text(md, "text/markdown; charset=utf-8",
                              vary="Accept, User-Agent", extra=self._markdown_headers(md))
        if path == "/agent":
            return self._home(True)
        if path == "/review":
            return self._review_redirect()
        if path == "/llms.txt":
            return self._text(aeo.llms_txt(SERVICES, quote))
        if path == "/llms-full.txt":
            return self._text(aeo.llms_full_txt(SERVICES, quote))
        if path == "/robots.txt":
            return self._text(aeo.robots_txt())
        if path == "/sitemap.xml":
            return self._text(aeo.sitemap_xml(), "application/xml; charset=utf-8")
        if path == "/api/agentstats":
            if not ADMIN_KEY or self.headers.get("X-Admin-Key", "") != ADMIN_KEY:
                return self._json(403, {"ok": False, "error": "not allowed"})
            if not store_ready():
                return self._json(200, {"ok": True, "store": "file", "hits": {}})
            flat = redis_call("HGETALL", AGENT_TALLY_KEY) or []
            hits = {flat[i]: int(flat[i + 1]) for i in range(0, len(flat) - 1, 2)}
            return self._json(200, {"ok": True, "store": "redis", "hits": hits})
        if self._blocked(path):
            return self._json(404, {"ok": False, "error": "not found"})
        return super().do_GET()

    def _review_redirect(self):
        """A stable short link to text a client, and to print on a card in the studio."""
        self.send_response(302)
        self.send_header("Location", GOOGLE_REVIEW_URL or (BASE_URL + "/#contact"))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def do_HEAD(self):
        if urllib.parse.urlparse(self.path).path == "/review":
            return self._review_redirect()
        if self._blocked(urllib.parse.urlparse(self.path).path):
            self.send_response(404)
            self.end_headers()
            return
        return super().do_HEAD()

    def release(self):
        """Free a booked slot. Needs ADMIN_KEY in the environment and header."""
        if not ADMIN_KEY or self.headers.get("X-Admin-Key", "") != ADMIN_KEY:
            return self._json(403, {"ok": False, "error": "not allowed"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except Exception:  # noqa: BLE001
            return self._json(400, {"ok": False, "error": "bad json"})

        date = str(body.get("date", "")).strip()
        start = body.get("start")
        keep, dropped = [], 0
        with BOOK_LOCK:
            for rec in read_raw():
                if date and rec.get("date") == date and (start is None or int(rec.get("start", -1)) == int(start)):
                    dropped += 1
                    continue
                keep.append(rec)
            store_write(keep)
        log(f"release: dropped {dropped}")
        return self._json(200, {"ok": True, "released": dropped, "remaining": len(keep)})

    def setup_page(self, payload):
        """Loopback-only: Gmail password and Upstash connection, all in one form."""
        if self.client_address[0] not in ("127.0.0.1", "::1"):
            return self._json(404, {"ok": False, "error": "not found"})

        fields = (("smtp", "SMTP_PASS", True),
                  ("redis_url", "UPSTASH_REDIS_REST_URL", False),
                  ("redis_token", "UPSTASH_REDIS_REST_TOKEN", False),
                  ("resend", "RESEND_API_KEY", False))

        if payload is not None:
            text = ENV_PATH.read_text(encoding="utf-8") if ENV_PATH.exists() else ""
            lines = text.splitlines()
            saved = []
            for form_key, env_key, squash in fields:
                value = str(payload.get(form_key, "")).strip()
                if squash:
                    value = value.replace(" ", "")
                if not value:
                    continue
                lines = [ln for ln in lines if not ln.startswith(env_key + "=")]
                lines.append(env_key + "=" + value)
                globals()[env_key] = value
                saved.append(env_key)
            ENV_PATH.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
            log(f"setup: wrote {saved}")
            return self._json(200, {"ok": True, "saved": saved})

        page = """<!doctype html><meta charset="utf-8"><title>Semveta secrets</title>
<style>body{background:#0d0b0a;color:#efe7dd;font:16px/1.6 Georgia,serif;margin:0;padding:40px 20px}
form{background:#161311;border:1px solid #2a2422;padding:30px;border-radius:14px;
width:min(520px,100%);margin:0 auto}h1{font-size:1.15rem;font-weight:normal;margin:0 0 4px}
p{color:#a99e93;font-size:.86rem;margin:0 0 20px}label{display:block;font-size:.72rem;
letter-spacing:.14em;text-transform:uppercase;color:#8c8177;margin:16px 0 6px}
input{width:100%;box-sizing:border-box;background:#0d0b0a;border:1px solid #3a322e;color:#efe7dd;
padding:11px;border-radius:8px;font:inherit;font-size:.92rem}
button{margin-top:22px;width:100%;background:#c8693f;border:0;color:#0d0b0a;padding:12px;
border-radius:8px;font:inherit;cursor:pointer}#m{margin-top:14px;font-size:.85rem;color:#8fbf7f}
.empty{opacity:.35}</style>
<form id="f"><h1>Local secrets</h1>
<p>Only reachable from this machine. Empty fields are left alone.</p>
<label>Gmail app password for semvetawellness@gmail.com</label>
<input name="smtp" type="password" autocomplete="off" placeholder="abcd efgh ijkl mnop">
<label>Upstash REST URL</label>
<input name="redis_url" type="text" autocomplete="off" placeholder="https://xxx.upstash.io">
<label>Upstash REST token</label>
<input name="redis_token" type="password" autocomplete="off" placeholder="AXxx...">
<label>Resend API key (optional, replaces Gmail SMTP)</label>
<input name="resend" type="password" autocomplete="off" placeholder="re_...">
<button type="submit">Save</button><div id="m"></div></form>
<script>
document.getElementById('f').onsubmit = async function(e){
  e.preventDefault();
  const f = new FormData(e.target), body = {};
  for (const [k,v] of f.entries()) body[k] = v;
  const r = await fetch('/setup', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify(body)});
  const j = await r.json();
  document.getElementById('m').textContent = j.ok
    ? 'Saved: ' + (j.saved.length ? j.saved.join(', ') : 'nothing new')
    : (j.error || 'Failed.');
};
</script>"""
        body = page.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def setup_email(self, payload):
        """Loopback-only: take the Gmail app password and write it to .env."""
        if self.client_address[0] not in ("127.0.0.1", "::1"):
            return self._json(404, {"ok": False, "error": "not found"})
        if payload is not None:
            pw = str(payload.get("password", "")).replace(" ", "").strip()
            if len(pw) < 12:
                return self._json(400, {"ok": False, "error": "that does not look like an app password"})
            env = ENV_PATH
            text = env.read_text(encoding="utf-8") if env.exists() else ""
            lines = [ln for ln in text.splitlines() if not ln.startswith("SMTP_PASS=")]
            lines.append("SMTP_PASS=" + pw)
            env.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
            globals()["SMTP_PASS"] = pw
            log("setup: SMTP_PASS saved from loopback form")
            return self._json(200, {"ok": True, "length": len(pw)})

        page = """<!doctype html><meta charset="utf-8"><title>Semveta email setup</title>
<style>body{background:#0d0b0a;color:#efe7dd;font:16px/1.6 Georgia,serif;display:grid;
place-items:center;min-height:100vh;margin:0}form{background:#161311;border:1px solid #2a2422;
padding:32px;border-radius:14px;width:min(460px,90vw)}h1{font-size:1.2rem;font-weight:normal;
margin:0 0 6px}p{color:#a99e93;font-size:.9rem;margin:0 0 22px}input{width:100%;box-sizing:border-box;
background:#0d0b0a;border:1px solid #3a322e;color:#efe7dd;padding:12px;border-radius:8px;
font:inherit;letter-spacing:.08em}button{margin-top:16px;width:100%;background:#c8693f;border:0;
color:#0d0b0a;padding:12px;border-radius:8px;font:inherit;cursor:pointer}#m{margin-top:14px;
font-size:.85rem;color:#8fbf7f}</style>
<form id="f"><h1>Gmail app password</h1>
<p>For semvetawellness@gmail.com. Spaces are fine, they get stripped. This page only exists on
your own machine.</p>
<input id="p" type="password" autocomplete="off" placeholder="abcd efgh ijkl mnop">
<button type="submit">Save to .env</button><div id="m"></div></form>
<script>
document.getElementById('f').onsubmit = async function(e){
  e.preventDefault();
  const p = document.getElementById('p').value;
  const r = await fetch('/setup-email', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({password: p})});
  const j = await r.json();
  document.getElementById('m').textContent = j.ok ? 'Saved. ' + j.length + ' characters stored.' : (j.error || 'Failed.');
  if (j.ok) document.getElementById('p').value = '';
};
</script>"""
        body = page.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > 65536:
            return None
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:  # noqa: BLE001
            return None

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/release":
            return self.release()
        if path == "/setup":
            return self.setup_page(self._read_json())
        if path == "/setup-email":
            return self.setup_email(self._read_json())
        if path == "/api/stripe/webhook":
            return self.stripe_webhook()
        if path == "/api/checkout":
            return self.checkout()
        if path != "/api/book":
            return self._json(404, {"ok": False, "error": "not found"})

        payload = self._read_json()
        if payload is None:
            return self._json(400, {"ok": False, "error": "bad json"})
        clean, err = build_clean(payload)
        if err:
            return self._json(err[0], {"ok": False, "error": err[1]})

        with BOOK_LOCK:
            if clash(clean["date"], clean["start"], clean["dur"], clean["placeKey"]):
                log(f"booking: refused, {clean['date']} {clean['start']} is taken")
                return self._json(409, {"ok": False, "error": "that time was just booked"})

            record = dict(clean, status="confirmed",
                          receivedAt=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
            log("booking: " + json.dumps(record, ensure_ascii=False))
            append_record(record)

        body = compose(clean)
        subject = f"Booking: {clean['service']}, {clean['when']}"
        tg_ok = telegram(f"New booking\n\n{body}")
        mail_ok = email(subject, body, reply_to=clean["email"])

        if not (tg_ok or mail_ok):
            return self._json(503, {"ok": False, "error": "no delivery channel available"})
        return self._json(200, {"ok": True, "telegram": tg_ok, "email": mail_ok})

    def checkout(self):
        """Hold the slot for 30 minutes and send the client to Stripe."""
        if not STRIPE_SECRET:
            return self._json(503, {"ok": False, "error": "payments are not configured"})
        payload = self._read_json()
        if payload is None:
            return self._json(400, {"ok": False, "error": "bad json"})
        clean, err = build_clean(payload)
        if err:
            return self._json(err[0], {"ok": False, "error": err[1]})

        bid = uuid.uuid4().hex[:16]
        with BOOK_LOCK:
            if clash(clean["date"], clean["start"], clean["dur"], clean["placeKey"]):
                log(f"checkout: refused, {clean['date']} {clean['start']} is taken")
                return self._json(409, {"ok": False, "error": "that time was just booked"})
            record = dict(clean, id=bid, status="pending",
                          expires=time.time() + HOLD_MINUTES * 60,
                          receivedAt=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
            append_record(record)
        log(f"checkout: hold {bid} for {clean['date']} {clean['start']}")

        title = f"{clean['service']} · {clean['dur']} min"
        where = clean["place"] + (f", {clean['trail']}" if clean.get("trail") else "")
        params = {
            "mode": "payment",
            "success_url": f"{BASE_URL}/?paid={bid}",
            "cancel_url": f"{BASE_URL}/?cancelled={bid}",
            "customer_email": clean["email"],
            "client_reference_id": bid,
            "expires_at": int(time.time()) + HOLD_MINUTES * 60,
            "metadata[booking_id]": bid,
            "payment_intent_data[metadata][booking_id]": bid,
            "payment_intent_data[description]": f"{title}, {clean['when']}",
            "line_items[0][quantity]": 1,
            "line_items[0][price_data][currency]": "usd",
            "line_items[0][price_data][unit_amount]": clean["total"] * 100,
            "line_items[0][price_data][product_data][name]": title,
            "line_items[0][price_data][product_data][description]":
                f"{clean['when']} · {where} · {clean['people']} person(s)",
        }
        try:
            session = stripe_post("checkout/sessions", params)
        except Exception as e:  # noqa: BLE001
            log(f"stripe: checkout failed {e}")
            update_booking(bid, status="cancelled")
            return self._json(502, {"ok": False, "error": "card processor unreachable"})

        return self._json(200, {"ok": True, "id": bid, "url": session["url"]})

    def stripe_webhook(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        payload = self.rfile.read(length) if length else b""
        if not verify_stripe_sig(payload, self.headers.get("Stripe-Signature", "")):
            log("stripe: bad signature")
            return self._json(400, {"ok": False, "error": "bad signature"})
        try:
            event = json.loads(payload.decode("utf-8"))
        except Exception:  # noqa: BLE001
            return self._json(400, {"ok": False, "error": "bad json"})

        kind = event.get("type", "")
        obj = (event.get("data") or {}).get("object") or {}
        bid = (obj.get("metadata") or {}).get("booking_id") or obj.get("client_reference_id") or ""
        log(f"stripe: {kind} {bid}")

        if kind == "checkout.session.completed" and bid:
            rec = update_booking(bid, status="paid",
                                 paidAt=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                 sessionId=obj.get("id", ""),
                                 amountTotal=obj.get("amount_total"))
            if rec:
                telegram("PAID booking\n\n" + compose(rec))
                send_mail(rec["email"],
                          f"Your session is booked: {rec['when']}",
                          confirmation(rec))
        elif kind == "checkout.session.expired" and bid:
            update_booking(bid, status="cancelled")
        return self._json(200, {"received": True})


# ---------------------------------------------------------------- cli

def whoami():
    if not TG_BOT_TOKEN:
        print("TG_BOT_TOKEN is not set. Create the bot with @BotFather first.")
        return 1
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/getUpdates"
    try:
        with urllib.request.urlopen(url, timeout=15) as r:
            data = json.loads(r.read().decode())
    except Exception as e:  # noqa: BLE001
        print(f"Could not reach Telegram: {e}")
        return 1
    chats = {}
    for upd in data.get("result", []):
        msg = upd.get("message") or upd.get("channel_post") or {}
        chat = msg.get("chat") or {}
        if chat.get("id"):
            chats[chat["id"]] = chat.get("first_name") or chat.get("title") or chat.get("username") or "chat"
    if not chats:
        print("No messages found. Open Telegram, find your bot, send it 'hi', then run this again.")
        return 1
    for cid, name in chats.items():
        print(f"chat_id: {cid}    ({name})")
    print("\nPut the id in .env as TG_CHAT_ID, then run: python3 server.py --test")
    return 0


def test():
    stamp = time.strftime("%H:%M:%S")
    body = f"Test message from the Semveta booking server at {stamp}.\nIf you can read this, notifications are working."
    ok_tg = telegram(body)
    ok_mail = email("Semveta booking server test", body)
    print(f"telegram: {'ok' if ok_tg else 'not sent'} | email: {'ok' if ok_mail else 'not sent'}")
    if not (ok_tg or ok_mail):
        print("Nothing was sent. Check .env: TG_BOT_TOKEN, TG_CHAT_ID, SMTP_USER, SMTP_PASS.")
        return 1
    return 0


def main():
    if "--whoami" in sys.argv:
        return whoami()
    if "--test" in sys.argv:
        return test()

    channels = []
    if TG_BOT_TOKEN and TG_CHAT_ID:
        channels.append("telegram")
    if SMTP_USER and SMTP_PASS:
        channels.append(f"email to {BOOK_TO}")
    print("Semveta booking server")
    print(f"  site:      http://127.0.0.1:{PORT}")
    print(f"  bookings:  {BOOKINGS}")
    print(f"  channels:  {', '.join(channels) if channels else 'NONE (requests will fall back to email)'}")
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
