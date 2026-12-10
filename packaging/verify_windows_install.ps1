# Install Modbus MAP silently, prove the shortcut and the local server, then uninstall.
# Surveys in %APPDATA%\ModbusMAP must still be there afterwards.

param(
    [Parameter(Mandatory = $true)][string]$SetupExe
)

$ErrorActionPreference = "Stop"

function Wait-Health {
    for ($i = 0; $i -lt 60; $i++) {
        try {
            $response = Invoke-WebRequest -Uri "http://127.0.0.1:8765/api/health" -UseBasicParsing -TimeoutSec 2
            if ($response.StatusCode -eq 200 -and $response.Content -match '"read_only":\s*true') {
                return
            }
        } catch {
            Start-Sleep -Milliseconds 500
        }
    }
    throw "Modbus MAP did not answer on http://127.0.0.1:8765/api/health"
}

if (-not (Test-Path $SetupExe)) {
    throw "Setup file not found: $SetupExe"
}

function Invoke-TimedProcess {
    param(
        [Parameter(Mandatory = $true)][string]$File,
        [string[]]$ArgumentList = @(),
        [int]$TimeoutSeconds = 180
    )
    $process = Start-Process -FilePath $File -ArgumentList $ArgumentList -PassThru -WindowStyle Hidden
    if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
        Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        throw "Timed out after $TimeoutSeconds seconds: $File"
    }
    if ($process.ExitCode -ne 0) {
        throw "$File exit code $($process.ExitCode)"
    }
}

Write-Host "Installing $SetupExe"
Invoke-TimedProcess -File $SetupExe -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART","/SP-","/CURRENTUSER" -TimeoutSeconds 180

$exe = Join-Path $env:LOCALAPPDATA "ModbusMAP\ModbusMAP.exe"
$unins = Join-Path $env:LOCALAPPDATA "ModbusMAP\unins000.exe"
$desktop = Join-Path ([Environment]::GetFolderPath("Desktop")) "Modbus MAP.lnk"
$start = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Modbus MAP\Modbus MAP.lnk"

foreach ($path in @($exe, $unins, $desktop, $start)) {
    if (-not (Test-Path $path)) {
        Write-Host "Missing $path"
        Write-Host "Start menu:"
        Get-ChildItem -Recurse -ErrorAction SilentlyContinue (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs") |
            ForEach-Object { Write-Host $_.FullName }
        throw "Install did not produce $path"
    }
}

$shell = New-Object -ComObject WScript.Shell
$target = $shell.CreateShortcut($desktop).TargetPath
if ($target -ne $exe) {
    throw "Desktop shortcut points at '$target', expected '$exe'"
}

Write-Host "Starting Modbus MAP without a window or a browser"
Unblock-File -Path $exe -ErrorAction SilentlyContinue
$outLog = Join-Path $env:RUNNER_TEMP "modbus-installed.out"
$errLog = Join-Path $env:RUNNER_TEMP "modbus-installed.err"
# UseShellExecute must stay false so --headless is passed and no security prompt waits.
$app = Start-Process -FilePath $exe -ArgumentList "--headless" -WorkingDirectory (Split-Path $exe) -PassThru -NoNewWindow -RedirectStandardOutput $outLog -RedirectStandardError $errLog
try {
    Wait-Health
    Write-Host "Health check passed"
} catch {
    Write-Host "Process exited: $($app.HasExited) code: $($app.ExitCode)"
    Get-Process ModbusMAP -ErrorAction SilentlyContinue | Format-Table Id,ProcessName,StartTime | Out-String | Write-Host
    foreach ($log in @($outLog, $errLog)) {
        if (Test-Path $log) { Write-Host "---- $log ----"; Get-Content $log }
    }
    throw
} finally {
    if (-not $app.HasExited) {
        Stop-Process -Id $app.Id -Force -ErrorAction SilentlyContinue
    }
    Get-Process ModbusMAP -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 1
}

$data = Join-Path $env:APPDATA "ModbusMAP"
if (-not (Test-Path $data)) {
    throw "Expected user data at $data"
}

Write-Host "Uninstalling"
Invoke-TimedProcess -File $unins -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART","/SP-" -TimeoutSeconds 180
Start-Sleep -Seconds 1
if (Test-Path $exe) {
    throw "Uninstall left the program in place: $exe"
}
if (-not (Test-Path $data)) {
    throw "Uninstall removed user data at $data"
}
Write-Host "Uninstall kept $data"
