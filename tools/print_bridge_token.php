<?php
declare(strict_types=1);

$mode = $argv[1] ?? '';
if (!in_array($mode, ['demo', 'live'], true)) {
    exit(2);
}

$configPath = dirname(__DIR__) . '/config.php';
if (!is_file($configPath)) {
    exit(2);
}

ob_start();
try {
    $config = require $configPath;
} catch (Throwable $error) {
    ob_end_clean();
    exit(2);
}
ob_end_clean();

if (!is_array($config)) {
    exit(2);
}
$name = $mode === 'live' ? 'live' : 'demo';
$token = $config['bridge_tokens'][$name] ?? ($name === 'demo' ? ($config['bridge_token'] ?? '') : '');
if (!is_string($token) || $token === '') {
    exit(2);
}

fwrite(STDOUT, $token);
