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
import json
import os
import re
import smtplib
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage
from email.utils import formataddr, formatdate
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BOOKINGS = ROOT / "bookings.jsonl"

def load_env(path):
    """Read simple KEY=value lines so the server works however it is started."""
    try:
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())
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


def email(subject, body, reply_to=""):
    """Send the booking by Gmail SMTP. Returns True on success."""
    if not (SMTP_USER and SMTP_PASS):
        log("email: not configured, skipped")
        return False
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr(("Semveta Wellness", SMTP_USER))
    msg["To"] = BOOK_TO
    msg["Date"] = formatdate(localtime=True)
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(body)
    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=20) as s:
            s.starttls()
            s.login(SMTP_USER, SMTP_PASS)
            s.send_message(msg)
        log("email: sent")
        return True
    except Exception as e:  # noqa: BLE001
        log(f"email: failed {e}")
    return False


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


def read_bookings():
    out = []
    try:
        with BOOKINGS.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                if rec.get("date") and isinstance(rec.get("start"), int):
                    out.append(rec)
    except FileNotFoundError:
        pass
    return out


def booked_intervals():
    """(date, start, end, place) for every stored booking."""
    out = []
    for rec in read_bookings():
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
        if path == "/api/health":
            return self._json(200, {
                "ok": True,
                "telegram": bool(TG_BOT_TOKEN and TG_CHAT_ID),
                "email": bool(SMTP_USER and SMTP_PASS),
                "book_to": BOOK_TO,
                "bookings_file": str(BOOKINGS),
            })
        if self._blocked(path):
            return self._json(404, {"ok": False, "error": "not found"})
        return super().do_GET()

    def do_HEAD(self):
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
            for rec in read_bookings():
                if date and rec.get("date") == date and (start is None or int(rec.get("start", -1)) == int(start)):
                    dropped += 1
                    continue
                keep.append(rec)
            with BOOKINGS.open("w", encoding="utf-8") as f:
                for rec in keep:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        log(f"release: dropped {dropped}")
        return self._json(200, {"ok": True, "released": dropped, "remaining": len(keep)})

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/release":
            return self.release()
        if path != "/api/book":
            return self._json(404, {"ok": False, "error": "not found"})

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > 65536:
            return self._json(400, {"ok": False, "error": "bad length"})

        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:  # noqa: BLE001
            return self._json(400, {"ok": False, "error": "bad json"})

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
            return self._json(400, {"ok": False, "error": "unknown session"})
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
            return self._json(400, {"ok": False, "error": "missing date"})
        if not (0 <= start <= 24 * 60):
            return self._json(400, {"ok": False, "error": "missing time"})

        clean = {}
        for k in ("trail", "pref", "name", "email", "phone", "note"):
            v = payload.get(k, "")
            if not isinstance(v, str):
                v = str(v)
            clean[k] = v.strip()[:600]

        if not clean["name"] or not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", clean["email"]):
            return self._json(400, {"ok": False, "error": "name and email required"})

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

        with BOOK_LOCK:
            if clash(date, start, dur, place):
                log(f"booking: refused, {date} {start} is taken")
                return self._json(409, {"ok": False, "error": "that time was just booked"})

            record = dict(clean, receivedAt=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
            log("booking: " + json.dumps(record, ensure_ascii=False))
            try:
                with BOOKINGS.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
            except Exception as e:  # noqa: BLE001
                log(f"store: failed {e}")

        body = compose(clean)
        subject = f"Booking: {clean['service']}, {clean['when']}"
        tg_ok = telegram(f"New booking\n\n{body}")
        mail_ok = email(subject, body, reply_to=clean["email"])

        if not (tg_ok or mail_ok):
            # Nothing reached a human. Tell the page to fall back to email.
            return self._json(503, {"ok": False, "error": "no delivery channel available"})
        return self._json(200, {"ok": True, "telegram": tg_ok, "email": mail_ok})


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
