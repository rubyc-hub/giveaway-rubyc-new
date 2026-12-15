<?php
declare(strict_types=1);

$configPath = dirname(__DIR__) . '/private/giveaway-dashboard.php';
if (!is_file($configPath)) {
    http_response_code(500);
    exit('Dashboard-Konfiguration fehlt.');
}

$config = require $configPath;
if (!is_array($config)) {
    http_response_code(500);
    exit('Dashboard-Konfiguration ist ungültig.');
}

foreach (['api_url', 'api_token', 'manager_token', 'viewer_token'] as $key) {
    if (!isset($config[$key]) || !is_string($config[$key]) || strlen($config[$key]) < 32) {
        http_response_code(500);
        exit('Dashboard-Konfiguration ist unvollständig.');
    }
}
if (count(array_unique([
    $config['api_token'],
    $config['manager_token'],
    $config['viewer_token'],
])) !== 3) {
    http_response_code(500);
    exit('API- und Dashboard-Tokens müssen unterschiedlich sein.');
}

$apiUrl = rtrim($config['api_url'], '/');
$parsedApiUrl = parse_url($apiUrl);
if (
    !is_array($parsedApiUrl)
    || ($parsedApiUrl['scheme'] ?? '') !== 'https'
    || empty($parsedApiUrl['host'])
    || isset($parsedApiUrl['user'])
    || isset($parsedApiUrl['pass'])
) {
    http_response_code(500);
    exit('Die Bot-API muss über HTTPS konfiguriert sein.');
}

ini_set('session.use_strict_mode', '1');
ini_set('session.cookie_httponly', '1');
ini_set('session.cookie_secure', '1');
ini_set('session.cookie_samesite', 'Lax');
ini_set('session.use_only_cookies', '1');
session_name('giveaway_dashboard');
session_start();

function h(string $value): string
{
    return htmlspecialchars($value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

function apiRequest(array $config, string $method, string $path, ?array $payload = null): array
{
    if (!function_exists('curl_init')) {
        throw new RuntimeException('Die PHP-cURL-Erweiterung ist auf dem Webhost nicht aktiviert.');
    }

    $url = rtrim($config['api_url'], '/') . $path;
    $headers = ['Authorization: Bearer ' . $config['api_token'], 'Accept: application/json'];
    $options = [
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_CUSTOMREQUEST => $method,
        CURLOPT_HTTPHEADER => $headers,
        CURLOPT_CONNECTTIMEOUT => 5,
        CURLOPT_TIMEOUT => 15,
        CURLOPT_FOLLOWLOCATION => false,
        CURLOPT_SSL_VERIFYPEER => true,
        CURLOPT_SSL_VERIFYHOST => 2,
        CURLOPT_PROTOCOLS => CURLPROTO_HTTPS,
    ];

    if ($payload !== null) {
        $body = json_encode($payload, JSON_THROW_ON_ERROR);
        $headers[] = 'Content-Type: application/json';
        $options[CURLOPT_HTTPHEADER] = $headers;
        $options[CURLOPT_POSTFIELDS] = $body;
    }

    $curl = curl_init($url);
    if ($curl === false) {
        throw new RuntimeException('HTTPS-Verbindung zur Bot-API konnte nicht gestartet werden.');
    }
    curl_setopt_array($curl, $options);
    $response = curl_exec($curl);
    $status = (int) curl_getinfo($curl, CURLINFO_RESPONSE_CODE);
    $curlError = curl_error($curl);
    curl_close($curl);

    if ($response === false) {
        error_log('Giveaway dashboard API transport error: ' . $curlError);
        throw new RuntimeException('Bot-API nicht erreichbar; HTTPS-Verbindung prüfen.');
    }

    $decoded = json_decode($response, true);
    if ($status < 200 || $status >= 300) {
        $detail = is_array($decoded) ? (string) ($decoded['message'] ?? $decoded['error'] ?? '') : '';
        error_log('Giveaway dashboard API HTTP ' . $status . ': ' . substr($response, 0, 1000));
        throw new RuntimeException(
            $status === 401
                ? 'Bot-API lehnt das API-Token ab.'
                : 'Bot-API antwortet mit HTTP ' . $status . ($detail !== '' ? ': ' . $detail : '.')
        );
    }
    if (!is_array($decoded)) {
        throw new RuntimeException('Bot-API hat ungültige JSON-Daten zurückgegeben.');
    }
    return $decoded;
}

function csrfToken(): string
{
    if (!isset($_SESSION['csrf'])) {
        $_SESSION['csrf'] = bin2hex(random_bytes(32));
    }
    return (string) $_SESSION['csrf'];
}

function requireCsrf(): void
{
    $provided = (string) ($_POST['csrf'] ?? '');
    $expected = (string) ($_SESSION['csrf'] ?? '');
    if ($expected === '' || !hash_equals($expected, $provided)) {
        http_response_code(400);
        exit('Ungültige Anfrage (CSRF).');
    }
}

function redirectHome(string $notice = ''): never
{
    header('Location: /' . ($notice !== '' ? '?notice=' . rawurlencode($notice) : ''));
    exit;
}

if ($_SERVER['REQUEST_METHOD'] === 'POST' && ($_POST['action'] ?? '') === 'login') {
    $supplied = (string) ($_POST['token'] ?? '');
    $role = null;
    if (hash_equals($config['manager_token'], $supplied)) {
        $role = 'manager';
    } elseif (hash_equals($config['viewer_token'], $supplied)) {
        $role = 'viewer';
    }
    if ($role === null) {
        $loginError = 'Token ist ungültig.';
    } else {
        session_regenerate_id(true);
        $_SESSION['role'] = $role;
        $_SESSION['csrf'] = bin2hex(random_bytes(32));
        redirectHome();
    }
}

$role = $_SESSION['role'] ?? null;
if ($_SERVER['REQUEST_METHOD'] === 'POST' && $role !== null) {
    requireCsrf();
    try {
        if (($_POST['action'] ?? '') === 'logout') {
            $_SESSION = [];
            session_regenerate_id(true);
            session_destroy();
            redirectHome();
        }
        if ($role !== 'manager') {
            http_response_code(403);
            exit('Nur Giveaway-Manager dürfen diese Aktion ausführen.');
        }
        if (($_POST['action'] ?? '') === 'create') {
            $prize = trim((string) ($_POST['prize'] ?? ''));
            $durationInput = trim((string) ($_POST['duration'] ?? ''));
            $winnerCount = filter_var($_POST['winner_count'] ?? null, FILTER_VALIDATE_INT);
            $characterCount = preg_match_all('/./us', $prize);
            if ($prize === '' || $characterCount === false || $characterCount > 200) {
                throw new InvalidArgumentException('Preis muss 1 bis 200 Zeichen lang sein.');
            }
            if (!preg_match('/^(\d+)\s*([smhd])$/i', $durationInput, $matches)) {
                throw new InvalidArgumentException('Dauer z. B. als 30m, 12h oder 3d angeben.');
            }
            $durationSeconds = (int) $matches[1] * ['s' => 1, 'm' => 60, 'h' => 3600, 'd' => 86400][strtolower($matches[2])];
            if ($durationSeconds < 60 || $durationSeconds > 365 * 86400) {
                throw new InvalidArgumentException('Dauer muss zwischen 1 Minute und 365 Tagen liegen.');
            }
            if ($winnerCount === false || $winnerCount < 1 || $winnerCount > 20) {
                throw new InvalidArgumentException('Anzahl Gewinner muss zwischen 1 und 20 liegen.');
            }
            $created = apiRequest($config, 'POST', '/giveaways', [
                'prize' => $prize,
                'winner_count' => $winnerCount,
                'duration_seconds' => $durationSeconds,
            ]);
            redirectHome('Giveaway #' . (int) ($created['id'] ?? 0) . ' erstellt.');
        }

        if (($_POST['action'] ?? '') === 'end') {
            $giveawayId = filter_var($_POST['giveaway_id'] ?? null, FILTER_VALIDATE_INT);
            if ($giveawayId === false || $giveawayId < 1) {
                throw new InvalidArgumentException('Ungültige Giveaway-ID.');
            }
            apiRequest($config, 'POST', '/giveaways/' . $giveawayId . '/end');
            redirectHome('Giveaway #' . $giveawayId . ' beendet.');
        }

        throw new InvalidArgumentException('Unbekannte Aktion.');
    } catch (InvalidArgumentException | RuntimeException $exception) {
        $actionError = $exception->getMessage();
    } catch (Throwable $exception) {
        error_log('Giveaway dashboard action failed: ' . $exception->getMessage());
        $actionError = 'Aktion fehlgeschlagen. Server- und API-Konfiguration prüfen.';
    }
}

$metrics = null;
$giveaways = [];
$apiError = null;
if ($role !== null) {
    try {
        $metrics = apiRequest($config, 'GET', '/metrics');
        $giveaways = apiRequest($config, 'GET', '/giveaways');
        if (!array_is_list($giveaways)) {
            throw new RuntimeException('Bot-API hat eine ungültige Giveaway-Liste geliefert.');
        }
    } catch (RuntimeException $exception) {
        $apiError = $exception->getMessage();
    }
}

header('Content-Type: text/html; charset=utf-8');
header('X-Content-Type-Options: nosniff');
header('Referrer-Policy: no-referrer');
header("Content-Security-Policy: default-src 'self'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'");
?>
<!doctype html>
<html lang="de">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Discord-Giveaway-Dashboard</title>
    <style>
        body{font:16px system-ui,sans-serif;max-width:1100px;margin:36px auto;padding:0 18px;background:#111827;color:#e5e7eb}
        input,button{padding:10px;margin:4px 0;border-radius:6px;border:1px solid #4b5563}
        input{background:#1f2937;color:white}button{background:#4f46e5;color:white;cursor:pointer}
        table{width:100%;border-collapse:collapse;margin:24px 0}td,th{text-align:left;padding:10px;border-bottom:1px solid #374151}
        .stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px}
        .card{background:#1f2937;padding:18px;border-radius:10px;margin:18px 0}
        .notice{color:#86efac}.error{color:#fca5a5}code{overflow-wrap:anywhere}
    </style>
</head>
<body>
<h1>🎉 Discord-Giveaway-Dashboard</h1>
<?php if (isset($loginError)): ?><p class="error"><?= h($loginError) ?></p><?php endif; ?>
<?php if (isset($actionError)): ?><p class="error"><?= h($actionError) ?></p><?php endif; ?>
<?php if (isset($_GET['notice'])): ?><p class="notice"><?= h((string) $_GET['notice']) ?></p><?php endif; ?>

<?php if ($role === null): ?>
    <div class="card">
        <h2>Anmelden</h2>
        <form method="post">
            <input type="hidden" name="action" value="login">
            <label>Manager- oder Nur-Lesen-Token<br>
                <input type="password" name="token" autocomplete="current-password" required>
            </label><br>
            <button type="submit">Anmelden</button>
        </form>
    </div>
<?php else: ?>
    <p>Angemeldet als: <strong><?= $role === 'manager' ? 'Manager' : 'Nur Lesen' ?></strong></p>
    <?php if ($apiError !== null): ?><p class="error">Bot-API: <?= h($apiError) ?></p><?php endif; ?>
    <?php if ($metrics !== null): ?>
        <div class="stats">
            <div class="card"><strong>Laufende Giveaways</strong><br><?= (int) ($metrics['active_giveaways'] ?? 0) ?></div>
            <div class="card"><strong>Aktive Teilnahmen</strong><br><?= (int) ($metrics['active_entries'] ?? 0) ?></div>
            <div class="card"><strong>Beendete Giveaways</strong><br><?= (int) ($metrics['ended_giveaways'] ?? 0) ?></div>
            <div class="card"><strong>Teilnahmen gesamt</strong><br><?= (int) ($metrics['total_entries'] ?? 0) ?></div>
        </div>
    <?php endif; ?>

    <?php if ($role === 'manager'): ?>
        <div class="card">
            <h2>Giveaway erstellen</h2>
            <form method="post">
                <input type="hidden" name="csrf" value="<?= h(csrfToken()) ?>">
                <input type="hidden" name="action" value="create">
                <label>Preis<br><input name="prize" maxlength="200" required></label><br>
                <label>Dauer (z. B. 30m, 12h, 3d)<br><input name="duration" maxlength="8" required></label><br>
                <label>Anzahl Gewinner (1–20)<br><input type="number" name="winner_count" min="1" max="20" value="1" required></label><br>
                <button type="submit">Erstellen</button>
            </form>
        </div>
    <?php else: ?>
        <p>Nur-Lesen-Zugang: Verwaltungsaktionen sind deaktiviert.</p>
    <?php endif; ?>

    <?php if ($apiError === null): ?>
        <h2>Giveaways</h2>
        <table>
            <thead><tr><th>ID</th><th>Preis</th><th>Gewinner</th><th>Teilnehmer</th><th>Status</th><th>Endet (UTC)</th><th>Aktion</th></tr></thead>
            <tbody>
            <?php if ($giveaways === []): ?>
                <tr><td colspan="7">Noch keine Giveaways.</td></tr>
            <?php else: foreach ($giveaways as $giveaway): ?>
                <tr>
                    <td>#<?= (int) ($giveaway['id'] ?? 0) ?></td>
                    <td><?= h((string) ($giveaway['prize'] ?? '')) ?></td>
                    <td><?= (int) ($giveaway['winner_count'] ?? 0) ?></td>
                    <td><?= (int) ($giveaway['entrant_count'] ?? 0) ?></td>
                    <td><?= h((string) ($giveaway['status'] ?? '')) ?></td>
                    <td><?= isset($giveaway['ends_at']) ? gmdate('Y-m-d H:i', (int) $giveaway['ends_at']) . ' UTC' : '' ?></td>
                    <td><?php if ($role === 'manager' && ($giveaway['status'] ?? '') === 'active'): ?>
                        <form method="post">
                            <input type="hidden" name="csrf" value="<?= h(csrfToken()) ?>">
                            <input type="hidden" name="action" value="end">
                            <input type="hidden" name="giveaway_id" value="<?= (int) ($giveaway['id'] ?? 0) ?>">
                            <button type="submit">Beenden</button>
                        </form>
                    <?php endif; ?></td>
                </tr>
            <?php endforeach; endif; ?>
            </tbody>
        </table>
    <?php endif; ?>

    <form method="post">
        <input type="hidden" name="csrf" value="<?= h(csrfToken()) ?>">
        <input type="hidden" name="action" value="logout">
        <button type="submit">Abmelden</button>
    </form>
<?php endif; ?>
</body>
</html>
