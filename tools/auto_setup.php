<?php
declare(strict_types=1);
// Trailwatch auto setup (database side). Run by "Setup Dashboard.bat" -> tools/auto_setup.ps1.
// Safe to run again and again: it never deletes data and keeps existing tokens.
//
//   php tools/auto_setup.php --check --port=3306      only test the MySQL login
//   php tools/auto_setup.php --port=3306              full setup
//
// Environment (set by the .ps1, never printed):
//   TRAILWATCH_DB_PASS             MySQL root password (empty on a normal XAMPP)
//   TRAILWATCH_OPERATOR_PASSWORD   new operator password (min 12 characters)
//   TRAILWATCH_OPERATOR_USER       operator username (default: operator)
//
// Exit codes: 0 ok, 20 pdo_mysql missing, 21 cannot connect, 22 access denied,
//             30 operator password needed, 31 password too short, 40 database setup failed, 50 verification failed

if (PHP_SAPI !== 'cli') { fwrite(STDERR, "Run this from the command line.\n"); exit(2); }
$root = dirname(__DIR__);
$opts = getopt('', ['port:', 'host:', 'check']);
$host = (string)($opts['host'] ?? '127.0.0.1');
$port = (int)($opts['port'] ?? 3306);
$rootUser = 'root';
$rootPass = (string)(getenv('TRAILWATCH_DB_PASS') ?: '');

function say(string $tag, string $msg): void { echo "  [$tag] $msg\n"; }
function quit(int $code, string $tag, string $msg): void { say($tag, $msg); exit($code); }

if (!extension_loaded('pdo_mysql')) quit(20, 'FAIL', 'PHP extension pdo_mysql is not enabled (check C:\\xampp\\php\\php.ini).');

function admin_pdo(string $host, int $port, string $user, string $pass, ?string $db = null): PDO {
    $dsn = "mysql:host=$host;port=$port;charset=utf8mb4" . ($db !== null ? ";dbname=$db" : '');
    $o = [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION, PDO::ATTR_TIMEOUT => 4, PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC];
    if (defined('PDO::MYSQL_ATTR_READ_TIMEOUT')) $o[constant('PDO::MYSQL_ATTR_READ_TIMEOUT')] = 5; // a non-MySQL program on the port must not hang us
    return new PDO($dsn, $user, $pass, $o);
}
// Does the port really speak MySQL? (A MySQL server talks first; anything else is silent or sends other bytes.)
function probe_mysql(string $host, int $port): string {
    $fp = @stream_socket_client("tcp://$host:$port", $en, $es, 3);
    if (!$fp) return 'closed';
    stream_set_timeout($fp, 3);
    $data = @fread($fp, 5);
    fclose($fp);
    if ($data === false || strlen($data) < 5) return 'silent';
    $proto = ord($data[4]);
    return ($proto === 10 || $proto === 255) ? 'mysql' : 'other';
}
function connect_or_quit(string $host, int $port, string $user, string $pass): PDO {
    $probe = probe_mysql($host, $port);
    if ($probe === 'closed') quit(21, 'FAIL', "Nothing is listening on $host:$port.");
    if ($probe !== 'mysql') quit(21, 'FAIL', "Something is listening on port $port, but it is not MySQL.");
    try { return admin_pdo($host, $port, $user, $pass); }
    catch (PDOException $e) {
        $driver = (int)($e->errorInfo[1] ?? 0);
        if ($driver === 1045 || $driver === 1698) quit(22, 'FAIL', "MySQL on port $port refused the login for '$user' (wrong or missing password).");
        quit(21, 'FAIL', "Cannot connect to MySQL at $host:$port. " . $e->getMessage());
    }
}

$pdo = connect_or_quit($host, $port, $rootUser, $rootPass);
$version = (string)$pdo->query('SELECT VERSION()')->fetchColumn();
if (isset($opts['check'])) quit(0, 'OK', "MySQL login works on port $port (server $version).");
say('OK', "Connected to MySQL/MariaDB $version on port $port.");

// ---------- config.php ----------
$cfgPath = $root . '/config.php';
$old = [];
if (is_file($cfgPath)) {
    $saveHost = getenv('DB_HOST'); $savePort = getenv('DB_PORT'); putenv('DB_HOST'); putenv('DB_PORT');
    try { $loaded = (static function (string $f) { return require $f; })($cfgPath); if (is_array($loaded)) $old = $loaded; } catch (Throwable $e) { $old = []; }
    if ($saveHost !== false) putenv("DB_HOST=$saveHost");
    if ($savePort !== false) putenv("DB_PORT=$savePort");
}
function keep_token($value): ?string {
    $v = is_string($value) ? trim($value) : '';
    return ($v === '' || str_starts_with($v, 'replace-with')) ? null : $v;
}
$demoToken = keep_token($old['bridge_tokens']['demo'] ?? null) ?? bin2hex(random_bytes(16));
$liveToken = keep_token($old['bridge_tokens']['live'] ?? null) ?? bin2hex(random_bytes(16));
$ingestToken = keep_token($old['ingest_token'] ?? null) ?? bin2hex(random_bytes(16));
$localOnly = array_key_exists('local_only', $old) ? (bool)$old['local_only'] : true;
$extra = array_diff_key($old, array_flip(['db_profiles', 'bridge_tokens', 'ingest_token', 'local_only']));

// Keep a working config untouched.
$configOk = false;
if ($old) {
    foreach (['demo', 'live'] as $name) {
        $p = $old['db_profiles'][$name] ?? null;
        if (!is_array($p)) { $configOk = false; break; }
        $configOk = ((int)($p['db_port'] ?? 0) === $port) && (($p['db_user'] ?? '') === $rootUser) && (string)($p['db_pass'] ?? '') === $rootPass
            && (string)($p['db_name'] ?? '') === ($name === 'live' ? 'hiker_dashboard_live' : 'hiker_dashboard_test_codex');
        if (!$configOk) break;
    }
    $configOk = $configOk && keep_token($old['bridge_tokens']['demo'] ?? null) !== null && keep_token($old['bridge_tokens']['live'] ?? null) !== null;
}
if ($configOk) {
    say('OK', 'config.php already matches this MySQL (kept as it is).');
} else {
    $u = var_export($rootUser, true); $pw = var_export($rootPass, true);
    $text = "<?php\n// Created by tools/auto_setup.php. Keep passwords and tokens local; config.php is git-ignored.\nreturn [\n    'db_profiles' => [\n"
        . "        'demo' => ['db_host'=>getenv('DB_HOST')?:'127.0.0.1','db_port'=>(int)(getenv('DB_PORT')?:$port),'db_name'=>'hiker_dashboard_test_codex','db_user'=>$u,'db_pass'=>$pw],\n"
        . "        'live' => ['db_host'=>getenv('DB_HOST')?:'127.0.0.1','db_port'=>(int)(getenv('DB_PORT')?:$port),'db_name'=>'hiker_dashboard_live','db_user'=>$u,'db_pass'=>$pw],\n"
        . "    ],\n    // Independent secrets. The LIVE bridge must present the LIVE token in X-Bridge-Token.\n"
        . "    'bridge_tokens' => ['demo'=>" . var_export($demoToken, true) . ",'live'=>" . var_export($liveToken, true) . "],\n"
        . "    'ingest_token' => " . var_export($ingestToken, true) . ",\n"
        . "    'local_only' => " . ($localOnly ? 'true' : 'false') . ",\n";
    foreach ($extra as $k => $v) $text .= '    ' . var_export($k, true) . ' => ' . var_export($v, true) . ",\n";
    $text .= "];\n";
    if (is_file($cfgPath)) { $bak = $cfgPath . '.bak-' . date('Ymd_His'); copy($cfgPath, $bak); say('INFO', 'Old config.php saved as ' . basename($bak)); }
    $tmp = $cfgPath . '.tmp';
    if (file_put_contents($tmp, $text, LOCK_EX) === false || !rename($tmp, $cfgPath)) { @unlink($tmp); quit(40, 'FAIL', 'Could not write config.php.'); }
    say('OK', "config.php written (MySQL port $port).");
}

// ---------- tool runner (uses the project's own setup/migrate/backup tools) ----------
$childEnv = array_merge(getenv(), ['DB_HOST' => $host, 'DB_PORT' => (string)$port, 'TRAILWATCH_DB_PORT_LOCKED' => '1']);
function run_tool(string $root, array $args, array $env): array {
    $cmd = array_merge([PHP_BINARY, $root . DIRECTORY_SEPARATOR . 'tools' . DIRECTORY_SEPARATOR . $args[0]], array_slice($args, 1));
    $proc = proc_open($cmd, [0 => ['pipe', 'r'], 1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes, $root, $env);
    if (!is_resource($proc)) return [1, 'could not start ' . $args[0]];
    fclose($pipes[0]);
    $o = stream_get_contents($pipes[1]); fclose($pipes[1]);
    $e = stream_get_contents($pipes[2]); fclose($pipes[2]);
    return [proc_close($proc), trim($o . "\n" . $e)];
}
function table_count(PDO $pdo, string $db, string $table): int {
    $q = $pdo->prepare('SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=? AND table_name=?'); $q->execute([$db, $table]); return (int)$q->fetchColumn();
}
function row_count(PDO $pdo, string $db, string $table): int {
    return table_count($pdo, $db, $table) ? (int)$pdo->query("SELECT COUNT(*) FROM `$db`.`$table`")->fetchColumn() : 0;
}

$profiles = ['demo' => 'hiker_dashboard_test_codex', 'live' => 'hiker_dashboard_live'];
foreach ($profiles as $profile => $db) {
    $label = strtoupper($profile);
    $existed = table_count($pdo, $db, 'hiker_nodes') > 0;
    $hasData = $existed && (row_count($pdo, $db, 'uplink_packets') > 0 || row_count($pdo, $db, 'hiker_nodes') > 0 && $profile === 'live');
    if (!$existed) {
        [$code, $log] = run_tool($root, ['setup_db.php', "--profile=$profile"], $childEnv);
        if ($code !== 0) { say('FAIL', "Creating the $label database failed:\n$log"); exit(40); }
        say('OK', "$label database '$db' created.");
    } else {
        say('OK', "$label database '$db' already exists (data kept).");
    }
    if ($profile === 'live' && $existed && $hasData) {
        [$code, $log] = run_tool($root, ['backup_db.php', '--profile=live'], $childEnv);
        if ($code !== 0) { say('WARN', "LIVE already has data and the backup failed, so LIVE migrations were SKIPPED to protect it:\n$log"); continue; }
        say('OK', 'LIVE backup saved first: ' . $log);
    }
    $args = ['migrate_db.php', "--profile=$profile"];
    if ($profile === 'live') $args[] = '--allow-live-schema';
    [$code, $log] = run_tool($root, $args, $childEnv);
    if ($code !== 0) { say('FAIL', "Migrating the $label database failed:\n$log"); exit(40); }
    say('OK', "$label database is up to date (migrations applied).");
}

// ---------- operator login ----------
$dataDir = $root . '/data';
if (!is_dir($dataDir) && !mkdir($dataDir, 0777, true) && !is_dir($dataDir)) quit(40, 'FAIL', 'Could not create the data folder.');
$opPath = $dataDir . '/operator.json';
$opPass = (string)(getenv('TRAILWATCH_OPERATOR_PASSWORD') ?: '');
$opUser = trim((string)(getenv('TRAILWATCH_OPERATOR_USER') ?: ''));
if ($opPass !== '') {
    if (strlen($opPass) < 12) quit(31, 'FAIL', 'Operator password must be at least 12 characters.');
    if ($opUser === '' && is_file($opPath)) { $prev = json_decode((string)file_get_contents($opPath), true); if (is_array($prev) && !empty($prev['username'])) $opUser = (string)$prev['username']; }
    if ($opUser === '') $opUser = 'operator';
    $payload = json_encode(['username' => $opUser, 'password_hash' => password_hash($opPass, PASSWORD_DEFAULT)], JSON_PRETTY_PRINT | JSON_THROW_ON_ERROR) . "\n";
    $tmp = $opPath . '.tmp';
    if (file_put_contents($tmp, $payload, LOCK_EX) === false || !rename($tmp, $opPath)) { @unlink($tmp); quit(40, 'FAIL', 'Could not save the operator login.'); }
    say('OK', "Operator login saved (username: $opUser). The password is stored only as a hash.");
} elseif (!is_file($opPath)) {
    quit(30, 'FAIL', 'No operator password yet.');
} else {
    $prev = json_decode((string)file_get_contents($opPath), true);
    say('OK', 'Operator login already set (username: ' . (is_array($prev) ? ($prev['username'] ?? 'operator') : 'operator') . ').');
}
$modePath = $dataDir . '/mode.json';
if (!is_file($modePath)) { file_put_contents($modePath, json_encode(['mode' => 'DEMO'], JSON_PRETTY_PRINT)); say('OK', 'Dashboard mode set to DEMO (switch to LIVE in Settings when you are ready).'); }

// ---------- verify ----------
$files = glob($root . '/sql/migrations/*.sql') ?: [];
foreach ($profiles as $profile => $db) {
    try {
        $c = admin_pdo($host, $port, $rootUser, $rootPass, $db);
        $tables = (int)$c->query('SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE()')->fetchColumn();
        $applied = (int)$c->query('SELECT COUNT(*) FROM schema_migrations')->fetchColumn();
        say($applied >= count($files) ? 'OK' : 'WARN', strtoupper($profile) . ": $tables tables, $applied of " . count($files) . ' migrations recorded.');
        if ($tables < 15) quit(50, 'FAIL', strtoupper($profile) . ' database looks incomplete.');
    } catch (Throwable $e) { quit(50, 'FAIL', 'Verification failed for ' . $db . ': ' . $e->getMessage()); }
}
say('OK', 'Database side is ready.');
exit(0);
