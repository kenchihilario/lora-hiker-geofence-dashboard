param(
    [string] $ProjectRoot,
    [switch] $PreflightOnly,
    [switch] $ResolveRootOnly,
    [string] $Port,
    [switch] $NoPrompt,
    [string] $TestAvailablePorts,
    [switch] $TestNoAvailablePorts,
    [switch] $TestPortListingOnly,
    [string] $TestPortCheckResults,
    [string] $TestProcessesJson,
    [switch] $TestMode,
    [string] $TestPromptResponses,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]] $BridgeArgs
)

$ErrorActionPreference = 'Stop'

if (-not [string]::IsNullOrWhiteSpace($ProjectRoot)) {
    $projectRoot = $ProjectRoot.TrimEnd([char[]] @('\', '/'))
} elseif (-not [string]::IsNullOrWhiteSpace($PSScriptRoot)) {
    $projectRoot = Split-Path -Parent $PSScriptRoot
} elseif (-not [string]::IsNullOrWhiteSpace($MyInvocation.MyCommand.Path)) {
    $scriptDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
    $projectRoot = Split-Path -Parent $scriptDirectory
} else {
    Write-Error 'Could not determine the Trailwatch project folder. Pass -ProjectRoot explicitly.'
    exit 2
}
try {
    $projectRoot = [IO.Path]::GetFullPath($projectRoot)
} catch {
    Write-Error 'The Trailwatch project folder path is invalid.'
    exit 2
}
if ([string]::IsNullOrWhiteSpace($projectRoot)) {
    Write-Error 'Could not determine the Trailwatch project folder. Pass -ProjectRoot explicitly.'
    exit 2
}
if ($ResolveRootOnly) {
    Write-Output "Resolved project root: $projectRoot"
    exit 0
}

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

function Invoke-PythonCapture([string] $Arguments) {
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = $pythonCommand.Source
    $startInfo.Arguments = $Arguments
    $startInfo.WorkingDirectory = $projectRoot
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $startInfo
    [void] $process.Start()
    $stdoutTask = $process.StandardOutput.ReadToEndAsync()
    $stderrTask = $process.StandardError.ReadToEndAsync()
    $process.WaitForExit()
    return [pscustomobject]@{
        StdOut = $stdoutTask.Result
        StdErr = $stderrTask.Result
        ExitCode = $process.ExitCode
    }
}

function Get-TextLineCount([string] $Text) {
    if ([string]::IsNullOrEmpty($Text)) { return 0 }
    $lines = @($Text -split "`r?`n")
    if ($Text.EndsWith("`n")) { return [Math]::Max(0, $lines.Count - 1) }
    return $lines.Count
}

function Write-PortListingDiagnostic {
    Write-Host 'Serial port listing diagnostic:'
    Write-Host "Python executable: $($pythonCommand.Source)"
    $version = Invoke-PythonCapture '--version'
    $versionText = (($version.StdOut, $version.StdErr) -join '').Trim()
    if ([string]::IsNullOrWhiteSpace($versionText)) { $versionText = "unavailable (exit $($version.ExitCode))" }
    Write-Host "Python version: $versionText"
    Write-Host "Command line: $script:lastPortListCommandLine"
    Write-Host "Working directory: $projectRoot"
    Write-Host "Exit code: $script:lastPortListExitCode"
    Write-Host "Raw stdout ($(Get-TextLineCount $script:lastPortListStdOut) lines):"
    Write-Host '[stdout begin]'
    if (-not [string]::IsNullOrEmpty($script:lastPortListStdOut)) { Write-Host -NoNewline $script:lastPortListStdOut }
    Write-Host "`n[stdout end]"
    Write-Host 'Raw stderr:'
    Write-Host '[stderr begin]'
    if (-not [string]::IsNullOrEmpty($script:lastPortListStdErr)) { Write-Host -NoNewline $script:lastPortListStdErr }
    Write-Host "`n[stderr end]"
}

function Test-SerialPortOpen([string] $PortName, [int] $BaudRate) {
    if (-not [string]::IsNullOrEmpty($TestPortCheckResults)) {
        $results = @($TestPortCheckResults -split '\|')
        if ($script:testPortCheckIndex -ge $results.Count) { $resultText = $results[$results.Count - 1] }
        else { $resultText = $results[$script:testPortCheckIndex] }
        $script:testPortCheckIndex++
        if ($resultText -ceq 'FREE') { return [pscustomobject]@{ IsOpen = $true; ErrorText = '' } }
        if ($resultText.StartsWith('BUSY:', [StringComparison]::OrdinalIgnoreCase)) {
            return [pscustomobject]@{ IsOpen = $false; ErrorText = $resultText.Substring(5) }
        }
        if ($resultText.StartsWith('ERROR:', [StringComparison]::OrdinalIgnoreCase)) {
            return [pscustomobject]@{ IsOpen = $false; ErrorText = $resultText.Substring(6) }
        }
        return [pscustomobject]@{ IsOpen = $false; ErrorText = $resultText }
    }

    $checkCode = 'import serial,sys; s=serial.Serial(port=sys.argv[1], baudrate=int(sys.argv[2]), timeout=0.1); s.close()'
    $arguments = '-c "{0}" "{1}" "{2}"' -f $checkCode, $PortName, $BaudRate
    $result = Invoke-PythonCapture $arguments
    if ($result.ExitCode -eq 0) { return [pscustomobject]@{ IsOpen = $true; ErrorText = '' } }
    $errorText = $result.StdErr.Trim()
    if ([string]::IsNullOrWhiteSpace($errorText)) { $errorText = $result.StdOut.Trim() }
    if ([string]::IsNullOrWhiteSpace($errorText)) { $errorText = "pyserial port check exited with code $($result.ExitCode)." }
    return [pscustomobject]@{ IsOpen = $false; ErrorText = $errorText }
}

function Get-ProcessTreeIds([object[]] $Processes) {
    $ids = New-Object 'System.Collections.Generic.HashSet[int]'
    [void] $ids.Add([int] $PID)
    $changed = $true
    while ($changed) {
        $changed = $false
        foreach ($processInfo in $Processes) {
            $processId = [int] $processInfo.ProcessId
            $parentId = [int] $processInfo.ParentProcessId
            if (-not $ids.Contains($processId) -and $ids.Contains($parentId)) {
                [void] $ids.Add($processId)
                $changed = $true
            }
        }
    }
    return ,$ids
}

function Get-KnownPortHolders {
    if (-not [string]::IsNullOrEmpty($TestProcessesJson)) {
        $processRows = @(ConvertFrom-Json -InputObject $TestProcessesJson)
        if ($processRows.Count -eq 1 -and $processRows[0] -is [Array]) { $processRows = @($processRows[0]) }
    } else {
        try { $processRows = @(Get-CimInstance -ClassName Win32_Process -ErrorAction Stop) }
        catch {
            Write-Host "Could not inspect known serial-port holders: $($_.Exception.Message)"
            return @()
        }
    }
    $launcherTree = Get-ProcessTreeIds $processRows
    $holders = @()
    foreach ($processInfo in $processRows) {
        $processId = [int] $processInfo.ProcessId
        if ($launcherTree.Contains($processId)) { continue }
        $processName = [IO.Path]::GetFileNameWithoutExtension([string] $processInfo.Name)
        $category = $null
        if ($processName -match '^(?i:python(?:w|[0-9.]*)?)$' -and
            ([string] $processInfo.CommandLine -match '(?i)serial_bridge\.py')) {
            $category = 'Python serial_bridge.py'
        } elseif ($processName -ieq 'serial-monitor') {
            $category = 'serial-monitor'
        } elseif ($processName -ieq 'Arduino IDE') {
            $category = 'Arduino IDE'
        }
        if ($null -ne $category) {
            $holders += [pscustomobject]@{
                Category = $category
                Name = [string] $processInfo.Name
                Id = $processId
                CommandLine = [string] $processInfo.CommandLine
            }
        }
    }
    return $holders
}

function Get-SafeShortCommandLine([string] $CommandLine) {
    if ([string]::IsNullOrWhiteSpace($CommandLine)) { return '(command line unavailable)' }
    $safe = [regex]::Replace($CommandLine, '(?i)(--[A-Za-z0-9_-]*token[A-Za-z0-9_-]*(?:\s+|=))("[^"]*"|\S+)', '$1<redacted>')
    $safe = [regex]::Replace($safe, '(?i)(?<![-\w])([A-Z_][A-Z0-9_]*\s*=\s*)("[^"]*"|\S+)', '$1<redacted>')
    if ($safe.Length -gt 180) { $safe = $safe.Substring(0, 177) + '...' }
    return $safe
}

function Close-ApprovedHolders([object[]] $Holders) {
    foreach ($holder in $Holders) {
        if ($TestMode) {
            Write-Host "TEST MODE: would close $($holder.Name) Id $($holder.Id) [$($holder.Category)]"
            continue
        }
        try {
            if ($holder.Category -eq 'Arduino IDE') {
                $target = Get-Process -Id $holder.Id -ErrorAction Stop
                [void] $target.CloseMainWindow()
                Start-Sleep -Seconds 3
                $stillRunning = Get-Process -Id $holder.Id -ErrorAction SilentlyContinue
                if ($null -ne $stillRunning) { Stop-Process -Id $holder.Id -Force -ErrorAction Stop }
            } else {
                Stop-Process -Id $holder.Id -Force -ErrorAction Stop
            }
            Write-Host "Closed $($holder.Name) Id $($holder.Id) [$($holder.Category)]."
        } catch {
            Write-Host "Failed to close $($holder.Name) Id $($holder.Id) [$($holder.Category)]: $($_.Exception.Message)"
        }
    }
}

function Resolve-BusyPort([string] $PortName, [string] $ErrorText, [object[]] $Holders) {
    if ($NoPrompt) {
        Write-Host "Port $PortName is busy: $ErrorText. -NoPrompt will not stop processes."
        exit 2
    }
    if ($Holders.Count -eq 0) {
        Write-Host "Could not find what is using $PortName. Unplug the ESP32's USB cable, plug it back in, and choose the port again."
        return $false
    }

    foreach ($category in @('Python serial_bridge.py', 'serial-monitor', 'Arduino IDE')) {
        $categoryHolders = @($Holders | Where-Object { $_.Category -eq $category })
        if ($categoryHolders.Count -eq 0) { continue }
        Write-Host "Found $category port holder(s):"
        foreach ($holder in $categoryHolders) {
            Write-Host ("{0} Id {1} [{2}] - {3}" -f $holder.Name, $holder.Id, $holder.Category, (Get-SafeShortCommandLine $holder.CommandLine))
        }
    }
    foreach ($category in @('Python serial_bridge.py', 'serial-monitor', 'Arduino IDE')) {
        $categoryHolders = @($Holders | Where-Object { $_.Category -eq $category })
        if ($categoryHolders.Count -eq 0) { continue }
        if ($category -eq 'Arduino IDE') { Write-Host 'Closing the Arduino IDE may lose unsaved sketch changes.' }
        Write-Host "$category Close these? (Y/N) [default N]"
        $answer = Read-PortMenuInput 'Close these? (Y/N)'
        if ($answer -match '^(?i:Y)$') { Close-ApprovedHolders $categoryHolders }
    }
    Start-Sleep -Seconds 1
    $retry = Test-SerialPortOpen $PortName ([int] (Get-ExactJsonProperty $bridgeConfig 'baud'))
    if ($retry.IsOpen) { return $true }
    Write-Host "Could not find what is using $PortName. Unplug the ESP32's USB cable, plug it back in, and choose the port again."
    return $false
}

function Get-AvailablePortEntries {
    if ($TestNoAvailablePorts) {
        $script:lastPortListExitCode = 0
        $script:lastPortListErrors = @()
        $script:lastPortListStdOut = ''
        $script:lastPortListStdErr = ''
        $script:lastPortListCommandLine = 'test fixture: empty port list'
        return @()
    }
    if (-not [string]::IsNullOrEmpty($TestAvailablePorts)) {
        $portLines = @($TestAvailablePorts -split '\|' | ForEach-Object {
            $line = ([string] $_).Trim()
            if ($line -match '^(?i:COM[0-9]+)$') { $line = "$line - Test port" }
            $line
        })
        $listExitCode = 0
        $script:lastPortListErrors = @()
        $script:lastPortListStdOut = $TestAvailablePorts -replace '\|', "`n"
        $script:lastPortListStdErr = ''
        $script:lastPortListCommandLine = 'test fixture: fake port listing'
    } else {
        $script:lastPortListCommandLine = '"{0}" "{1}" --list-ports' -f $pythonCommand.Source, $bridgeScript
        $result = Invoke-PythonCapture ('"{0}" --list-ports' -f $bridgeScript)
        $script:lastPortListStdOut = $result.StdOut
        $script:lastPortListStdErr = $result.StdErr
        $listExitCode = $result.ExitCode
        $portLines = @($result.StdOut -split "`r?`n")
        if (-not [string]::IsNullOrEmpty($result.StdErr)) { $script:lastPortListErrors = @($result.StdErr.TrimEnd()) }
    }
    $script:lastPortListExitCode = $listExitCode
    return @(ConvertTo-PortEntries $portLines)
}

function ConvertTo-PortEntries([string[]] $PortLines) {
    $entries = @()
    foreach ($rawLine in $PortLines) {
        $line = ([string] $rawLine).Trim()
        if ([string]::IsNullOrWhiteSpace($line)) { continue }
        if ($line -match '^(?<device>COM[0-9]+)\s+-\s+(?<description>.+)$') {
            $device = $matches['device']
            $description = $matches['description'].Trim()
            if (-not [string]::IsNullOrWhiteSpace($description)) {
                $entries += [pscustomobject]@{ Device = $device; Description = $description; Line = "$device - $description" }
            }
        }
    }
    return $entries
}

function Read-PortMenuInput([string] $PromptText) {
    if (-not [string]::IsNullOrEmpty($TestPromptResponses)) {
        $responses = @($TestPromptResponses -split '\|')
        if ($script:testPromptIndex -ge $responses.Count) { return 'Q' }
        $response = [string] $responses[$script:testPromptIndex]
        $script:testPromptIndex++
        if ($response -ceq '__EMPTY__') { return '' }
        return $response
    }
    return Read-Host $PromptText
}

function Show-PortMenu([object[]] $Entries, [string] $SavedPort) {
    while ($true) {
        if ($Entries.Count -eq 0) {
            Write-PortListingDiagnostic
            if ($script:lastPortListExitCode -ne 0) {
                Write-Host 'Serial port listing failed:'
                if (@($script:lastPortListErrors).Count -gt 0) {
                    $script:lastPortListErrors | ForEach-Object { Write-Host ([string] $_) }
                } else {
                    Write-Host "python --list-ports exited with code $script:lastPortListExitCode."
                }
                exit 2
            }
            Write-Host 'No serial ports found.'
            Write-Host 'Type R to rescan or Q to quit.'
            $choice = Read-PortMenuInput 'Choice'
            if ($choice -match '^(?i:R)$') {
                $Entries = @(Get-AvailablePortEntries)
                continue
            }
            if ($choice -match '^(?i:Q)$') { exit 2 }
            Write-Host 'Enter R to rescan or Q to quit.'
            continue
        }

        Write-Host 'Available serial ports:'
        for ($index = 0; $index -lt $Entries.Count; $index++) {
            $lastUsed = ''
            if (-not [string]::IsNullOrWhiteSpace($SavedPort) -and $Entries[$index].Device -ieq $SavedPort) {
                $lastUsed = ' (last used)'
            }
            Write-Host ("{0}) {1}{2}" -f ($index + 1), $Entries[$index].Line, $lastUsed)
        }
        Write-Host 'Type a number, R to rescan, or Q to quit.'
        $choice = Read-PortMenuInput 'Port choice'
        if ($choice -match '^(?i:R)$') {
            $Entries = @(Get-AvailablePortEntries)
            continue
        }
        if ($choice -match '^(?i:Q)$') { exit 2 }
        $number = 0
        if ([int]::TryParse($choice, [ref] $number) -and $number -ge 1 -and $number -le $Entries.Count) {
            return $Entries[$number - 1].Device
        }
        Write-Host 'Type a number, R or Q.'
    }
}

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

if ($TestPortListingOnly) {
    $entries = @(Get-AvailablePortEntries)
    if ($script:lastPortListExitCode -ne 0 -or $entries.Count -eq 0) {
        Write-PortListingDiagnostic
        Write-Host 'No serial ports found.'
        exit 2
    }
    Write-Host 'Available serial ports:'
    for ($index = 0; $index -lt $entries.Count; $index++) {
        Write-Host ("{0}) {1}" -f ($index + 1), $entries[$index].Line)
    }
    exit 0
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

$stdinMode = $BridgeArgs -contains '--stdin'
$savedPort = [string] (Get-ExactJsonProperty $bridgeConfig 'port')
$cliBridgePort = Get-BridgeOptionValue $BridgeArgs '--port'
$requestedPort = if (-not [string]::IsNullOrWhiteSpace($Port)) { $Port } else { $cliBridgePort }
$serialPort = $null
if (-not $stdinMode) {
    $portPattern = '^(?i:COM[0-9]+)$'
    if (-not [string]::IsNullOrWhiteSpace($requestedPort) -and $requestedPort -notmatch $portPattern) {
        Write-Error "Port '$requestedPort' must match COM<number> (for example COM7)."
        exit 2
    }
    $script:testPromptIndex = 0
    $script:testPortCheckIndex = 0
    while ($true) {
        $portEntries = @(Get-AvailablePortEntries)
        if ($script:lastPortListExitCode -ne 0) {
            Write-PortListingDiagnostic
            Write-Host 'Serial port listing failed:'
            if (@($script:lastPortListErrors).Count -gt 0) {
                $script:lastPortListErrors | ForEach-Object { Write-Host ([string] $_) }
            } else {
                Write-Host "python --list-ports exited with code $script:lastPortListExitCode."
            }
            exit 2
        }
        $presentPorts = @($portEntries | ForEach-Object { $_.Device })

        if ($NoPrompt) {
            $serialPort = $savedPort
            if ([string]::IsNullOrWhiteSpace($serialPort)) {
                Write-Error 'NoPrompt requires a saved port in data/bridge.json.'
                exit 2
            }
            if ($serialPort -notmatch $portPattern -or $presentPorts -notcontains $serialPort) {
                Write-Error "NoPrompt port $serialPort is invalid or not present. Connect it or run interactively to choose a port."
                exit 2
            }
        } elseif (-not [string]::IsNullOrWhiteSpace($requestedPort) -and $presentPorts -contains $requestedPort) {
            $serialPort = $requestedPort
        } else {
            $serialPort = Show-PortMenu $portEntries $savedPort
        }

        if ($serialPort -notmatch $portPattern) {
            Write-Error 'Selected port must match COM<number>.'
            exit 2
        }
        $baudToCheck = 115200
        $configuredBaud = Get-ExactJsonProperty $bridgeConfig 'baud'
        if ($null -ne $configuredBaud) { $baudToCheck = [int] $configuredBaud }
        $portCheck = Test-SerialPortOpen $serialPort $baudToCheck
        if ($portCheck.IsOpen) { break }

        if ($portCheck.ErrorText -notmatch '(?i)PermissionError|Permission denied|Access is denied|access denied') {
            Write-Error $portCheck.ErrorText
            exit 2
        }
        if ($NoPrompt) {
            Write-Host "Port $serialPort is busy: $($portCheck.ErrorText). -NoPrompt will not stop processes."
            exit 2
        }

        $holders = @(Get-KnownPortHolders)
        $resolved = Resolve-BusyPort $serialPort $portCheck.ErrorText $holders
        if ($resolved) { break }
        $requestedPort = $null
    }

    $portProperty = $bridgeConfig.PSObject.Properties | Where-Object { $_.Name -ceq 'port' } | Select-Object -First 1
    if ($null -ne $portProperty) { $portProperty.Value = $serialPort }
    else { $bridgeConfig | Add-Member -NotePropertyName 'port' -NotePropertyValue $serialPort }
    $jsonText = ConvertTo-Json -InputObject $bridgeConfig -Depth 20
    [IO.File]::WriteAllText($configPath, $jsonText, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "Selected serial port: $serialPort"
}

if ($PreflightOnly) {
    Write-Output "Resolved bridge base URL: $baseUrl"
    if (-not $stdinMode) { Write-Output "Resolved bridge serial port: $serialPort" }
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
    if ($NoPrompt) {
        Write-Error 'LIVE requires typed confirmation. Remove -NoPrompt to continue interactively.'
        exit 2
    }
    $confirmation = Read-Host "LIVE mode on port $serialPort can send real data. Type LIVE to continue"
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
    if ($stdinMode) {
        & $pythonCommand.Source $pythonBridge @BridgeArgs --base-url $baseUrl
    } else {
        & $pythonCommand.Source $pythonBridge @BridgeArgs --port $serialPort --base-url $baseUrl
    }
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
