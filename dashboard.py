import hmac
import html
import os
import secrets
from datetime import datetime, timezone
from functools import wraps

from dotenv import load_dotenv

load_dotenv()

from flask import Flask, abort, redirect, render_template_string, request, session, url_for
from waitress import serve

import database
from giveaway_utils import parse_duration


app = Flask(__name__)
dashboard_token = os.getenv("DASHBOARD_TOKEN", "")
if len(dashboard_token) < 32:
    raise RuntimeError("Set DASHBOARD_TOKEN to a random secret of at least 32 characters.")
app.secret_key = dashboard_token
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("DASHBOARD_COOKIE_SECURE", "true").lower() == "true",
)

BASE = """
<!doctype html>
<html lang="de">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Giveaway-Dashboard</title>
<style>
body{font:16px system-ui,sans-serif;max-width:1000px;margin:40px auto;padding:0 18px;background:#111827;color:#e5e7eb}
a{color:#93c5fd}input,button{padding:10px;margin:4px 0;border-radius:6px;border:1px solid #4b5563}
input{background:#1f2937;color:white}button{background:#4f46e5;color:white;cursor:pointer}
table{width:100%;border-collapse:collapse;margin:24px 0}td,th{text-align:left;padding:10px;border-bottom:1px solid #374151}
.card{background:#1f2937;padding:18px;border-radius:10px;margin:18px 0}.error{color:#fca5a5}
</style></head>
<body><h1>🎉 Giveaway-Dashboard</h1>{{ body|safe }}</body></html>
"""

LOGIN = """
<div class="card"><h2>Anmelden</h2>
{% if error %}<p class="error">{{ error }}</p>{% endif %}
<form method="post"><label>Dashboard-Token<br><input type="password" name="token" required autocomplete="current-password"></label>
<br><button type="submit">Anmelden</button></form></div>
"""


def page(body: str, **context):
    return render_template_string(BASE, body=render_template_string(body, **context))


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("authenticated"):
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        supplied = request.form.get("token", "")
        if hmac.compare_digest(supplied, dashboard_token):
            session.clear()
            session["authenticated"] = True
            session["csrf"] = secrets.token_urlsafe(32)
            return redirect(url_for("index"))
        error = "Ungültiger Token."
    return page(LOGIN, error=error or "")


@app.post("/logout")
@login_required
def logout():
    verify_csrf()
    session.clear()
    return redirect(url_for("login"))


def verify_csrf():
    supplied = request.form.get("csrf", "")
    if not hmac.compare_digest(supplied, session.get("csrf", "")):
        abort(400, "Ungültige Anfrage (CSRF).")


@app.get("/")
@login_required
def index():
    database.initialize()
    giveaways = database.list_giveaways()
    rows = "".join(
        "<tr>"
        f"<td>#{row['id']}</td><td>{html.escape(row['prize'])}</td><td>{row['winner_count']}</td>"
        f"<td>{row['status']}</td><td>{datetime.fromtimestamp(row['ends_at'], tz=timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}</td>"
        f"<td>{row['message_id'] or 'wird veröffentlicht'}</td>"
        f"<td>{'<form method=post action=/giveaways/' + str(row['id']) + '/end><input type=hidden name=csrf value=' + session['csrf'] + '><button>Beenden</button></form>' if row['status'] == 'active' else ''}</td>"
        "</tr>"
        for row in giveaways
    ) or '<tr><td colspan="7">Noch keine Giveaways.</td></tr>'
    requests_html = "".join(
        f"<tr><td>#{row['id']}</td><td>{html.escape(row['action'])}</td>"
        f"<td>{html.escape(row['status'])}</td><td>{html.escape(row['error'] or '')}</td></tr>"
        for row in database.recent_requests()
    ) or '<tr><td colspan="4">Noch keine Aktionen.</td></tr>'
    body = """
<p>Giveaways werden vom Bot veröffentlicht und in dieser Liste verwaltet.</p>
<div class="card"><h2>Giveaway erstellen</h2>
<form method="post" action="/giveaways">
<input type="hidden" name="csrf" value="{{ csrf }}">
<label>Preis<br><input name="prize" maxlength="200" required></label><br>
<label>Dauer (z. B. 30m, 12h, 3d)<br><input name="duration" maxlength="8" required></label><br>
<label>Anzahl Gewinner (1–20)<br><input type="number" name="winner_count" min="1" max="20" value="1" required></label><br>
<button type="submit">Erstellen</button></form></div>
<h2>Giveaways</h2><table><thead><tr><th>ID</th><th>Preis</th><th>Gewinner</th><th>Status</th>
<th>Endet (UTC)</th><th>Discord-Nachricht</th><th>Aktion</th></tr></thead><tbody>{{ rows|safe }}</tbody></table>
<h2>Letzte Dashboard-Aktionen</h2><table><thead><tr><th>ID</th><th>Aktion</th><th>Status</th><th>Fehler</th></tr></thead>
<tbody>{{ requests_html|safe }}</tbody></table>
<form method="post" action="/logout"><input type="hidden" name="csrf" value="{{ csrf }}"><button>Abmelden</button></form>
"""
    return page(body, rows=rows, requests_html=requests_html, csrf=session["csrf"])


@app.post("/giveaways")
@login_required
def create():
    verify_csrf()
    prize = request.form.get("prize", "").strip()
    duration_text = request.form.get("duration", "").strip()
    try:
        duration = parse_duration(duration_text)
        winner_count = int(request.form.get("winner_count", ""))
    except (ValueError, TypeError):
        abort(400, "Ungültige Dauer oder Gewinneranzahl.")
    if not prize or len(prize) > 200 or not 1 <= winner_count <= 20:
        abort(400, "Preis oder Gewinneranzahl ist ungültig.")
    guild_id = os.getenv("DISCORD_GUILD_ID", "")
    if not guild_id.isdecimal():
        abort(500, "DISCORD_GUILD_ID ist nicht konfiguriert.")
    database.enqueue(
        "create",
        {
            "guild_id": int(guild_id),
            "prize": prize,
            "winner_count": winner_count,
            "duration_seconds": duration,
        },
    )
    return redirect(url_for("index"))


@app.post("/giveaways/<int:giveaway_id>/end")
@login_required
def end(giveaway_id: int):
    verify_csrf()
    if not database.get_giveaway(giveaway_id):
        abort(404)
    database.enqueue("end", {"giveaway_id": giveaway_id})
    return redirect(url_for("index"))


if __name__ == "__main__":
    database.initialize()
    serve(
        app,
        host=os.getenv("DASHBOARD_HOST", "127.0.0.1"),
        port=int(os.getenv("DASHBOARD_PORT", "8080")),
    )
