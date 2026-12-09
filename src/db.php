<?php
date_default_timezone_set('UTC');

// SF10 reports every 9 to 10 s. 15 s is tight (one lost packet trips it).
const HIKER_LINK_LOST_TIMEOUT_SECONDS = 25;

class DatabaseConnectionException extends RuntimeException {
    public string $host;public int $port;
    public function __construct(string $host,int $port,string $message,?Throwable $previous=null) { $this->host=$host;$this->port=$port;parent::__construct($message,0,$previous); }
}
function database_host(array $profile=[]): string {
    $host=trim((string)(getenv('DB_HOST')?:($profile['db_host']??'127.0.0.1')));
    return $host!==''?$host:'127.0.0.1';
}
function database_port(array $profile=[]): int {
    $value=getenv('DB_PORT');if($value===false||$value==='')$value=$profile['db_port']??3500;
    $port=filter_var($value,FILTER_VALIDATE_INT);
    if($port===false||$port<1||$port>65535)throw new RuntimeException('DB_PORT must be an integer from 1 to 65535.');
    return (int)$port;
}
function mysql_dsn_endpoint(string $dsn,string $host,int $port): string {
    if(!str_starts_with($dsn,'mysql:'))return $dsn;
    $parts=explode(';',substr($dsn,6));$hasHost=false;$hasPort=false;
    foreach($parts as &$part){if(str_starts_with($part,'host=')){$part='host='.$host;$hasHost=true;}elseif(str_starts_with($part,'port=')){$part='port='.$port;$hasPort=true;}}unset($part);
    if(!$hasHost)$parts[]='host='.$host;if(!$hasPort)$parts[]='port='.$port;
    return 'mysql:'.implode(';',$parts);
}
function scratch_db_port_fallback_allowed(string $dsn): bool {
    if(PHP_SAPI!=='cli'||getenv('TRAILWATCH_DB_PORT_LOCKED')==='1')return false;
    if(preg_match('/(?:^|;)dbname=([^;]+)/',$dsn,$m))return $m[1]==='hiker_dashboard_test_codex'||preg_match('/^hiker_dashboard_scratch_[a-f0-9]+$/',$m[1])===1;
    return getenv('TRAILWATCH_DB_PORT_FALLBACK')==='1';
}
function utc_pdo(string $dsn,string $user,string $password,array $options=[]): PDO {
    $host=getenv('DB_HOST')?:'127.0.0.1';$port=database_port();
    if(preg_match('/(?:^|;)host=([^;]+)/',substr($dsn,6),$m)&&!getenv('DB_HOST'))$host=$m[1];
    if(preg_match('/(?:^|;)port=([0-9]+)/',substr($dsn,6),$m)&&!(getenv('DB_PORT')!==false&&getenv('DB_PORT')!==''))$port=(int)$m[1];
    $fallback=scratch_db_port_fallback_allowed($dsn);$ports=$fallback?[3500,3306,3307]:[$port];$ports=array_values(array_unique($ports));$errors=[];static $reportedPort=false;
    $pdoOptions=[PDO::ATTR_TIMEOUT=>2]+$options;if(defined('PDO::MYSQL_ATTR_CONNECT_TIMEOUT'))$pdoOptions[constant('PDO::MYSQL_ATTR_CONNECT_TIMEOUT')]=2;
    foreach($ports as $attemptPort){try{$pdo=new PDO(mysql_dsn_endpoint($dsn,$host,$attemptPort),$user,$password,$pdoOptions);$pdo->exec("SET time_zone = '+00:00'");if($fallback){putenv('DB_PORT='.$attemptPort);$_ENV['DB_PORT']=(string)$attemptPort;if(!$reportedPort){fwrite(STDOUT,"MariaDB connected on port $attemptPort (scratch/test profile).\n");$reportedPort=true;}}return $pdo;}catch(PDOException $e){$detail="MariaDB connection failed at $host:$attemptPort: ".$e->getMessage();$errors[]=$detail;if($fallback)fwrite(STDERR,$detail."\n");}}
    $message=$errors?implode('; ',$errors):"MariaDB connection failed at $host:$port.";
    throw new DatabaseConnectionException((string)$host,(int)$port,$message);
}

function config(): array {
    static $c = null;
    if ($c === null) {
        $file = __DIR__ . '/../config.php';
        if(scratch_test_override_enabled()){
            $candidate=getenv('TRAILWATCH_TEST_CONFIG')?:'';$runtime=realpath(dirname(__DIR__).'/.runtime');$resolved=realpath($candidate);
            if(!$runtime||!$resolved||stripos($resolved,$runtime.DIRECTORY_SEPARATOR)!==0)throw new RuntimeException('Scratch test config must be inside the project .runtime folder.');
            $scratch=require $resolved;$liveName=(string)($scratch['db_profiles']['live']['db_name']??'');
            if(!preg_match('/^hiker_dashboard_scratch_[a-f0-9]+$/',$liveName))throw new RuntimeException('Scratch server LIVE profile must use a disposable scratch database name.');
            return $c=$scratch;
        }
        if (!is_file($file)) throw new RuntimeException('Missing config.php. Copy config.example.php and configure MariaDB.');
        $c = require $file;
    }
    return $c;
}
function mode_file_path(): string {
    if(scratch_test_override_enabled()){$candidate=getenv('TRAILWATCH_TEST_MODE_FILE')?:'';$runtime=realpath(dirname(__DIR__).'/.runtime');$resolved=realpath($candidate);if(!$runtime||!$resolved||stripos($resolved,$runtime.DIRECTORY_SEPARATOR)!==0)throw new RuntimeException('Scratch test mode file must be inside the project .runtime folder.');return $resolved;}
    return dirname(__DIR__) . '/data/mode.json';
}
function scratch_test_override_enabled(): bool { return in_array(PHP_SAPI,['cli','cli-server'],true)&&getenv('TRAILWATCH_SCRATCH_TEST')==='1'; }
function is_disposable_test_database_name(string $name): bool { return $name==='hiker_dashboard_test_codex'||(scratch_test_override_enabled()&&preg_match('/^hiker_dashboard_scratch_[a-f0-9]+$/',$name)===1); }
function parse_active_mode(?string $contents): string {
    if ($contents === null) return 'DEMO';
    $d = json_decode($contents, true);
    return is_array($d) && in_array(($d['mode'] ?? null), ['DEMO','LIVE'], true) ? $d['mode'] : 'DEMO';
}
function active_mode(): string {
    $p = mode_file_path();
    return parse_active_mode(is_file($p) ? file_get_contents($p) : null);
}
function profile_name_for_mode(string $mode): string { return $mode==='LIVE'?'live':'demo'; }
function active_profile_name(): string { return profile_name_for_mode(active_mode()); }
function db_profile(?string $name=null): array {
    $c=config(); $name=$name??active_profile_name();
    if (isset($c['db_profiles'][$name]) && is_array($c['db_profiles'][$name])) return $c['db_profiles'][$name];
    if ($name==='demo' && isset($c['db_name'])) return ['db_host'=>$c['db_host']??'127.0.0.1','db_name'=>$c['db_name'],'db_user'=>$c['db_user']??'root','db_pass'=>$c['db_pass']??''];
    throw new RuntimeException('Database profile is not configured: '.$name);
}
function disposable_test_profile_selected(): bool {
    try { return active_mode()==='DEMO' && is_disposable_test_database_name((string)(db_profile('demo')['db_name']??'')); }
    catch(Throwable $e) { return false; }
}
function require_disposable_test_profile(): void {
    if(active_mode()==='LIVE')throw new RuntimeException('Tests are disabled while LIVE mode is active.');
    if(!disposable_test_profile_selected())throw new RuntimeException('Tests require the dedicated hiker_dashboard_test_codex DEMO profile.');
    if(PHP_SAPI==='cli')putenv('TRAILWATCH_DB_PORT_FALLBACK=1');
}
function simulator_allowed(string $mode): bool { return $mode==='DEMO'; }
function scratch_live_ingest_allowed(string $databaseName): bool {
    return PHP_SAPI==='cli-server'&&scratch_test_override_enabled()&&getenv('TRAILWATCH_ALLOW_SCRATCH_INGEST')==='1'&&preg_match('/^hiker_dashboard_scratch_[a-f0-9]+$/',$databaseName)===1;
}
function bridge_token(): string {
    $c=config(); $name=active_profile_name();
    return (string)($c['bridge_tokens'][$name] ?? ($name==='demo' ? ($c['bridge_token']??'') : ''));
}
function db(): PDO {
    static $connections=[]; $name=active_profile_name();
    if (!isset($connections[$name])) {
        $c=db_profile($name);
        $host=database_host($c);$port=database_port($c);
        $connections[$name]=utc_pdo("mysql:host=$host;port=$port;dbname={$c['db_name']};charset=utf8mb4",$c['db_user'],$c['db_pass'],[
            PDO::ATTR_ERRMODE=>PDO::ERRMODE_EXCEPTION,PDO::ATTR_DEFAULT_FETCH_MODE=>PDO::FETCH_ASSOC,PDO::ATTR_EMULATE_PREPARES=>false,
        ]);
    }
    return $connections[$name];
}
function is_local_remote_addr(?string $address): bool { return in_array($address,['127.0.0.1','::1'],true); }
function local_only_enabled(): bool { return (bool)(config()['local_only'] ?? true); }
function require_local_operator(): void {
    if (local_only_enabled() && !is_local_remote_addr($_SERVER['REMOTE_ADDR'] ?? null)) {
        http_response_code(403); header('Content-Type: application/json; charset=utf-8');
        echo json_encode(['error'=>'operator routes are available only from this computer']); exit;
    }
}
function persist_mode(string $mode): void {
    if (!in_array($mode,['DEMO','LIVE'],true)) throw new InvalidArgumentException('mode must be DEMO or LIVE');
    $path=mode_file_path(); $dir=dirname($path); if(!is_dir($dir)&&!mkdir($dir,0777,true)&&!is_dir($dir))throw new RuntimeException('Could not create local data directory');
    $tmp=$path.'.tmp'; if(file_put_contents($tmp,json_encode(['mode'=>$mode],JSON_PRETTY_PRINT),LOCK_EX)===false||!rename($tmp,$path)){@unlink($tmp);throw new RuntimeException('Could not save dashboard mode');}
}
