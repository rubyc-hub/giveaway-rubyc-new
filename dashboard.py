import hmac
import html
import json
import os
import secrets
from datetime import datetime, timezone
from functools import wraps
import urllib.error
import urllib.parse
import urllib.request

from dotenv import load_dotenv

load_dotenv(os.getenv("DOTENV_PATH") or None)

from flask import Flask, abort, redirect, render_template_string, request, session, url_for
from waitress import serve

from dashboard_security import role_for_token
from giveaway_utils import parse_duration


app = Flask(__name__)
viewer_token = os.getenv("DASHBOARD_VIEW_TOKEN", "").strip()
manager_token = os.getenv("DASHBOARD_MANAGER_TOKEN", "").strip()
session_secret = os.getenv("DASHBOARD_SESSION_SECRET", "").strip()
api_token = os.getenv("BOT_API_TOKEN", "").strip()
if min(map(len, (viewer_token, manager_token, session_secret, api_token))) < 32:
    raise RuntimeError(
        "DASHBOARD_VIEW_TOKEN, DASHBOARD_MANAGER_TOKEN, DASHBOARD_SESSION_SECRET, "
        "and BOT_API_TOKEN must each contain at least 32 characters."
    )
if len({viewer_token, manager_token, session_secret, api_token}) != 4:
    raise RuntimeError("Dashboard and API secrets must all be different.")
api_url = os.getenv("BOT_API_URL", "").strip().rstrip("/")
parsed_api_url = urllib.parse.urlsplit(api_url)
if (
    parsed_api_url.scheme != "https"
    or not parsed_api_url.hostname
    or parsed_api_url.username
    or parsed_api_url.password
):
    raise RuntimeError("BOT_API_URL must use HTTPS.")
app.secret_key = session_secret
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
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px}
.card{background:#1f2937;padding:18px;border-radius:10px;margin:18px 0}.error{color:#fca5a5}
</style></head>
<body><h1>🎉 Giveaway-Dashboard</h1>{{ body|safe }}</body></html>
"""

LOGIN = """
<div class="card"><h2>Anmelden</h2>
{% if error %}<p class="error">{{ error }}</p>{% endif %}
<form method="post"><label>Dashboard-Zugangstoken<br><input type="password" name="token" required autocomplete="current-password"></label>
<br><button type="submit">Anmelden</button></form></div>
"""


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, new_url):
        return None


def bot_api(method: str, path: str, payload: dict | None = None):
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Authorization": f"Bearer {api_token}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{api_url}{path}", data=body, headers=headers, method=method)
    opener = urllib.request.build_opener(NoRedirectHandler)
    try:
        with opener.open(req, timeout=15) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        detail = exc.read(2048).decode("utf-8", errors="replace")
        raise RuntimeError(f"Bot-API antwortet mit HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError("Bot-API nicht erreichbar.") from exc


def page(body: str, **context):
    return render_template_string(BASE, body=render_template_string(body, **context))


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("authenticated"):
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


def manager_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if session.get("role") != "manager":
            abort(403, "Diese Aktion ist nur für Giveaway-Manager erlaubt.")
        return view(*args, **kwargs)

    return wrapped


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        supplied = request.form.get("token", "")
        role = role_for_token(supplied, manager_token, viewer_token)
        if role:
            session.clear()
            session["authenticated"] = True
            session["role"] = role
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
    api_error = None
    try:
        giveaways = bot_api("GET", "/giveaways")
        metrics = bot_api("GET", "/metrics")
    except RuntimeError as exc:
        giveaways = []
        metrics = {
            "active_giveaways": 0,
            "ended_giveaways": 0,
            "active_entries": 0,
            "total_entries": 0,
        }
        api_error = str(exc)
    rows = "".join(
        "<tr>"
        f"<td>#{row['id']}</td><td>{html.escape(row['prize'])}</td><td>{row['winner_count']}</td>"
        f"<td>{row['entrant_count']}</td><td>{html.escape(row['status'])}</td>"
        f"<td>{datetime.fromtimestamp(row['ends_at'], tz=timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}</td>"
        f"<td>{row['message_id'] or 'wird veröffentlicht'}</td>"
        f"<td>{'<form method=post action=/giveaways/' + str(row['id']) + '/end><input type=hidden name=csrf value=' + session['csrf'] + '><button>Beenden</button></form>' if row['status'] == 'active' and session['role'] == 'manager' else ''}</td>"
        "</tr>"
        for row in giveaways
    ) or '<tr><td colspan="8">Noch keine Giveaways.</td></tr>'
    create_form = """
<div class="card"><h2>Giveaway erstellen</h2>
<form method="post" action="/giveaways">
<input type="hidden" name="csrf" value="{{ csrf }}">
<label>Preis<br><input name="prize" maxlength="200" required></label><br>
<label>Dauer (z. B. 30m, 12h, 3d)<br><input name="duration" maxlength="8" required></label><br>
<label>Anzahl Gewinner (1–20)<br><input type="number" name="winner_count" min="1" max="20" value="1" required></label><br>
<button type="submit">Erstellen</button></form></div>
"""
    if session["role"] != "manager":
        create_form = '<p>Nur-Lesen-Zugang: Erstellen und Beenden ist deaktiviert.</p>'
    body = """
<p>Giveaways werden vom Bot veröffentlicht und in dieser Liste verwaltet.</p>
<div class="stats">
<div class="card"><strong>Laufende Giveaways</strong><br>{{ metrics.active_giveaways }}</div>
<div class="card"><strong>Aktive Teilnahmen</strong><br>{{ metrics.active_entries }}</div>
<div class="card"><strong>Beendete Giveaways</strong><br>{{ metrics.ended_giveaways }}</div>
<div class="card"><strong>Teilnahmen gesamt</strong><br>{{ metrics.total_entries }}</div>
</div>
{{ create_form|safe }}
<h2>Giveaways</h2><table><thead><tr><th>ID</th><th>Preis</th><th>Gewinner</th><th>Teilnehmer</th>
<th>Status</th><th>Endet (UTC)</th><th>Discord-Nachricht</th><th>Aktion</th></tr></thead><tbody>{{ rows|safe }}</tbody></table>
{% if api_error %}<p class="error">Verbindungsfehler: {{ api_error }}</p>{% endif %}
{% if created %}<p>Giveaway #{{ created }} wurde erstellt.</p>{% endif %}
{% if ended %}<p>Giveaway #{{ ended }} wurde beendet.</p>{% endif %}
<form method="post" action="/logout"><input type="hidden" name="csrf" value="{{ csrf }}"><button>Abmelden</button></form>
"""
    return page(
        body,
        rows=rows,
        create_form=create_form,
        metrics=metrics,
        api_error=api_error,
        csrf=session["csrf"],
        created=request.args.get("created", ""),
        ended=request.args.get("ended", ""),
    )


@app.post("/giveaways")
@manager_required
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
    try:
        result = bot_api(
            "POST",
            "/giveaways",
            {"prize": prize, "winner_count": winner_count, "duration_seconds": duration},
        )
    except RuntimeError as exc:
        abort(502, str(exc))
    return redirect(url_for("index", created=result["id"]))


@app.post("/giveaways/<int:giveaway_id>/end")
@manager_required
def end(giveaway_id: int):
    verify_csrf()
    try:
        bot_api("POST", f"/giveaways/{giveaway_id}/end")
    except RuntimeError as exc:
        abort(502, str(exc))
    return redirect(url_for("index", ended=giveaway_id))


if __name__ == "__main__":
    serve(
        app,
        host=os.getenv("DASHBOARD_HOST", "127.0.0.1"),
        port=int(os.getenv("DASHBOARD_PORT", "8080")),
    )
