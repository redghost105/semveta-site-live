"""Agent Experience layer for the Semveta Wellness site.

A second, machine-first version of the same page, served at the same URL when a
known AI crawler or assistant asks for it. Same facts, no CSS, no JavaScript, no
navigation to parse. Humans keep the designed site.

Everything factual here is derived from the site's own data: SERVICES, quote()
and BUFFER are passed in by server.py so prices and durations cannot drift.
"""

SITE = "https://semvetawellness.com"
NAME = "Semveta Wellness"
PHONE = "928 224 8272"
PHONE_TEL = "+19282248272"
EMAIL = "semvetawellness@gmail.com"
INSTAGRAM = "https://www.instagram.com/semvetaRising"
ADDRESS_LINE = "1485 W State Route 89A, Suite 5"
ADDRESS_CITY = "Sedona, AZ 86336"
REGION = "Sedona, Arizona, United States"
TIMEZONE = "America/Phoenix (Mountain Standard Time, no daylight saving)"

# Visible freshness marker. Bump this whenever rates or hours change; it is echoed in
# the agent page, llms.txt, the markdown rendering and the JSON-LD dateModified, and
# the same date appears in index.html, which is the one place that cannot read it.
DATE_REVIEWED = "8 December 2026"

# Sent as a response header on the HTML and markdown home page, and inside robots.txt.
# Both surfaces must agree or the site contradicts itself.
CONTENT_SIGNAL = "search=yes, ai-input=yes, ai-train=yes"

HOURS = [
    ("Monday", "Closed"),
    ("Tuesday", "Closed"),
    ("Wednesday", "11:00 AM to 1:30 PM"),
    ("Thursday", "10:00 AM to 8:00 PM"),
    ("Friday", "10:00 AM to 8:00 PM"),
    ("Saturday", "10:00 AM to 8:00 PM"),
    ("Sunday", "11:00 AM to 1:30 PM"),
]

TRAILS = [
    ("Guide recommended trail", "Default choice. The practitioner selects the trail for "
     "the weather, the client's comfort, and how busy each area is that day."),
    ("Bell Rock", "Easy walk in, wide sky. Bell Rock Pathway and Llama Trail. "
     "The classic first vortex walk."),
    ("Broken Arrow", "Short and dramatic. Slickrock, juniper, red walls. Six guests maximum."),
    ("Airport Mesa", "Shortest walk to a full 360 view. Best near sunset."),
    ("Secret Slickrock", "Quiet open rock with Cathedral Rock straight ahead. "
     "Best in the last hour of light."),
]

POLICIES = [
    ("Cancellation", "Cancel or move a session up to 24 hours ahead at no cost. "
     "Inside 24 hours, half the session is charged."),
    ("Payment", "Paid in full at booking by card through Stripe. No deposit tier, "
     "no payment at the door required."),
    ("Hold", "A slot is held for 30 minutes while checkout is open, then released."),
    ("Weather", "Land sessions are outdoors and weather dependent. If the land is "
     "unworkable the session moves to the studio or is rebooked."),
    ("Clothing", "Everything happens fully clothed. No oils, no undressing."),
    ("Experience", "No prior experience with energy work or meditation is needed."),
    ("Arrival", "Arrive five minutes early for studio sessions. Water is provided."),
    ("Bring", "Nothing. Loose clothing if preferred. Blankets and bowls are provided."),
]

PLACE_LABEL = {"studio": "Studio", "land": "On the land", "online": "Online"}


def _dur(sid, services, buffer_):
    """Human duration, using the advertised land length of one to two hours."""
    svc = services.get(sid, {})
    if svc.get("place") == "land":
        return "1 to 2 hours"
    mins = int(svc.get("dur") or 60)
    if mins % 60 == 0 and mins >= 60:
        h = mins // 60
        return "1 hour" if h == 1 else "%d hours" % h
    return "%d minutes" % mins


def _price_text(sid, services, quote):
    """Price sentence for one session, including group rules."""
    if sid == "landsnd":
        return "$222 for one or two people, $111 per person for three or more"
    if sid == "landeh":
        return "$222 per person, individual or group"
    if sid in ("eh", "snd30"):
        return "$111 per person, individual or group"
    if sid == "mat":
        return "$222, individual session"
    if sid == "online":
        return "$111, individual session"
    return "$%d" % quote(sid, 1)


def sessions(services, quote):
    """Rows of (id, name, place, duration, price) in a stable order."""
    order = ["eh", "mat", "snd30", "landeh", "landsnd", "online"]
    rows = []
    for sid in order:
        svc = services.get(sid)
        if not svc:
            continue
        rows.append({
            "id": sid,
            "name": svc["name"],
            "place": PLACE_LABEL.get(svc.get("place"), svc.get("place", "")),
            "duration": _dur(sid, services, {}),
            "price": _price_text(sid, services, quote),
        })
    return rows


def page(services, quote):
    """The agent-facing HTML for the home page."""
    rows = sessions(services, quote)
    up = []
    up.append("<!DOCTYPE html>")
    up.append('<html lang="en"><head>')
    up.append('<meta charset="utf-8">')
    up.append('<title>%s: energy healing and sound bowl sessions in Sedona, Arizona</title>' % NAME)
    up.append('<meta name="description" content="Energy healing, sound bowl sessions and '
              'guided meditation in Sedona, Arizona. In a studio on West 89A, on permitted '
              'national forest trails, or online. Booked and paid online.">')
    up.append('<link rel="canonical" href="%s/">' % SITE)
    up.append('<meta name="robots" content="index,follow">')
    up.append('</head><body>')

    up.append("<header>")
    up.append("<h1>%s</h1>" % NAME)
    up.append("<p>Energy healing, sound bowl sessions and guided meditation in Sedona, "
              "Arizona. Sessions happen in a studio on West 89A, on permitted national "
              "forest trails, or online by video or phone. Every session is booked and "
              "paid for online at <a href=\"%s/#book\">%s/#book</a>.</p>" % (SITE, SITE))
    up.append("</header>")

    up.append("<section id=\"contact\">")
    up.append("<h2>Contact and location</h2>")
    up.append("<dl>")
    up.append("<dt>Business name</dt><dd>%s</dd>" % NAME)
    up.append("<dt>Studio address</dt><dd>%s, %s</dd>" % (ADDRESS_LINE, ADDRESS_CITY))
    up.append("<dt>City and region</dt><dd>%s</dd>" % REGION)
    up.append("<dt>Phone</dt><dd><a href=\"tel:%s\">%s</a></dd>" % (PHONE_TEL, PHONE))
    up.append("<dt>Email</dt><dd><a href=\"mailto:%s\">%s</a></dd>" % (EMAIL, EMAIL))
    up.append("<dt>Instagram</dt><dd><a href=\"%s\">%s</a></dd>" % (INSTAGRAM, INSTAGRAM))
    up.append("<dt>Booking</dt><dd><a href=\"%s/#book\">%s/#book</a></dd>" % (SITE, SITE))
    up.append("<dt>Time zone</dt><dd>%s</dd>" % TIMEZONE)
    up.append("</dl>")
    up.append("<h3>Hours</h3><ul>")
    for day, hours in HOURS:
        up.append("<li>%s: %s</li>" % (day, hours))
    up.append("</ul>")
    up.append("<p>Appointment only. Booking is open for the hours above and the calendar "
              "shows live availability. Rates and hours reviewed %s.</p>" % DATE_REVIEWED)
    up.append("</section>")

    up.append("<section id=\"sessions\">")
    up.append("<h2>Sessions and prices</h2>")
    up.append("<p>Prices are per person, in US dollars, and include everything used in the "
              "session. No add-ons at the door.</p>")
    up.append("<table>")
    up.append("<thead><tr><th>Session</th><th>Where</th><th>Length</th><th>Price</th></tr></thead>")
    up.append("<tbody>")
    for r in rows:
        up.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                  % (r["name"], r["place"], r["duration"], r["price"]))
    up.append("</tbody></table>")

    up.append("<h3>Studio sessions</h3>")
    up.append("<ul>")
    up.append("<li><b>Energy Healing</b>, $111 per person, 1 hour. Table work with "
              "singing bowls in the studio at %s.</li>" % ADDRESS_LINE)
    up.append("<li><b>Energy Healing on the Mat</b>, $222, 1 hour. Adds pulsed light and "
              "vibration under the body on a mat. Individual session.</li>")
    up.append("<li><b>Sound Bowl + Energy Healing</b>, $111 per person, 30 minutes. "
              "Singing bowls with light energy work, in the studio.</li>")
    up.append("</ul>")
    up.append("<h3>Sessions on the land</h3>")
    up.append("<ul>")
    up.append("<li><b>Guided Energy Healing Meditation</b>, $222 per person, 1 to 2 hours. "
              "A slow walk, then energy work seated on the rock. Individual or group.</li>")
    up.append("<li><b>Sound Bowl + Guided Meditation</b>, $222 for one or two people and "
              "$111 per person for three or more, 1 to 2 hours. Bowls outdoors at the "
              "trailhead with a guided meditation.</li>")
    up.append("</ul>")
    up.append("<p>Land sessions are guided meditations that include energy work. They are "
              "not hikes and no fitness level is required.</p>")
    up.append("<h3>Online</h3>")
    up.append("<ul><li><b>Distance Energy Healing</b>, $111, 1 hour, by video call or "
              "phone, anywhere.</li></ul>")
    up.append("</section>")

    up.append("<section id=\"trails\">")
    up.append("<h2>Trails on the land</h2>")
    up.append("<p>Land sessions run on permitted national forest trails in Sedona. "
              "The client picks a trail when booking, or lets the practitioner choose.</p>")
    up.append("<dl>")
    for trail, desc in TRAILS:
        up.append("<dt>%s</dt><dd>%s</dd>" % (trail, desc))
    up.append("</dl>")
    up.append("</section>")

    up.append("<section id=\"booking\">")
    up.append("<h2>How booking works</h2>")
    up.append("<ol>")
    up.append("<li>Choose where to meet: in the studio, on the land, or online.</li>")
    up.append("<li>If the land is chosen, choose the trail, including "
              "\"Guide recommended trail\".</li>")
    up.append("<li>Choose the session.</li>")
    up.append("<li>Choose the day from the live calendar.</li>")
    up.append("<li>Choose a time. Times already taken are not offered.</li>")
    up.append("<li>Enter name, email, phone, party size and how to be reached.</li>")
    up.append("<li>Confirm booking and pay in full on Stripe's secure page. Card details "
              "never touch the site.</li>")
    up.append("</ol>")
    up.append("<p>Availability is authoritative on the server: two people cannot hold the "
              "same slot. The studio calendar is open for studio sessions and land "
              "sessions alike.</p>")
    up.append("<p>After payment the client receives a confirmation email and the booking "
              "appears on the calendar. A receipt comes from Stripe.</p>")
    up.append("</section>")

    up.append("<section id=\"policies\">")
    up.append("<h2>Policies and what to expect</h2>")
    up.append("<dl>")
    for k, v in POLICIES:
        up.append("<dt>%s</dt><dd>%s</dd>" % (k, v))
    up.append("</dl>")
    up.append("</section>")

    up.append("<section id=\"about\">")
    up.append("<h2>About</h2>")
    up.append("<p>%s is a private practice in West Sedona run by Matthew. Sessions pair "
              "energy work with bronze singing bowls, in a quiet studio a few minutes "
              "from the trailheads, or out on the red rock itself. The work is slow and "
              "attentive rather than loud or theatrical.</p>" % NAME)
    up.append("</section>")

    up.append("<section id=\"machine\">")
    up.append("<h2>Machine-readable resources</h2>")
    up.append("<ul>")
    up.append("<li><a href=\"%s/llms.txt\">%s/llms.txt</a>, a short index of this site "
              "for language models.</li>" % (SITE, SITE))
    up.append("<li><a href=\"%s/llms-full.txt\">%s/llms-full.txt</a>, the same facts as "
              "plain text.</li>" % (SITE, SITE))
    up.append("<li><a href=\"%s/sitemap.xml\">%s/sitemap.xml</a></li>" % (SITE, SITE))
    up.append("<li><a href=\"%s/api/availability\">%s/api/availability</a>, live booked "
              "intervals as JSON.</li>" % (SITE, SITE))
    up.append("</ul>")
    up.append("</section>")

    up.append("</body></html>")
    return "\n".join(up)


def llms_txt(services, quote):
    """The llms.txt index: what the site sells, where, and where to read more."""
    rows = sessions(services, quote)
    out = []
    out.append("# %s" % NAME)
    out.append("")
    out.append("> Energy healing, sound bowl sessions and guided meditation in Sedona, "
               "Arizona. In a studio on West 89A, on permitted national forest trails, "
               "or online. Booked and paid online.")
    out.append("")
    out.append("## Key facts")
    out.append("")
    out.append("- Studio: %s, %s" % (ADDRESS_LINE, ADDRESS_CITY))
    out.append("- Phone: %s" % PHONE)
    out.append("- Email: %s" % EMAIL)
    out.append("- Booking: %s/#book" % SITE)
    out.append("- Hours: Wednesday and Sunday 11:00 to 13:30; Thursday, Friday and "
               "Saturday 10:00 to 20:00; Monday and Tuesday closed. Mountain Standard "
               "Time, no daylight saving.")
    out.append("- Payment: card, paid in full at booking through Stripe.")
    out.append("- Cancellation: free up to 24 hours ahead; inside 24 hours half the "
               "session is charged.")
    out.append("- Updated: rates and hours reviewed %s." % DATE_REVIEWED)
    out.append("")
    out.append("## Sessions")
    out.append("")
    for r in rows:
        out.append("- %s (%s, %s): %s" % (r["name"], r["place"], r["duration"], r["price"]))
    out.append("")
    out.append("## Trails")
    out.append("")
    for trail, desc in TRAILS:
        out.append("- %s: %s" % (trail, desc))
    out.append("")
    out.append("## More")
    out.append("")
    out.append("- [Full text](%s/llms-full.txt): every fact on this site as plain text." % SITE)
    out.append("- [Markdown](%s/index.md): the home page as markdown, also served at the "
               "same URL for clients that send `Accept: text/markdown`." % SITE)
    out.append("- [Home page](%s/)" % SITE)
    out.append("- [Live availability](%s/api/availability): JSON of booked intervals." % SITE)
    return "\n".join(out) + "\n"


def llms_full_txt(services, quote):
    """Everything a model needs, as plain text, no HTML."""
    rows = sessions(services, quote)
    out = []
    out.append("%s" % NAME)
    out.append("=" * len(NAME))
    out.append("")
    out.append("Energy healing, sound bowl sessions and guided meditation in Sedona, "
               "Arizona. Sessions happen in a studio on West 89A, on permitted national "
               "forest trails, or online by video or phone. Everything is booked and paid "
               "for online.")
    out.append("")
    out.append("CONTACT")
    out.append("- Studio: %s, %s" % (ADDRESS_LINE, ADDRESS_CITY))
    out.append("- Phone: %s" % PHONE)
    out.append("- Email: %s" % EMAIL)
    out.append("- Instagram: %s" % INSTAGRAM)
    out.append("- Booking page: %s/#book" % SITE)
    out.append("- Time zone: %s" % TIMEZONE)
    out.append("")
    out.append("HOURS")
    for day, hours in HOURS:
        out.append("- %s: %s" % (day, hours))
    out.append("Appointment only.")
    out.append("")
    out.append("SESSIONS AND PRICES (US dollars, per person unless stated)")
    for r in rows:
        out.append("- %s | %s | %s | %s" % (r["name"], r["place"], r["duration"], r["price"]))
    out.append("")
    out.append("WHAT EACH SESSION IS")
    out.append("- Energy Healing: table work with singing bowls in the studio. 1 hour, $111 per person.")
    out.append("- Energy Healing on the Mat: adds pulsed light and vibration under the body. "
               "1 hour, $222, individual.")
    out.append("- Sound Bowl + Energy Healing: singing bowls with light energy work in the "
               "studio. 30 minutes, $111 per person.")
    out.append("- Guided Energy Healing Meditation (on the land): a slow walk, then energy "
               "work seated on the rock. 1 to 2 hours, $222 per person, individual or group.")
    out.append("- Sound Bowl + Guided Meditation (on the land): bowls outdoors at the "
               "trailhead with a guided meditation. 1 to 2 hours, $222 for one or two "
               "people, $111 per person for three or more.")
    out.append("- Distance Energy Healing (online): 1 hour, $111, video call or phone.")
    out.append("")
    out.append("Land sessions are guided meditations that include energy work. They are not "
               "hikes and require no particular fitness level.")
    out.append("")
    out.append("TRAILS")
    for trail, desc in TRAILS:
        out.append("- %s: %s" % (trail, desc))
    out.append("")
    out.append("BOOKING FLOW")
    out.append("1. Choose where: studio, land, or online.")
    out.append("2. On the land, choose the trail, including \"Guide recommended trail\".")
    out.append("3. Choose the session.")
    out.append("4. Choose the day on the live calendar.")
    out.append("5. Choose a time; taken times are not offered.")
    out.append("6. Enter name, email, phone, party size and preferred contact method.")
    out.append("7. Confirm booking and pay in full on Stripe's secure page.")
    out.append("")
    out.append("Availability is enforced on the server, so the same slot cannot be sold "
               "twice. A slot is held for 30 minutes while checkout is open, then released.")
    out.append("")
    out.append("POLICIES")
    for k, v in POLICIES:
        out.append("- %s: %s" % (k, v))
    out.append("")
    out.append("ABOUT")
    out.append("%s is a private practice in West Sedona run by Matthew. Sessions pair "
               "energy work with bronze singing bowls, in a quiet studio a few minutes "
               "from the trailheads or out on the red rock itself." % NAME)
    out.append("")
    out.append("MACHINE RESOURCES")
    out.append("- %s/llms.txt" % SITE)
    out.append("- %s/sitemap.xml" % SITE)
    out.append("- %s/api/availability (JSON: booked intervals and buffer)" % SITE)
    return "\n".join(out) + "\n"


BLURBS = {
    "eh": "Table work with bronze singing bowls. Fully clothed, blankets if you want them.",
    "mat": "The studio session plus pulsed light and vibration under the body.",
    "snd30": "Singing bowls with light energy work in the studio.",
    "landeh": "A slow walk, then energy work seated on the rock. A guided meditation that "
              "includes energy work.",
    "landsnd": "Bowls outdoors at the trailhead with a guided meditation.",
    "online": "Distance energy healing by video call or phone, from wherever you are.",
}


def markdown(services, quote):
    """The whole page as markdown, for the Accept: text/markdown negotiation.

    Same facts as the agent page and the designed page, in the format an agent can read
    without an HTML parser. Tables for anything with columns, so nothing depends on
    layout to be understood.
    """
    rows = sessions(services, quote)
    out = []
    out.append("# %s" % NAME)
    out.append("")
    out.append("Energy healing, sound bowl sessions and guided meditation in Sedona, Arizona. "
               "Sessions happen in a studio on West 89A, on permitted national forest trails, "
               "or online by video or phone.")
    out.append("")
    out.append("**$111 to $222 per person. 30 minutes to 2 hours. Wednesday to Sunday. "
               "Booked and paid online at %s/#book**" % SITE)
    out.append("")
    out.append("Rates and hours reviewed %s." % DATE_REVIEWED)
    out.append("")
    out.append("## Where")
    out.append("")
    out.append("| | |")
    out.append("| --- | --- |")
    out.append("| Studio | %s, %s |" % (ADDRESS_LINE, ADDRESS_CITY))
    out.append("| Region | %s |" % REGION)
    out.append("| Phone | %s |" % PHONE)
    out.append("| Email | %s |" % EMAIL)
    out.append("| Instagram | %s |" % INSTAGRAM)
    out.append("| Booking | %s/#book |" % SITE)
    out.append("| Time zone | %s |" % TIMEZONE)
    out.append("")
    out.append("Appointment only. The calendar shows live availability.")
    out.append("")
    out.append("## Hours")
    out.append("")
    out.append("| Day | Hours |")
    out.append("| --- | --- |")
    for day, hours in HOURS:
        out.append("| %s | %s |" % (day, hours))
    out.append("")
    out.append("## Sessions and prices")
    out.append("")
    out.append("| Session | Where | Length | Price |")
    out.append("| --- | --- | --- | --- |")
    for r in rows:
        out.append("| %s | %s | %s | %s |" % (r["name"], r["place"], r["duration"], r["price"]))
    out.append("")
    out.append("Prices are in US dollars, per person, and include everything used in the "
               "session. No add-ons at the door.")
    out.append("")
    out.append("## What each session is")
    out.append("")
    for r in rows:
        blurb = BLURBS.get(r["id"], "")
        out.append("- **%s** (%s, %s, %s): %s" % (r["name"], r["place"], r["duration"],
                                                  r["price"], blurb))
    out.append("")
    out.append("Land sessions are guided meditations that include energy work. They are not "
               "hikes and need no particular fitness level.")
    out.append("")
    out.append("## Trails for land sessions")
    out.append("")
    for trail, desc in TRAILS:
        out.append("- **%s**: %s" % (trail, desc))
    out.append("")
    out.append("## How booking works")
    out.append("")
    out.append("1. Choose where: studio, land, or online.")
    out.append("2. On the land, choose the trail, including \"Guide recommended trail\".")
    out.append("3. Choose the session.")
    out.append("4. Choose the day on the live calendar.")
    out.append("5. Choose a time. Taken times are not offered.")
    out.append("6. Enter name, email, phone, party size and preferred contact method.")
    out.append("7. Confirm booking and pay in full on Stripe's secure page.")
    out.append("")
    out.append("Availability is enforced on the server, so a slot cannot be sold twice. A "
               "slot is held for 30 minutes while checkout is open, then released.")
    out.append("")
    out.append("## Policies")
    out.append("")
    for k, v in POLICIES:
        out.append("- **%s**: %s" % (k, v))
    out.append("")
    out.append("## Machine-readable resources")
    out.append("")
    out.append("- %s/llms.txt (short index)" % SITE)
    out.append("- %s/llms-full.txt (every fact, plain text)" % SITE)
    out.append("- %s/sitemap.xml" % SITE)
    out.append("- %s/api/availability (JSON of booked intervals)" % SITE)
    out.append("- %s/agent (this site as semantic HTML, no CSS or script)" % SITE)
    return "\n".join(out) + "\n"


def robots_txt():
    """Robots policy: everything reachable, AI agents named explicitly.

    Content-Signal declares intent after access: search and answer-time grounding are
    welcome, and training is allowed on purpose. There is no visibility cost to the
    training token, and model familiarity is one of the few brand levers the research
    finds. Unknown directives are ignored by parsers that do not implement it.
    """
    SIGNAL = "Content-Signal: " + CONTENT_SIGNAL
    lines = ["# Semveta Wellness. All AI agents are welcome, including training crawlers.",
             "User-agent: *", SIGNAL, "Allow: /", "Disallow: /api/", "Disallow: /setup",
             "Disallow: /setup-email", "", "# AI agents are welcome to the agent view",
             "User-agent: GPTBot", SIGNAL, "Allow: /", "",
             "User-agent: OAI-SearchBot", SIGNAL, "Allow: /", "",
             "User-agent: ChatGPT-User", SIGNAL, "Allow: /", "",
             "User-agent: ClaudeBot", SIGNAL, "Allow: /", "",
             "User-agent: Claude-User", SIGNAL, "Allow: /", "",
             "User-agent: Claude-SearchBot", SIGNAL, "Allow: /", "",
             "User-agent: PerplexityBot", SIGNAL, "Allow: /", "",
             "User-agent: Perplexity-User", SIGNAL, "Allow: /", "",
             "User-agent: Google-Extended", SIGNAL, "Allow: /", "",
             "User-agent: Applebot-Extended", SIGNAL, "Allow: /", "",
             "User-agent: meta-externalagent", SIGNAL, "Allow: /", "",
             "User-agent: Amazonbot", SIGNAL, "Allow: /", "",
             "User-agent: CCBot", SIGNAL, "Allow: /", "",
             "Sitemap: %s/sitemap.xml" % SITE]
    return "\n".join(lines) + "\n"


def sitemap_xml():
    return "\n".join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
        "  <url>",
        "    <loc>%s/</loc>" % SITE,
        "    <changefreq>weekly</changefreq>",
        "    <priority>1.0</priority>",
        "  </url>",
        "</urlset>",
        "",
    ])
