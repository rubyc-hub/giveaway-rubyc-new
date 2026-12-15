# Discord-Giveaway-Bot

Python-Bot für mehrere gleichzeitige, persistente Discord-Giveaways. Das Webdashboard läuft auf einem getrennten Host und spricht den Bot über eine authentifizierte HTTPS-API an. SQLite-Backups werden täglich per systemd-Timer erzeugt.

## Einmalige Vorbereitung

- Auf Debian/Ubuntu beiden Hosts nötige Pakete installieren und die Python-Version prüfen:

  ```sh
  sudo apt update
  sudo apt install -y python3 python3-venv python3-pip git nginx
  python3 --version
  ```

  Python muss mindestens 3.11 sein; systemd ist auf den Server-Installationen üblicherweise bereits vorhanden.
- Erzeuge **drei verschiedene Geheimnisse** (Manager-Token, Nur-Lesen-Token, Dashboard-Session-Secret) und ein API-Token mit je mindestens 32 Zeichen:

  ```sh
  python3 -c 'import secrets; print(secrets.token_urlsafe(48))'
  ```

- API-Token auf Bot- und Dashboard-Host identisch eintragen; die übrigen Dashboard-Tokens nur auf dem Dashboard-Host speichern. Discord-Token und SQLite-Datei bleiben ausschließlich auf dem Bot-Host.
- Im Discord Developer Portal unter **OAuth2 → URL Generator** die Scopes `bot` und `applications.commands` sowie **Bot Permissions → Administrator** auswählen. Bot hinzufügen. Für einen bereits eingeladenen Bot: **Servereinstellungen → Rollen → Bot-Rolle → Administrator** aktivieren.
- `giveaway_manager_id` ist die Benutzer-ID des Giveaway-Managers; Serveradministratoren sind ebenfalls berechtigt. `giveaway_ping_id` ist optional eine Rollen-ID. Für den Bot-Kanal werden die IDs aus `.env.example` benötigt. `DISCORD_GUILD_ID` ist der Server, in dem Dashboard-Giveaways erstellt werden.

## Bot-Host installieren

Im Folgenden `rubyc-hub/giveaway-rubyc-new` und Hostnamen/IPs durch deine Werte ersetzen:

```sh
sudo useradd --system --home /opt/giveaway-bot --shell /usr/sbin/nologin giveaway
sudo git clone --branch feat/dashboard-remote-api-backups https://github.com/rubyc-hub/giveaway-rubyc-new.git /opt/giveaway-bot
sudo chown -R giveaway:giveaway /opt/giveaway-bot
sudo install -d -m 750 -o giveaway -g giveaway /opt/giveaway-bot/data
sudo install -d -m 700 -o giveaway -g giveaway /var/backups/giveaway-bot
sudo -u giveaway python3 -m venv /opt/giveaway-bot/.venv
sudo -u giveaway /opt/giveaway-bot/.venv/bin/pip install -r /opt/giveaway-bot/requirements.txt
sudo install -o giveaway -g giveaway -m 600 /dev/null /opt/giveaway-bot/.env
sudoedit /opt/giveaway-bot/.env
```

In der Bot-`.env` eintragen: `DISCORD_TOKEN`, `DISCORD_GUILD_ID`, `giveaway_manager_id`, `giveaway_ping_id`, `giveaway_channel_id`, `giveaway_log_channel_id`, `BOT_API_TOKEN`, `BOT_API_HOST`, `BOT_API_PORT`, `BOT_API_TLS_CERT`, `BOT_API_TLS_KEY`, `DATABASE_PATH`, `BACKUP_DIR`, `BACKUP_RETENTION_DAYS` und `LOG_LEVEL`. Der Standard `BOT_API_HOST=127.0.0.1` ist für einen TLS-Reverse-Proxy auf dem Bot-Host gedacht. Alternativ kann die API direkt TLS bedienen: private IP als `BOT_API_HOST` konfigurieren, Zertifikat/Key als `BOT_API_TLS_CERT`/`BOT_API_TLS_KEY` setzen und den Port per Firewall nur für den Dashboard-Host erlauben. Die API verweigert unverschlüsselte Nicht-Loopback-Bindings.

```sh
sudo cp /opt/giveaway-bot/systemd/giveaway-bot.service /opt/giveaway-bot/systemd/giveaway-backup.service /opt/giveaway-bot/systemd/giveaway-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now giveaway-bot.service giveaway-backup.timer
sudo systemctl list-timers giveaway-backup.timer
```

Für den Standard-Loopback-Betrieb muss ein TLS-Reverse-Proxy auf dem Bot-Host `https://bot-api.example.com/api/` auf `http://127.0.0.1:8090/api/` weiterleiten. Verwende ein gültiges Zertifikat für `bot-api.example.com` und erlaube den API-Zugriff in der Firewall nur vom Dashboard-Host. Beispiel-Nginx-Location innerhalb deines TLS-`server`-Blocks:

```nginx
server {
   listen 443 ssl;
   server_name bot-api.example.com;
   ssl_certificate /etc/letsencrypt/live/bot-api.example.com/fullchain.pem;
   ssl_certificate_key /etc/letsencrypt/live/bot-api.example.com/privkey.pem;

   location /api/ {
       allow DASHBOARD_HOST_IP;
       deny all;
       proxy_set_header Host $host;
       proxy_set_header Authorization $http_authorization;
       proxy_pass http://127.0.0.1:8090/api/;
   }
}
```

`DASHBOARD_HOST_IP` durch die feste öffentliche oder VPN-IP des Dashboard-Hosts ersetzen. Das TLS-Zertifikat des Dashboard-Frontend-Webservers verschlüsselt nicht automatisch die Verbindung zwischen den Hosts: die API braucht ebenfalls einen gültigen TLS-Endpunkt. Alternativ `BOT_API_TLS_CERT`/`BOT_API_TLS_KEY` am Bot setzen und den API-Port ausschließlich von der Dashboard-IP zulassen.

Für einen eigenen API-Hostnamen muss dessen DNS auf den Bot-Host zeigen und ein gültiges Zertifikat vorhanden sein. Mit Certbot/Nginx lässt sich dies z. B. nach Einrichtung des HTTP-vHosts beziehen:

```sh
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d bot-api.example.com
sudo nginx -t && sudo systemctl reload nginx
```

## Separaten Dashboard-Host installieren

### Mit Plesk (ohne SSH)

Voraussetzung ist, dass dein Plesk-Tarif **Python-Unterstützung / Python App** anbietet. In Plesk für die Domain unter **Websites & Domains → Python** die Python-Anwendung aktivieren und Python 3.11+ auswählen. Wenn die Python-Option fehlt, muss MC-Host24 sie für deinen Tarif freischalten; ohne Python-App-Unterstützung kann Plesk dieses Flask-Dashboard nicht ausführen.

1. Im Plesk-Dateimanager die Repository-Dateien auf dem **Dashboard-Host** in ein Anwendungsverzeichnis hochladen, beispielsweise `giveaway-dashboard`. Nicht auf dem Bot-Host installieren und nicht die Bot-`.env` übertragen. Das Verzeichnis möglichst außerhalb des öffentlich ausgelieferten `httpdocs` anlegen; wenn Plesk das nicht zulässt, die Anwendung in einem Unterverzeichnis anlegen und den Zugriff auf `.env`, Python-Dateien und virtuelle Umgebung durch Webserver-Regeln sperren.
2. Unter **Websites & Domains → Python** als Anwendungsstamm das Verzeichnis wählen, als Startup-Datei `dashboard.py` und als WSGI-Einstiegspunkt `app` eintragen. Im Plesk-Dialog **Requirements installieren** ausführen lassen (`requirements.txt` liegt im Anwendungsstamm) und anschließend **App neu starten**. Plesk stellt den Python-Prozess bereit; die systemd-Unit `giveaway-dashboard.service` ist auf diesem Host nicht erforderlich.
3. Lege im Plesk-Dateimanager eine private Env-Datei außerhalb von `httpdocs` an, z. B. `private/dashboard.env`. Trage dort `BOT_API_URL=https://bot-api.example.com/api`, das mit dem Bot-Host geteilte `BOT_API_TOKEN` und voneinander verschiedene `DASHBOARD_MANAGER_TOKEN`, `DASHBOARD_VIEW_TOKEN` und `DASHBOARD_SESSION_SECRET` ein. Lege zusätzlich `DASHBOARD_HOST=127.0.0.1`, `DASHBOARD_PORT=8080` und `DASHBOARD_COOKIE_SECURE=true` fest. Keine `DISCORD_TOKEN`- oder `DATABASE_PATH`-Werte auf den Dashboard-Host kopieren. In den Python-App-Einstellungen die Umgebungsvariable `DOTENV_PATH` auf den vollständigen Pfad dieser Datei setzen, etwa `/var/www/vhosts/DEINE-DOMAIN/private/dashboard.env`. Zugriff auf die Env-Datei auf den Plesk-Systembenutzer der Domain beschränken.
4. In der Plesk-Hostingkonfiguration den Domain-Webroot per HTTPS auf die von Plesk verwaltete Python-App routen. Das Domain-Zertifikat schützt die Verbindung zwischen Browser und Dashboard. Für die API-Verbindung vom Dashboard zum Bot ist zusätzlich ein gültiges Zertifikat für `bot-api.example.com` nötig; die Einrichtung der Bot-API und ihres TLS-Reverse-Proxys steht oben. Nach dem Speichern die Python-App neu starten und im Plesk-App-Log auf Import- oder Konfigurationsfehler prüfen.

Plesk-Bezeichnungen und freigeschaltete Funktionen unterscheiden sich nach Provider und Tarif. Wenn kein Feld für `DOTENV_PATH` oder keine Python-App-Einstellungen verfügbar sind, frage MC-Host24 nach Python-App-Unterstützung und konfigurierbaren Umgebungsvariablen. Secrets nicht in öffentlich erreichbare Dateien oder Browser-JavaScript schreiben.

### Mit Shell-Zugriff

Auf dem **anderen** Server:

```sh
sudo useradd --system --home /opt/giveaway-dashboard --shell /usr/sbin/nologin giveaway
sudo git clone --branch feat/dashboard-remote-api-backups https://github.com/rubyc-hub/giveaway-rubyc-new.git /opt/giveaway-dashboard
sudo chown -R giveaway:giveaway /opt/giveaway-dashboard
sudo -u giveaway python3 -m venv /opt/giveaway-dashboard/.venv
sudo -u giveaway /opt/giveaway-dashboard/.venv/bin/pip install -r /opt/giveaway-dashboard/requirements.txt
sudo install -o giveaway -g giveaway -m 600 /dev/null /opt/giveaway-dashboard/.env
sudoedit /opt/giveaway-dashboard/.env
```

In dieser `.env` **keinen** `DISCORD_TOKEN` und keinen `DATABASE_PATH` eintragen. Setze `BOT_API_URL=https://bot-api.example.com/api`, das mit dem Bot-Host geteilte `BOT_API_TOKEN`, separate `DASHBOARD_MANAGER_TOKEN`, `DASHBOARD_VIEW_TOKEN` und `DASHBOARD_SESSION_SECRET` sowie `DASHBOARD_HOST=127.0.0.1`, `DASHBOARD_PORT=8080` und `DASHBOARD_COOKIE_SECURE=true`.

```sh
sudo cp /opt/giveaway-dashboard/systemd/giveaway-dashboard.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now giveaway-dashboard.service
```

Den vorhandenen zertifizierten Webserver per HTTPS-Reverse-Proxy auf `http://127.0.0.1:8080` konfigurieren. Die Verbindung **vom Dashboard zum Bot** muss ebenfalls HTTPS mit Zertifikatsprüfung verwenden; das Frontend-Zertifikat allein verschlüsselt diesen API-Verkehr nicht. Nur `DASHBOARD_MANAGER_TOKEN` darf Giveaways erstellen/beenden; `DASHBOARD_VIEW_TOKEN` ist Nur-Lesen. Beide Rollen sehen Kennzahlen und Giveaway-Listen. Zugangstokens getrennt und nicht öffentlich speichern.

Beispiel-Nginx-Location im HTTPS-`server`-Block des Dashboard-Hosts:

```nginx
location / {
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_pass http://127.0.0.1:8080;
}
```

## Verwendung und Betrieb

- `/giveaway preis:<Text> dauer:<30m|12h|3d> anzahl_gewinner:<1–20>` erstellt ein Giveaway im festgelegten Kanal. Teilnahme- und Teilnehmerlisten-Buttons stehen im Embed.
- `/giveaway_beenden giveaway_id:<ID>` beendet ein Giveaway. Abgelaufene Giveaways werden automatisch gezogen; der Log-Kanal erhält Gewinner, Teilnehmer-IDs und Ziehungsnachweis.
- Das Dashboard zeigt laufende/beendete Giveaways, Teilnehmerzahlen und Gesamtkennzahlen. Manager können erstellen/beenden; Nur-Lesen-Zugänge sehen keine Verwaltungsaktionen.
- `giveaway-backup.timer` sichert die SQLite-Datenbank täglich konsistent und behält standardmäßig 30 Tage. Prüfen: `sudo systemctl status giveaway-backup.timer` und `sudo journalctl -u giveaway-backup.service`.
- Logs: `sudo journalctl -u giveaway-bot -f` bzw. `sudo journalctl -u giveaway-dashboard -f`.
- Auf beiden Hosts im Repository-Verzeichnis aktualisieren: `sudo -u giveaway git pull` und danach bei Bedarf `sudo systemctl restart giveaway-bot` bzw. `sudo systemctl restart giveaway-dashboard`.

## Tests

```sh
python3 -m unittest discover -s tests -v
```