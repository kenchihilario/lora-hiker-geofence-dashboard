param(
    [string] $ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [switch] $PreflightOnly,
    [string[]] $TestAvailablePorts,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]] $BridgeArgs
)

$ErrorActionPreference = 'Stop'

function Get-BridgeOptionValue([string[]] $Arguments, [string] $Name) {
    for ($index = 0; $index -lt $Arguments.Count; $index++) {
        if ($Arguments[$index] -ceq $Name -and ($index + 1) -lt $Arguments.Count) {
            return $Arguments[$index + 1]
        }
        if ($Arguments[$index].StartsWith($Name + '=', [StringComparison]::Ordinal)) {
            return $Arguments[$index].Substring($Name.Length + 1)
        }
    }
    return $null
}

function Get-ExactJsonProperty($Object, [string] $Name) {
    if ($null -eq $Object) { return $null }
    $property = $Object.PSObject.Properties | Where-Object { $_.Name -ceq $Name } | Select-Object -First 1
    if ($null -eq $property) { return $null }
    return $property.Value
}

$projectRoot = [IO.Path]::GetFullPath($ProjectRoot)
$bridgeScript = Join-Path $projectRoot 'tools\serial_bridge.py'

# Port discovery does not start the bridge or require a profile token.
if ($BridgeArgs -contains '--list-ports') {
    $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if ($null -eq $pythonCommand) {
        Write-Error 'Python was not found on PATH.'
        exit 2
    }
    & $pythonCommand.Source $bridgeScript @BridgeArgs
    exit $LASTEXITCODE
}

$pythonCommand = Get-Command python -ErrorAction SilentlyContinue
if ($null -eq $pythonCommand) {
    Write-Error 'Python was not found on PATH.'
    exit 2
}

$dataDirectory = Join-Path $projectRoot 'data'
$configPath = Join-Path $dataDirectory 'bridge.json'
$examplePath = Join-Path $dataDirectory 'bridge.example.json'
if (-not (Test-Path -LiteralPath $configPath)) {
    if (-not (Test-Path -LiteralPath $examplePath)) {
        Write-Error 'Bridge settings and data/bridge.example.json are both missing.'
        exit 2
    }
    Copy-Item -LiteralPath $examplePath -Destination $configPath
    Write-Host 'Created data/bridge.json from the example. Check the port and base_url before continuing.'
}

try {
    $bridgeConfig = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json -ErrorAction Stop
} catch {
    Write-Error 'data/bridge.json is invalid JSON. Fix it and try again.'
    exit 2
}
if ($null -eq $bridgeConfig -or $bridgeConfig -is [Array] -or $bridgeConfig -is [string]) {
    Write-Error 'data/bridge.json must contain a JSON object.'
    exit 2
}

$cliBaseUrl = Get-BridgeOptionValue $BridgeArgs '--base-url'
$configuredBaseUrl = Get-ExactJsonProperty $bridgeConfig 'base_url'
$baseUrl = if (-not [string]::IsNullOrWhiteSpace($cliBaseUrl)) { $cliBaseUrl } else { [string] $configuredBaseUrl }
if ([string]::IsNullOrWhiteSpace($baseUrl)) {
    $savedPortPath = Join-Path $projectRoot '.runtime\dashboard-server.port'
    if (-not (Test-Path -LiteralPath $savedPortPath)) {
        Write-Error 'Dashboard port file is missing. Start Launch Dashboard.bat first, then start the bridge again.'
        exit 2
    }
    $savedPort = (Get-Content -LiteralPath $savedPortPath -Raw).Trim()
    $numericPort = 0
    if (-not [int]::TryParse($savedPort, [ref] $numericPort) -or $numericPort -lt 1 -or $numericPort -gt 65535) {
        Write-Error 'The saved dashboard port is invalid. Restart the dashboard and try again.'
        exit 2
    }
    $baseUrl = "http://127.0.0.1:$numericPort/api"
}

$cliPort = Get-BridgeOptionValue $BridgeArgs '--port'
$configuredPort = Get-ExactJsonProperty $bridgeConfig 'port'
$serialPort = if (-not [string]::IsNullOrWhiteSpace($cliPort)) { $cliPort } else { [string] $configuredPort }
$stdinMode = $BridgeArgs -contains '--stdin'
if (-not $stdinMode -and [string]::IsNullOrWhiteSpace($serialPort)) {
    Write-Error 'Serial port is missing. Set port in data/bridge.json or use --port (or choose --stdin).'
    exit 2
}

# Check a configured Windows COM port by enumerating ports only; this does not open the device.
if (-not $stdinMode -and $serialPort -match '^(?i:COM[0-9]+)$') {
    $portPresent = $false
    if ($null -ne $TestAvailablePorts) {
        $availableLines = @($TestAvailablePorts | ForEach-Object { "$_ - Test port" })
        $portPresent = $TestAvailablePorts -contains $serialPort
        $listExitCode = 0
    } else {
        $availableLines = @(& $pythonCommand.Source $bridgeScript --list-ports 2>&1)
        $listExitCode = $LASTEXITCODE
        $portPresent = @($availableLines | Where-Object { ([string] $_).StartsWith($serialPort + ' -', [StringComparison]::OrdinalIgnoreCase) }).Count -gt 0
    }
    if (-not $portPresent) {
        if ($availableLines.Count -eq 0) { Write-Host 'Available serial ports: (none found)' }
        else { Write-Host 'Available serial ports:'; $availableLines | ForEach-Object { Write-Host ([string] $_) } }
        Write-Host "Configured port $serialPort is not present. Edit 'port' in data/bridge.json and try again."
        if ($listExitCode -ne 0) { Write-Host 'Port listing failed; install or enable pyserial in the project Python environment.' }
        exit 2
    }
}

if ($PreflightOnly) {
    Write-Output "Resolved bridge base URL: $baseUrl"
    exit 0
}

$modePath = Join-Path $projectRoot 'data\mode.json'
$mode = 'DEMO'
if (Test-Path -LiteralPath $modePath) {
    try {
        $modeJson = Get-Content -LiteralPath $modePath -Raw | ConvertFrom-Json -ErrorAction Stop
        $modeValue = Get-ExactJsonProperty $modeJson 'mode'
        if ($modeValue -ceq 'DEMO' -or $modeValue -ceq 'LIVE') { $mode = [string] $modeValue }
    } catch {
        $mode = 'DEMO'
    }
}

Write-Host "Trailwatch mode: $mode"
if ($mode -ceq 'LIVE') {
    $confirmation = Read-Host 'LIVE mode can send real data. Type LIVE to continue'
    if ($confirmation -cne 'LIVE') {
        Write-Host 'Bridge start cancelled.'
        exit 2
    }
}

$phpExe = 'C:\xampp\php\php.exe'
if (-not (Test-Path -LiteralPath $phpExe)) {
    $phpCommand = Get-Command php -ErrorAction SilentlyContinue
    if ($null -eq $phpCommand) {
        Write-Error 'PHP CLI was not found. Install nothing; point this script to the PHP executable already used by the project.'
        exit 2
    }
    $phpExe = $phpCommand.Source
}

$tokenHelper = Join-Path $projectRoot 'tools\print_bridge_token.php'
if (-not (Test-Path -LiteralPath $tokenHelper)) {
    Write-Error 'Bridge token helper is missing: tools/print_bridge_token.php.'
    exit 2
}
$pythonBridge = Join-Path $projectRoot 'tools\serial_bridge.py'
$modeArgument = $mode.ToLowerInvariant()
$previousToken = [Environment]::GetEnvironmentVariable('TRAILWATCH_BRIDGE_TOKEN', 'Process')
Push-Location $projectRoot
try {
    try {
        $tokenOutput = [string] (& $phpExe $tokenHelper $modeArgument 2>$null)
        $phpExitCode = $LASTEXITCODE
    } catch {
        $tokenOutput = ''
        $phpExitCode = 1
    }
    if ($phpExitCode -ne 0 -or [string]::IsNullOrWhiteSpace($tokenOutput)) {
        Write-Error 'Could not load the selected bridge token. Check PHP, the helper file, and the profile configuration.'
        exit 2
    }
    $env:TRAILWATCH_BRIDGE_TOKEN = $tokenOutput
    & $pythonCommand.Source $pythonBridge @BridgeArgs --base-url $baseUrl
    $bridgeExitCode = $LASTEXITCODE
} finally {
    if ($null -eq $previousToken) {
        Remove-Item Env:TRAILWATCH_BRIDGE_TOKEN -ErrorAction SilentlyContinue
    } else {
        $env:TRAILWATCH_BRIDGE_TOKEN = $previousToken
    }
    Pop-Location
}
exit $bridgeExitCode
