# Helper functions for tools\auto_setup.ps1 (kept separate so they can be tested on their own).
# Plain ASCII on purpose. Works in Windows PowerShell 5.1.

function Get-StartFailureKind {
  # Looks at what MySQL printed (and its exit code) and says WHY it died.
  param([string]$Text, $ExitCode)
  if ($null -ne $ExitCode) {
    $dllCodes = @([int64]-1073741515, [int64]3221225781, [int64]-1073741701, [int64]3221225595)
    if ($dllCodes -contains [int64]$ExitCode) { return 'dll' }
  }
  if ([string]::IsNullOrWhiteSpace($Text)) { return 'unknown' }
  if ($Text -match "Address already in use|already have another mysqld server running on port|Bind on TCP/IP port|Only one usage of each socket address") { return 'port' }
  if ($Text -match "Unable to lock .*ibdata1|Can't lock aria control file|Another process with pid|being used by another process|Unable to lock .*ib_logfile") { return 'locked' }
  if ($Text -match "Permission denied|Access is denied|errno: 13\b|errno: 5\b|Can't create/write to file") { return 'perm' }
  if ($Text -match "Aria recovery failed|aria_log|Database page corruption|registration as a STORAGE ENGINE failed|Plugin 'InnoDB' init function returned error|Unknown/unsupported storage engine|Can't open the mysql\.plugin table|Can't open and lock privilege tables|is marked as crashed|log sequence number .* is in the future|Cannot open datafile|Crash recovery failed|Failed to initialize|corrupt|Got error .* from storage engine|Table '.*mysql.*' doesn't exist|ib_logfile|InnoDB: Operating system error number|Can't find file: '.*mysql") { return 'corrupt' }
  return 'unknown'
}

function Read-LogSince {
  # Reads a log file from a byte offset (works even while MySQL still holds the file open).
  param([string]$Path, [long]$Offset = 0)
  if (-not (Test-Path -LiteralPath $Path)) { return '' }
  try {
    $fs = [System.IO.File]::Open($Path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
    try {
      if ($Offset -lt 0 -or $Offset -gt $fs.Length) { $Offset = 0 }
      [void]$fs.Seek($Offset, [System.IO.SeekOrigin]::Begin)
      $sr = New-Object System.IO.StreamReader($fs)
      return $sr.ReadToEnd()
    } finally { $fs.Dispose() }
  } catch { return '' }
}

function Get-FileLength {
  param([string]$Path)
  if (Test-Path -LiteralPath $Path) { return (Get-Item -LiteralPath $Path).Length }
  return 0
}

function Get-MyIniPort {
  # The MySQL port XAMPP will use = [mysqld] port in my.ini (default 3306).
  param([string]$Path)
  $port = 3306; $section = ''
  if (-not (Test-Path -LiteralPath $Path)) { return $port }
  foreach ($line in [System.IO.File]::ReadAllLines($Path)) {
    $t = $line.Trim()
    if ($t -match '^\[(.+)\]$') { $section = $Matches[1].ToLower(); continue }
    if ($section -eq 'mysqld' -and $t -match '^port\s*=\s*"?(\d+)') { $port = [int]$Matches[1]; break }
  }
  return $port
}

function Set-MyIniPort {
  # Changes the port in [client], [mysql] and [mysqld] of my.ini. The caller makes a backup first.
  param([string]$Path, [int]$Port)
  $lines = [System.IO.File]::ReadAllLines($Path)
  $out = New-Object System.Collections.Generic.List[string]
  $section = ''; $mysqldHasPort = $false
  foreach ($l in $lines) {
    $t = $l.Trim()
    if ($t -match '^\[(.+)\]$') { $section = $Matches[1].ToLower() }
    elseif (($section -eq 'mysqld' -or $section -eq 'client' -or $section -eq 'mysql') -and $t -match '^port\s*=') {
      $l = "port=$Port"
      if ($section -eq 'mysqld') { $mysqldHasPort = $true }
    }
    $out.Add($l)
  }
  if (-not $mysqldHasPort) {
    $withHeader = New-Object System.Collections.Generic.List[string]
    $added = $false
    foreach ($l in $out) {
      $withHeader.Add($l)
      if (-not $added -and $l.Trim().ToLower() -eq '[mysqld]') { $withHeader.Add("port=$Port"); $added = $true }
    }
    $out = $withHeader
  }
  [System.IO.File]::WriteAllLines($Path, $out.ToArray(), (New-Object System.Text.UTF8Encoding($false)))
}

function Enable-PhpExtension {
  # Uncomments ";extension=NAME" in php.ini. Returns $true if it changed the file.
  param([string]$IniPath, [string]$Name)
  $lines = [System.IO.File]::ReadAllLines($IniPath); $changed = $false
  for ($i = 0; $i -lt $lines.Length; $i++) {
    if ($lines[$i] -match ("^\s*;\s*extension\s*=\s*(php_)?" + [regex]::Escape($Name) + "(\.dll)?\s*$")) {
      $lines[$i] = "extension=$Name"; $changed = $true; break
    }
  }
  if ($changed) { [System.IO.File]::WriteAllLines($IniPath, $lines, (New-Object System.Text.UTF8Encoding($false))) }
  return $changed
}
