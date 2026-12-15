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

### Mit Plesk/PHP (ohne SSH)

Für den Plesk-Webhost ist **keine Python-App und kein SSH** erforderlich. Verwende `plesk-php/index.php`; PHP-cURL muss in Plesk aktiviert sein (unter **Websites & Domains → PHP-Einstellungen** die Erweiterung cURL/PHP-CURL aktivieren oder MC-Host24 darum bitten). Erforderlich ist PHP 8.1 oder neuer.

1. Im Plesk-Dateimanager den Ordner `plesk-php` öffnen und **nur `index.php` direkt nach `httpdocs/` deiner Dashboard-Domain hochladen**. Dadurch wird die Datei `/httpdocs/index.php`. Keine Bot-Dateien und keine SQLite-Datenbank zum Webhost kopieren.
2. Im Plesk-Dateimanager neben `httpdocs` einen Ordner `private` anlegen. `plesk-php/config.example.php` lokal herunterladen und als `/private/giveaway-dashboard.php` hochladen. Bearbeite die Datei im Plesk-Dateimanager: `api_url` auf `https://api.DEINE-DOMAIN.TLD/api` setzen, das mit dem Rootserver geteilte API-Token eintragen, und separate Manager- und Nur-Lesen-Tokens setzen. Alle drei Tokens müssen unterschiedliche zufällige Werte (mindestens 32 Zeichen) sein. Beschränke die Dateirechte auf den Plesk-Systembenutzer deiner Domain. Die private Datei liegt bewusst außerhalb von `httpdocs`.
3. Die Dashboard-Domain in Plesk mit deinem vorhandenen SSL-Zertifikat betreiben. **Dafür ist kein weiteres Zertifikat erforderlich.** Der Browser spricht weiterhin `https://discord-giveaway-dashboard.rubyc.de/`; die PHP-Datei ruft die Bot-API serverseitig über `BOT_API_URL` und verifiziert deren HTTPS-Zertifikat. Für die API wird ein TLS-Endpunkt am Rootserver benötigt, entweder ein separates Zertifikat/Hostname oder ein Proxy mit gültigem Zertifikat. Das Zertifikat der Dashboard-Domain verschlüsselt nicht automatisch die Verbindung zu einem anderen Server.
4. Im Browser `https://discord-giveaway-dashboard.rubyc.de/` öffnen und mit Manager- oder Nur-Lesen-Token anmelden. Bei „PHP-cURL nicht aktiviert“ die cURL-Erweiterung über Plesk einschalten lassen. Bei API-Verbindungsfehlern `api_url`, DNS, Zertifikat und Rootserver-Firewall prüfen. Die Rootserver-API darf nur über HTTPS erreichbar sein; Port 8090 nicht öffentlich freigeben.

PHP-Konfiguration muss die folgenden Schlüssel als PHP-Array zurückgeben (siehe `plesk-php/config.example.php`):

```php
<?php
return [
    'api_url' => 'https://api.DEINE-DOMAIN.TLD/api',
    'api_token' => 'DASSELBE_API_TOKEN_WIE_AUF_DEM_ROOTSERVER',
    'manager_token' => 'EIGENES_MANAGER_TOKEN',
    'viewer_token' => 'ANDERES_NUR_LESE_TOKEN',
];
```

Diese PHP-Datei bleibt in `/private`, nicht in `httpdocs`. Der Plesk-Webserver stellt die Domain-HTTPS-Verbindung bereit; der Rootserver muss zusätzlich eine gültige HTTPS-API unter dem in `api_url` eingetragenen Hostnamen anbieten.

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