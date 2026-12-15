# Discord-Giveaway-Bot

Discord-Giveaways mit Python, persistenten Buttons, SQLite und einem geschützten Webdashboard. Es können mehrere Giveaways parallel laufen; sie werden nach Neustarts wiederhergestellt und automatisch beendet.

## Einrichtung

1. Python 3.11+ installieren, Repository auf den Bot-Server kopieren und eine virtuelle Umgebung einrichten:

   ```sh
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   cp .env.example .env
   ```

2. `.env` ausfüllen:
   - `DISCORD_TOKEN`: Bot-Token (niemals veröffentlichen).
   - `DISCORD_GUILD_ID`: Server-ID, auf der das Dashboard Giveaways anlegt.
   - `giveaway_manager_id`: Discord-Benutzer-ID des Giveaway-Managers. Serveradministratoren sind zusätzlich berechtigt.
   - `giveaway_ping_id`: optionale Rollen-ID, die beim Erstellen gepingt wird; leer lassen, wenn kein Ping gewünscht ist.
   - `giveaway_channel_id`: einziger Kanal, in dem das Slash-Command `/giveaway` funktioniert und Giveaways gepostet werden.
   - `giveaway_log_channel_id`: Textkanal für Ziehungsnachweise. Das Bot-Konto braucht dort Sende- und Dateianhangsrechte.
   - `DASHBOARD_TOKEN`: zufälliges Geheimnis, mindestens 32 Zeichen.

3. Im Discord Developer Portal unter **OAuth2 → URL Generator** die Scopes `bot` und `applications.commands` auswählen und bei **Bot Permissions** `Administrator` aktivieren. Die generierte Einladungs-URL öffnen und den Bot zum Server hinzufügen. Ist der Bot bereits auf dem Server, in **Servereinstellungen → Rollen** der Bot-Rolle die Berechtigung **Administrator** erteilen. Für Rollen-Pings muss `giveaway_ping_id` eine Rollen-ID sein; die Rolle muss erwähnbar sein oder der Bot die Berechtigung zum Erwähnen haben.

4. Lokal starten: `.venv/bin/python bot.py`. Das Webdashboard separat mit `.venv/bin/python dashboard.py` starten. Zugriff auf `/` erfolgt mit `DASHBOARD_TOKEN`.

## systemd und Webserver

Die Units in `systemd/` erwarten einen dedizierten Linux-Benutzer `giveaway`, Repository-Dateien unter `/opt/giveaway-bot` und die gemeinsame `.env` dort. Beispielinstallation:

```sh
sudo useradd --system --home /opt/giveaway-bot --shell /usr/sbin/nologin giveaway
sudo install -d -o giveaway -g giveaway /opt/giveaway-bot/data
# Dateien und .env nach /opt/giveaway-bot kopieren; .env nur für giveaway lesbar machen.
sudo chown -R giveaway:giveaway /opt/giveaway-bot
sudo chmod 600 /opt/giveaway-bot/.env
sudo -u giveaway python3 -m venv /opt/giveaway-bot/.venv
sudo -u giveaway /opt/giveaway-bot/.venv/bin/pip install -r /opt/giveaway-bot/requirements.txt
sudo cp /opt/giveaway-bot/systemd/*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now giveaway-bot giveaway-dashboard
```

Das Dashboard bindet standardmäßig nur an `127.0.0.1:8080` und läuft mit Waitress. Weil Bot und Dashboard dieselbe lokale SQLite-Datenbank verwenden, muss der Dashboard-Dienst auf dem Bot-Host laufen. Der sekundäre Webserver kann darauf als TLS-Reverse-Proxy zugreifen: entweder läuft der Proxy auf demselben Host und verwendet `127.0.0.1:8080`, oder `DASHBOARD_HOST` wird auf die private IP des Bot-Hosts gesetzt und die Firewall erlaubt Port `8080` ausschließlich von der IP des sekundären Webservers. Den öffentlichen Zugriff nur über HTTPS am Reverse-Proxy anbieten und `DASHBOARD_COOKIE_SECURE=true` beibehalten; SQLite-Datei oder Port nicht öffentlich freigeben. `DATABASE_PATH` bei Bedarf in `.env` anpassen und den Datenpfad in beiden Units unter `ReadWritePaths` freigeben. Logs: `journalctl -u giveaway-bot -u giveaway-dashboard -f`.

## Verwendung

- `/giveaway preis:<Text> dauer:<30m|12h|3d> anzahl_gewinner:<1–20>` erstellt ein Giveaway im festgelegten Kanal.
- Buttons erlauben Teilnahme (erneuter Klick meldet ab) und zeigen die Teilnehmerliste.
- `/giveaway_beenden giveaway_id:<ID>` beendet es vorzeitig. Abgelaufene Giveaways werden automatisch gezogen.
- Der Ziehungsnachweis im Log-Kanal enthält die Teilnehmer-IDs, Gewinner und den verwendeten kryptografischen Zufallszahlengenerator als Textdatei.
- Das Dashboard ermöglicht Giveaways zu erstellen und zu beenden. Aktionen werden vom Bot verarbeitet; bei einem Bot-Neustart bleiben sie in SQLite gespeichert.

## Tests

```sh
python3 -m unittest discover -s tests
```