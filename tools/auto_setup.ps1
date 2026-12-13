# Trailwatch Dashboard - one-click setup.
# Double-click "Setup Dashboard.bat" (it runs this file). Safe to run again any time:
#   - finds XAMPP, starts MySQL, and repairs the usual reasons it crashes
#   - creates config.php, the DEMO + LIVE databases and all migrations
#   - asks for the operator password the first time
#   - starts the dashboard and opens the browser
# MySQL always runs on port 3500 (change with -MysqlPort N if you really must).
# Add -ResetPassword to choose a new operator password.
param(
  [switch]$Elevated,
  [switch]$ResetPassword,
  [int]$MysqlPort = 3500          # MySQL port the dashboard uses (XAMPP my.ini is set to this)
)
$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'

$root = Split-Path -Parent $PSScriptRoot
$runtime = Join-Path $root '.runtime'
New-Item -ItemType Directory -Force -Path $runtime | Out-Null
$logFile = Join-Path $runtime 'setup.log'
try { Start-Transcript -Path $logFile -Force | Out-Null } catch {}
. (Join-Path $PSScriptRoot 'setup_helpers.ps1')

$xampp     = 'C:\xampp'
if ($env:TRAILWATCH_XAMPP_ROOT) { $xampp = $env:TRAILWATCH_XAMPP_ROOT }   # testing only
$php       = Join-Path $xampp 'php\php.exe'
$phpIni    = Join-Path $xampp 'php\php.ini'
$mysqld    = Join-Path $xampp 'mysql\bin\mysqld.exe'
$dumpExe   = Join-Path $xampp 'mysql\bin\mysqldump.exe'
$myIni     = Join-Path $xampp 'mysql\bin\my.ini'
$dataDir   = Join-Path $xampp 'mysql\data'
$backupDir = Join-Path $xampp 'mysql\backup'
$errLog    = Join-Path $dataDir 'mysql_error.log'
$outLog    = Join-Path $runtime 'mysqld.out.log'
$errOut    = Join-Path $runtime 'mysqld.err.log'
$setupPhp  = Join-Path $root 'tools\auto_setup.php'
$stamp     = Get-Date -Format 'yyyyMMdd_HHmmss'
$script:dbPass = ''
$script:lastOut = ''

function Step([string]$t) { Write-Host ''; Write-Host "== $t" -ForegroundColor Cyan }
function Ok([string]$t)   { Write-Host "  [OK] $t" -ForegroundColor Green }
function Info([string]$t) { Write-Host "  [..] $t" -ForegroundColor Gray }
function Warn([string]$t) { Write-Host "  [!!] $t" -ForegroundColor Yellow }

function Stop-Setup([string]$msg, [string[]]$hints) {
  Write-Host ''
  Write-Host "SETUP STOPPED: $msg" -ForegroundColor Red
  foreach ($h in $hints) { Write-Host "  - $h" -ForegroundColor Yellow }
  Write-Host ''
  Write-Host "  A full log was saved to: $logFile" -ForegroundColor Gray
  Write-Host '  If you ask for help, send that file.' -ForegroundColor Gray
  try { Stop-Transcript | Out-Null } catch {}
  if ($Elevated) { Read-Host 'Press Enter to close' | Out-Null }
  exit 1
}

function Read-PlainSecret([string]$prompt) {
  $s = Read-Host $prompt -AsSecureString
  $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
  try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) }
  finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
}

function Test-PortOpen([int]$p) {
  $c = New-Object System.Net.Sockets.TcpClient
  try {
    $iar = $c.BeginConnect('127.0.0.1', $p, $null, $null)
    if ($iar.AsyncWaitHandle.WaitOne(800, $false) -and $c.Connected) { $c.EndConnect($iar); return $true }
    return $false
  } catch { return $false } finally { $c.Close() }
}

function Get-PortOwner([int]$p) {
  try {
    $c = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction Stop | Select-Object -First 1
    $proc = Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue
    if ($proc) { $path = ''; try { $path = $proc.Path } catch {}; return ("{0} {1}" -f $proc.ProcessName, $path).Trim() }
    return "process id $($c.OwningProcess)"
  } catch { return $null }
}

function Find-FreePort([int]$avoid) {
  foreach ($c in @(3306, 3307, 3308, 3309, 3310, 3500, 3501, 3502)) {
    if ($c -eq $avoid) { continue }
    if (-not (Test-PortOpen $c) -and -not (Get-PortOwner $c)) { return $c }
  }
  return $null
}

function Invoke-PhpQuiet([string[]]$phpArgs) {
  $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  $script:lastOut = (& $php @phpArgs 2>&1 | ForEach-Object { $_.ToString() }) -join "`n"
  $code = $LASTEXITCODE
  $ErrorActionPreference = $old
  return $code
}

function Invoke-PhpLive([string[]]$phpArgs) {
  $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  & $php @phpArgs 2>&1 | ForEach-Object { Write-Host ('  ' + $_.ToString()) }
  $code = $LASTEXITCODE
  $ErrorActionPreference = $old
  return $code
}

function Test-DbLogin([int]$p) {
  $env:TRAILWATCH_DB_PASS = $script:dbPass
  $code = Invoke-PhpQuiet @($setupPhp, '--check', "--port=$p")
  Remove-Item Env:\TRAILWATCH_DB_PASS -ErrorAction SilentlyContinue
  return $code
}

function Request-Elevation {
  if ($Elevated) { return $false }
  $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
  if ($isAdmin) { return $false }
  Warn 'Windows is blocking MySQL. Restarting this setup as Administrator (click Yes on the Windows prompt)...'
  $argList = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Elevated"
  if ($ResetPassword) { $argList += ' -ResetPassword' }
  $argList += " -MysqlPort $MysqlPort"
  try { Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList $argList; return $true } catch { return $false }
}

function Backup-Once([string]$path) {
  $bak = "$path.bak-$stamp"
  if (-not (Test-Path -LiteralPath $bak)) { Copy-Item -LiteralPath $path -Destination $bak -Force }
}

function Stop-XamppMysql {
  $killed = 0
  foreach ($p in @(Get-Process -Name mysqld -ErrorAction SilentlyContinue)) {
    $pp = ''; try { $pp = $p.Path } catch {}
    if ($pp -and ($pp -notlike "$xampp\*")) { continue }
    try { $p.Kill(); $killed++ } catch {}
  }
  if ($killed -gt 0) { Info "Stopped $killed leftover MySQL process(es)."; Start-Sleep -Seconds 3 }
  Get-ChildItem -LiteralPath $dataDir -Filter '*.pid' -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
}

function Switch-MySqlPort([string]$reason) {
  # The dashboard must use port 3500, so we do NOT move to another port. We stop and say who is in the way.
  $owner = Get-PortOwner $script:port
  $who = 'another program'
  if ($owner) { $who = $owner }
  Stop-Setup "Port $($script:port) is being used by $who, so MySQL cannot start on it." @(
    "Close that program (or stop its Windows service), then run this setup again.",
    "Typical culprits: another MySQL/MariaDB service, another XAMPP/WAMP, Docker.",
    "To see who uses it, run in PowerShell:  Get-NetTCPConnection -LocalPort $($script:port) -State Listen")
}

function Stop-MysqlGraceful([int]$oldPort) {
  # If XAMPP MySQL is running on the OLD port, shut it down cleanly before we change my.ini.
  $admin = Join-Path $xampp 'mysql\bin\mysqladmin.exe'
  if ((Test-Path -LiteralPath $admin) -and (Test-PortOpen $oldPort)) {
    Info "XAMPP MySQL is running on port $oldPort. Shutting it down cleanly first..."
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    & $admin -u root "--port=$oldPort" shutdown 2>&1 | Out-Null
    $ErrorActionPreference = $old
    for ($i = 0; $i -lt 15 -and (Test-PortOpen $oldPort); $i++) { Start-Sleep -Seconds 1 }
  }
  Stop-XamppMysql
}

function Rebuild-MysqlData {
  Stop-XamppMysql
  $oldName = "data_broken_$stamp"
  try { Rename-Item -LiteralPath $dataDir -NewName $oldName -ErrorAction Stop }
  catch { Stop-Setup "I could not move the damaged MySQL data folder: $($_.Exception.Message)" @('Close XAMPP Control Panel completely, then run this setup again.', 'Or restart the PC and run it again.') }
  Info "Damaged data folder kept as C:\xampp\mysql\$oldName (nothing was deleted)."
  if (Test-Path -LiteralPath $backupDir) {
    Copy-Item -LiteralPath $backupDir -Destination $dataDir -Recurse -Force
    Info 'Fresh MySQL data folder created from XAMPP''s own backup folder.'
  } else {
    $installDb = Join-Path $xampp 'mysql\bin\mysql_install_db.exe'
    if (-not (Test-Path -LiteralPath $installDb)) { Stop-Setup 'XAMPP has no mysql\backup folder and no mysql_install_db.exe.' @('Re-install XAMPP (keep the same folder C:\xampp) and run this again.') }
    New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
    & $installDb "--datadir=$dataDir" 2>&1 | ForEach-Object { Write-Host ('  ' + $_.ToString()) }
    Info 'Fresh MySQL data folder created with mysql_install_db.'
  }
  $script:dbPass = ''
}

function Start-XamppMysql {
  $offset = Get-FileLength $errLog
  Remove-Item -LiteralPath $outLog, $errOut -Force -ErrorAction SilentlyContinue
  $p = $null
  $spArgs = @{ FilePath = $mysqld; ArgumentList = @("--defaults-file=$myIni", '--standalone', '--console'); WorkingDirectory = (Split-Path -Parent $mysqld); RedirectStandardOutput = $outLog; RedirectStandardError = $errOut; PassThru = $true }
  if (-not $IsLinux) { $spArgs.WindowStyle = 'Hidden' }   # Windows: hide the console window
  try {
    $p = Start-Process @spArgs
  } catch { return @{ ok = $false; text = $_.Exception.Message; exit = $null } }
  $listen = Get-MyIniPort $myIni
  $opened = $false; $stable = 0
  for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Seconds 1
    if ($p.HasExited) { break }
    if (Test-PortOpen $listen) { $opened = $true; $stable++ } 
    if ($opened -and $stable -ge 5) { return @{ ok = $true; text = ''; exit = $null } }
  }
  $exit = $null
  if ($p.HasExited) { $p.WaitForExit(); $exit = $p.ExitCode } else { try { $p.Kill() } catch {}; Start-Sleep -Seconds 2 }
  Start-Sleep -Seconds 1
  $text = (Read-LogSince $errLog $offset) + "`n" + (Read-LogSince $errOut 0) + "`n" + (Read-LogSince $outLog 0)
  return @{ ok = $false; text = $text; exit = $exit }
}

function Describe-Kind([string]$k) {
  switch ($k) {
    'port'    { return 'another program is already using the MySQL port' }
    'locked'  { return 'an older MySQL process still has the database files locked' }
    'perm'    { return 'Windows is blocking MySQL from its files (needs Administrator)' }
    'corrupt' { return 'the MySQL data files are damaged (usually after a crash or a power-off)' }
    'dll'     { return 'a Windows component (Visual C++ runtime) is missing' }
    default   { return 'no clear message in the MySQL log' }
  }
}

$fixed = @{ kill = $false; port = $false; data = $false; elevate = $false }

function Apply-Fix([string]$kind) {
  # Applies ONE repair. Returns $true if something was changed (so we try starting again).
  if ($kind -eq 'dll') {
    Stop-Setup 'MySQL cannot start because a Windows component is missing.' @('Install "Microsoft Visual C++ Redistributable 2015-2022 (x64)" from microsoft.com, restart the PC, then run this again.')
  }
  if ($kind -eq 'perm' -and -not $fixed.elevate) {
    $fixed.elevate = $true
    if (Request-Elevation) { try { Stop-Transcript | Out-Null } catch {}; exit 0 }
  }
  if ($kind -eq 'port') {
    if (-not $fixed.port) { $fixed.port = $true; Stop-XamppMysql; return $true }   # maybe just a leftover MySQL: stop it and retry
    Switch-MySqlPort 'port blocked'
  }
  if ($kind -eq 'corrupt' -and -not $fixed.data) { Rebuild-MysqlData; $fixed.data = $true; return $true }
  # Generic order: cheap things first.
  if (-not $fixed.kill) { Stop-XamppMysql; $fixed.kill = $true; return $true }
  if (-not $fixed.port -and (Get-PortOwner $script:port)) { Switch-MySqlPort 'something else uses the port' }
  if (-not $fixed.data) { Rebuild-MysqlData; $fixed.data = $true; return $true }
  return $false
}

# ============================================================ START
Clear-Host
Write-Host '=============================================' -ForegroundColor Cyan
Write-Host '  Trailwatch Dashboard - automatic setup' -ForegroundColor Cyan
Write-Host '=============================================' -ForegroundColor Cyan
Write-Host "Project folder: $root"

# ---------- 1. XAMPP ----------
Step 'Checking XAMPP'
foreach ($f in @($php, $mysqld, $myIni, $dumpExe)) {
  if (-not (Test-Path -LiteralPath $f)) {
    Stop-Setup "XAMPP file not found: $f" @('Install XAMPP (the PHP 8.2 version) into C:\xampp, then run this setup again.', 'The dashboard tools expect XAMPP in C:\xampp.')
  }
}
Ok 'XAMPP found in C:\xampp.'

$phpModules = (& $php -m 2>&1 | ForEach-Object { $_.ToString() }) -join "`n"
if ($phpModules -notmatch '(?m)^pdo_mysql\s*$') {
  Warn 'PHP is missing the pdo_mysql extension. Turning it on in php.ini...'
  Backup-Once $phpIni
  if (-not (Enable-PhpExtension $phpIni 'pdo_mysql')) { Stop-Setup 'Could not turn on pdo_mysql in php.ini.' @("Open $phpIni and make sure the line 'extension=pdo_mysql' has no ; in front.") }
  $phpModules = (& $php -m 2>&1 | ForEach-Object { $_.ToString() }) -join "`n"
  if ($phpModules -notmatch '(?m)^pdo_mysql\s*$') { Stop-Setup 'pdo_mysql is still not loading.' @("Check $phpIni for errors.") }
}
Ok 'PHP is ready (pdo_mysql on).'

# ---------- 2. MySQL ----------
$script:port = $MysqlPort
$iniPort = Get-MyIniPort $myIni
if ($iniPort -ne $MysqlPort) {
  Step "Setting XAMPP MySQL to port $MysqlPort (it was $iniPort)"
  Stop-MysqlGraceful $iniPort
  Backup-Once $myIni
  Set-MyIniPort $myIni $MysqlPort
  Ok "my.ini now uses port $MysqlPort. Backup: my.ini.bak-$stamp"
}
Step "Checking MySQL (port $($script:port))"
$ready = $false
for ($attempt = 1; $attempt -le 7 -and -not $ready; $attempt++) {
  if (Test-PortOpen $script:port) {
    $code = Test-DbLogin $script:port
    $tries = 0
    while ($code -eq 22 -and $tries -lt 2) {
      $tries++
      Warn "MySQL on port $($script:port) needs the root password."
      $script:dbPass = Read-PlainSecret '  MySQL root password (press Enter if you never set one)'
      $code = Test-DbLogin $script:port
    }
    if ($code -eq 0) { $ready = $true; Ok "MySQL is running on port $($script:port) and the login works."; break }
    $owner = Get-PortOwner $script:port
    if ($owner) { Warn "Port $($script:port) is used by: $owner" } else { Warn "Port $($script:port) is busy and I cannot log in to it." }
    if ($owner -and $owner -match 'xampp') { Stop-XamppMysql } else { Switch-MySqlPort 'port is used by something that is not XAMPP MySQL' }
    continue
  }

  Info "Starting XAMPP MySQL (try $attempt)..."
  $res = Start-XamppMysql
  if ($res.ok) {
    $code = Test-DbLogin $script:port
    $tries = 0
    while ($code -eq 22 -and $tries -lt 2) {
      $tries++
      Warn 'MySQL started, but root has a password.'
      $script:dbPass = Read-PlainSecret '  MySQL root password'
      $code = Test-DbLogin $script:port
    }
    if ($code -eq 0) { $ready = $true; Ok "MySQL started on port $($script:port)."; break }
    $res = @{ ok = $false; text = ($res.text + "`n" + $script:lastOut); exit = $null }
  }

  $kind = Get-StartFailureKind $res.text $res.exit
  Warn ("MySQL stopped by itself. Reason: " + (Describe-Kind $kind) + '.')
  $errLines = @(($res.text -split "`r?`n") | Where-Object { $_ -match '\[ERROR\]|ERROR' } | Select-Object -Last 5)
  foreach ($l in $errLines) { Write-Host ('       ' + $l.Trim()) -ForegroundColor DarkGray }
  if (-not (Apply-Fix $kind)) { break }
}
if (-not $ready) {
  Stop-Setup 'MySQL would not start, even after the automatic repairs.' @(
    "Open $errLog and look at the last [ERROR] lines.",
    'Close XAMPP Control Panel, restart the PC, and run this setup again.',
    'Send me .runtime\setup.log and I will read exactly what MySQL complained about.')
}

# ---------- 3. Operator password ----------
$opFile = Join-Path $root 'data\operator.json'
$setPassword = $ResetPassword -or (-not (Test-Path -LiteralPath $opFile))
$operatorPassword = $null
if ($setPassword) {
  Step 'Operator password'
  Write-Host '  This is the password you will type on the dashboard login page.' -ForegroundColor Gray
  Write-Host '  The username will be:  operator' -ForegroundColor Gray
  while ($true) {
    $a = Read-PlainSecret '  Choose a password (at least 12 characters)'
    if ($a.Length -lt 12) { Warn 'Too short. Use at least 12 characters (a sentence works well).'; continue }
    $b = Read-PlainSecret '  Type it again'
    if ($a -ne $b) { Warn 'The two passwords are different. Try again.'; continue }
    $operatorPassword = $a; break
  }
}

# ---------- 4. Config + databases + login ----------
Step 'Setting up config, databases and login'
$env:TRAILWATCH_DB_PASS = $script:dbPass
if ($operatorPassword) { $env:TRAILWATCH_OPERATOR_PASSWORD = $operatorPassword }
$setupCode = Invoke-PhpLive @($setupPhp, "--port=$($script:port)")
Remove-Item Env:\TRAILWATCH_DB_PASS -ErrorAction SilentlyContinue
Remove-Item Env:\TRAILWATCH_OPERATOR_PASSWORD -ErrorAction SilentlyContinue
$operatorPassword = $null
if ($setupCode -ne 0) {
  Stop-Setup "Database setup failed (code $setupCode)." @('Read the red/[FAIL] line above - it says what went wrong.', 'Fix that and run Setup Dashboard.bat again. It is safe to repeat.')
}

# ---------- 5. Start the dashboard ----------
Step 'Starting the dashboard'
$webPort = 8000
$sc = Join-Path $root 'server-control.ps1'
if (Test-Path -LiteralPath $sc) {
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $sc -Action restart -ProjectRoot $root 2>&1 | ForEach-Object { Write-Host ('  ' + $_.ToString()) }
  $portFile = Join-Path $runtime 'dashboard-server.port'
  $pp = 0
  if ((Test-Path -LiteralPath $portFile) -and [int]::TryParse((Get-Content -LiteralPath $portFile -Raw).Trim(), [ref]$pp)) { $webPort = $pp }
} else {
  Start-Process -FilePath $php -ArgumentList @('-S', "127.0.0.1:$webPort", '-t', 'public', 'public/router.php') -WorkingDirectory $root -WindowStyle Hidden | Out-Null
  Start-Sleep -Seconds 2
  Start-Process "http://127.0.0.1:$webPort/"
}
$loginUrl = "http://127.0.0.1:$webPort/login.php"
$dashOk = $false
try {
  $r = Invoke-WebRequest -Uri $loginUrl -UseBasicParsing -TimeoutSec 10
  if ($r.Content -match 'Fatal error|Uncaught') { Warn 'The login page loaded with a PHP error. Send me .runtime\setup.log.' }
  else { Ok "Dashboard answers at http://127.0.0.1:$webPort/"; $dashOk = $true }
} catch { Warn "Could not reach the dashboard page yet: $($_.Exception.Message)" }

$opName = 'operator'
try { $j = Get-Content -LiteralPath $opFile -Raw | ConvertFrom-Json; if ($j.username) { $opName = [string]$j.username } } catch {}
Write-Host ''
if ($dashOk) {
  Write-Host '=============================================' -ForegroundColor Green
  Write-Host '  ALL DONE' -ForegroundColor Green
  Write-Host "  Open:      http://127.0.0.1:$webPort/" -ForegroundColor Green
  Write-Host "  Username:  $opName" -ForegroundColor Green
  Write-Host '  Password:  the one you typed in this window' -ForegroundColor Green
  Write-Host '=============================================' -ForegroundColor Green
} else {
  Write-Host '=============================================' -ForegroundColor Yellow
  Write-Host '  DATABASE IS READY, but the web page did not answer yet' -ForegroundColor Yellow
  Write-Host '  Double-click "Launch Dashboard.bat", then open the address it prints.' -ForegroundColor Yellow
  Write-Host "  Username:  $opName   (password = the one you typed)" -ForegroundColor Yellow
  Write-Host '  If the page shows an error, send me .runtime\setup.log' -ForegroundColor Yellow
  Write-Host '=============================================' -ForegroundColor Yellow
}
Write-Host ''
Write-Host '  Next time just double-click "Setup Dashboard.bat" again. It checks MySQL, fixes it if needed, and opens the dashboard.' -ForegroundColor Gray
Write-Host '  MySQL runs in the background, so you do NOT need to press Start in the XAMPP Control Panel.' -ForegroundColor Gray
Write-Host '  Use "Stop Dashboard.bat" to stop the web server.' -ForegroundColor Gray
try { Stop-Transcript | Out-Null } catch {}
if ($Elevated) { Read-Host 'Press Enter to close' | Out-Null }
exit 0
