<#
 Run by the installer after the files are copied (as administrator). Safe to run again (run the installer again to repair).
 Sets up: settings file, PostgreSQL + database, tables, first manager, the server and nightly backup tasks, firewall.
#>
param(
    [Parameter(Mandatory)][ValidateSet("server", "till")][string]$Role,
    [Parameter(Mandatory)][string]$AppDir,
    [string]$LanHost = "",
    [string]$ServerUrl = "",
    [string]$ShopName = "",
    [string]$ManagerUser = "",
    [string]$SecretsFile = "",     # temporary installer secrets; contents depend on the selected PC role
    [string]$RemoteHost = "",      # optional override of the remote-access address; default: pos.example.com -> shop.example.com
    [string]$SyncUrl = ""          # optional: the online server, e.g. https://pos.devs.surf. With the token it connects this PC automatically.
)
$ErrorActionPreference = "Stop"
$Data = Join-Path $env:ProgramData "WinesPOS"
$Cfg = Join-Path $Data "config"
$Logs = Join-Path $Data "logs"
New-Item -ItemType Directory -Force -Path $Cfg, $Logs | Out-Null
Start-Transcript -Path (Join-Path $Logs "install.log") -Append | Out-Null
$Admin = Join-Path $AppDir "WinesPOSAdmin.exe"
$EnvFile = Join-Path $Cfg "winespos.env"
$ClientEnvFile = Join-Path $Cfg "winespos-client.env"
$env:WINESPOS_ENV_FILE = $EnvFile
$PgAdminFile = Join-Path $Cfg "postgres-admin.txt"
$PrinterAgentConfig = Join-Path $Cfg "receipt-printer-agent.json"
$PrinterPairingCode = ""
$PrinterType = "RECEIPT"
$PrinterName = ""
$ScannerMode = "USB_CAMERA"

function Step($text) { Write-Host "`n== $text" }
function Run($exe, [string[]]$arguments) {
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "'$([IO.Path]::GetFileName($exe)) $($arguments -join ' ')' failed (code $LASTEXITCODE)." }
}
function Set-FileAcl($path, [string[]]$grants) {
    & icacls $path /reset | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not reset inherited permissions on '$path'." }
    & icacls $path /inheritance:r | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not disable inherited permissions on '$path'." }
    foreach ($grant in $grants) {
        & icacls $path /grant:r $grant | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Could not set permissions on '$path'." }
    }
}
function Lock-File($path, [bool]$usersMayRead) {
    $grants = @("*S-1-5-32-544:F", "*S-1-5-18:F")        # Administrators, SYSTEM (by SID: works on any Windows language)
    if ($usersMayRead) {
        $grants += "*S-1-5-32-545:R"  # Users
        $grants += "*S-1-5-11:R"      # Authenticated Users; these files contain only the server URL
    }
    Set-FileAcl $path $grants
}
function Lock-ConfigDirectory($path) {
    & icacls $path /reset | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not reset inherited permissions on '$path'." }
    & icacls $path /inheritance:r | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not disable inherited permissions on '$path'." }
    # Authenticated users can traverse to the public client settings, but cannot read other config files.
    & icacls $path /grant:r "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-545:RX" "*S-1-5-11:(X)" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not secure the configuration directory '$path'." }
}
function Stop-ExistingTask($name) {
    $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if (-not $task -or $task.State -ne "Running") { return }
    Stop-ScheduledTask -TaskName $name -ErrorAction Stop
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 1
        $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
        if (-not $task -or $task.State -ne "Running") { return }
    }
    throw "The '$name' task did not stop; refusing to change the database while the shop may be using it."
}
function Find-Pg($tool) {
    $c = Get-Command "$tool.exe" -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    $hit = Get-ChildItem "$env:ProgramFiles\PostgreSQL\*\bin\$tool.exe" -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1
    if ($hit) { return $hit.FullName }
    return $null
}

try {
    Lock-ConfigDirectory $Cfg
    $managerPw = ""; $pgAdminPw = ""; $syncToken = ""
    if ($SecretsFile -and (Test-Path $SecretsFile)) {
        $lines = Get-Content $SecretsFile
        if ($Role -eq "till") {
            if ($lines.Count -ge 1) { $PrinterPairingCode = $lines[0].Trim() }
            if ($lines.Count -ge 2) { $PrinterType = $lines[1].Trim() }
            if ($lines.Count -ge 3) { $PrinterName = $lines[2].Trim() }
            if ($lines.Count -ge 4) { $ScannerMode = $lines[3].Trim() }
        } else {
            if ($lines.Count -ge 1) { $managerPw = $lines[0] }
            if ($lines.Count -ge 2) { $pgAdminPw = $lines[1] }
            if ($lines.Count -ge 3) { $syncToken = $lines[2].Trim() }
            if ($lines.Count -ge 4) { $PrinterName = $lines[3].Trim() }
        }
        Remove-Item $SecretsFile -Force
    }

    if ($Role -eq "till") {
        Step "Configuring this PC as a till"
        $configureArgs = @("configure", "--role", "till", "--server-url", $ServerUrl)
        if ($PrinterName) { $configureArgs += @("--receipt-printer", $PrinterName) }
        Run $Admin $configureArgs
        Lock-File $EnvFile $true          # holds only the server address, so cashiers may read it
        Lock-File $ClientEnvFile $true
        if ($PrinterPairingCode) {
            if ($ServerUrl -notmatch '^https://') { throw "The receipt printer agent requires the VPS https:// address." }
            $env:WINESPOS_AGENT_PAIRING_CODE = $PrinterPairingCode
            $pairArgs = @("pair-agent", "--server-url", $ServerUrl, "--name", $env:COMPUTERNAME,
                "--printer-type", $PrinterType, "--scanner-mode", $ScannerMode, "--config-file", $PrinterAgentConfig)
            if ($PrinterName) { $pairArgs += @("--printer-name", $PrinterName) }
            try { Run $Admin $pairArgs }
            finally { Remove-Item Env:\WINESPOS_AGENT_PAIRING_CODE -ErrorAction SilentlyContinue }
            Stop-ScheduledTask -TaskName "WinesPOS Printer Agent" -ErrorAction SilentlyContinue
            Unregister-ScheduledTask -TaskName "WinesPOS Printer Agent" -Confirm:$false -ErrorAction SilentlyContinue
            Lock-File $PrinterAgentConfig $false
            $agentAccount = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
            $agentAction = New-ScheduledTaskAction -Execute $Admin `
                -Argument "manage print_receipts --remote-config `"$PrinterAgentConfig`" --loop" -WorkingDirectory $AppDir
            $agentSettings = New-ScheduledTaskSettingsSet -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) `
                -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
            Register-ScheduledTask -TaskName "WinesPOS Printer Agent" -Action $agentAction `
                -Trigger (New-ScheduledTaskTrigger -AtStartup) -Principal $agentAccount -Settings $agentSettings -Force | Out-Null
            Start-ScheduledTask -TaskName "WinesPOS Printer Agent"
        }
        try { Invoke-WebRequest "$ServerUrl/health/" -UseBasicParsing -TimeoutSec 8 | Out-Null; Write-Host "The server answered." }
        catch { Write-Warning "The server at $ServerUrl did not answer yet. Check it is on and the address is right." }
        Stop-Transcript | Out-Null
        exit 0
    }

    Step "PostgreSQL"
    if (-not (Find-Pg "pg_dump")) {
        $setup = Get-ChildItem (Join-Path $AppDir "prereqs\postgresql-*.exe") -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $setup) { throw "PostgreSQL is not installed and no PostgreSQL installer was bundled. Install PostgreSQL 16, then run the Wines & Spirits POS installer again." }
        if (-not $pgAdminPw) { $pgAdminPw = [Convert]::ToBase64String((1..24 | ForEach-Object { Get-Random -Maximum 256 }) -as [byte[]]).Replace("=", "") }
        Write-Host "Installing PostgreSQL (a few minutes)..."
        Run $setup.FullName @("--mode", "unattended", "--unattendedmodeui", "none", "--superpassword", $pgAdminPw, "--servicename", "postgresql-winespos", "--serverport", "5432")
        Set-Content -Path $PgAdminFile -Value $pgAdminPw -Encoding UTF8
        Lock-File $PgAdminFile $false      # only administrators can read the PostgreSQL admin password
    } elseif (-not $pgAdminPw -and (Test-Path $PgAdminFile)) {
        $pgAdminPw = (Get-Content $PgAdminFile -Raw).Trim()
    }
    if (-not $pgAdminPw) { throw "The PostgreSQL 'postgres' password is needed to create the shop database." }

    Step "Settings and database"
    $cfgArgs = @("configure", "--role", "server", "--provision-db")
    if ($LanHost) { $cfgArgs += @("--lan-host", $LanHost) }
    $env:WINESPOS_PG_ADMIN_PASSWORD = $pgAdminPw
    if ($SyncUrl -and $syncToken) {
        $cfgArgs += @("--sync-url", $SyncUrl); $env:WINESPOS_SYNC_TOKEN = $syncToken
        if (-not $RemoteHost) {
            $h = ([Uri]$SyncUrl).Host
            if ($h -like "pos.*") { $RemoteHost = "shop." + $h.Substring(4) }
        }
        # Allow the online server's own address too (pos.*) next to the shop address (shop.*).
        $syncHost = ([Uri]$SyncUrl).Host
        if ($RemoteHost -and ($RemoteHost -split ",") -notcontains $syncHost) { $RemoteHost = "$RemoteHost,$syncHost" }
        if ($RemoteHost) { $cfgArgs += @("--remote-host", $RemoteHost); Write-Host "Remote access address: $RemoteHost" }
    }
    if ($PrinterName) { $cfgArgs += @("--receipt-printer", $PrinterName) }
    Step "Stopping existing shop tasks"
    Stop-ExistingTask "WinesPOS Backup"
    Stop-ExistingTask "WinesPOS Printer"
    Stop-ExistingTask "WinesPOS Server"

    Run $Admin $cfgArgs
    Remove-Item Env:\WINESPOS_SYNC_TOKEN -ErrorAction SilentlyContinue
    Remove-Item Env:\WINESPOS_PG_ADMIN_PASSWORD
    Set-Content -Path $PgAdminFile -Value $pgAdminPw -Encoding UTF8
    Lock-File $PgAdminFile $false
    Lock-File $EnvFile $false               # secrets: administrators and the server task only
    Lock-File $ClientEnvFile $true

    $seeded = $false
    if ($SyncUrl -and $syncToken) {
        Step "Replacing local shop data with the verified online backup"
        Write-Host "A pre-restore backup will be made, and the previous database and media will be retained."
        $restoreOutput = & $Admin manage sync_seed --force 2>&1
        $restoreCode = $LASTEXITCODE
        $restoreOutput | Out-Host
        if ($restoreCode -ne 0) {
            throw "Online shop restoration failed (code $restoreCode). No fresh-shop setup was run. See $Logs\install.log."
        }
        $seeded = $true
    }

    Step "Applying database migrations"
    Run $Admin @("manage", "migrate", "--noinput")
    Run $Admin @("manage", "harden_db")

    $setupArgs = @("manage", "setup_shop")
    if (-not $seeded) {
        if ($ShopName) { $setupArgs += @("--shop-name", $ShopName) }
        if ($ManagerUser) { $setupArgs += @("--manager-username", $ManagerUser) }
        if ($LanHost) { $setupArgs += @("--tills", "2") } else { $setupArgs += @("--tills", "1") }
        if ($managerPw) { $env:WINESPOS_MANAGER_PASSWORD = $managerPw }
        Run $Admin $setupArgs
        Remove-Item Env:\WINESPOS_MANAGER_PASSWORD -ErrorAction SilentlyContinue
    } else {
        Write-Host "Restored shop settings, manager accounts and tills were preserved; first-shop setup was skipped."
    }

    Step "Starting the shop server, printer and nightly backup"
    $account = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
    $serverAction = New-ScheduledTaskAction -Execute $Admin -Argument "server" -WorkingDirectory $AppDir
    $serverSettings = New-ScheduledTaskSettingsSet -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName "WinesPOS Server" -Action $serverAction -Trigger (New-ScheduledTaskTrigger -AtStartup) `
        -Principal $account -Settings $serverSettings -Force | Out-Null
    Stop-ScheduledTask -TaskName "WinesPOS Printer" -ErrorAction SilentlyContinue
    $printerAction = New-ScheduledTaskAction -Execute $Admin -Argument "manage print_receipts --loop" -WorkingDirectory $AppDir
    Register-ScheduledTask -TaskName "WinesPOS Printer" -Action $printerAction -Trigger (New-ScheduledTaskTrigger -AtStartup) `
        -Principal $account -Settings $serverSettings -Force | Out-Null
    $backupAction = New-ScheduledTaskAction -Execute $Admin -Argument "manage backup_db" -WorkingDirectory $AppDir
    $backupSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName "WinesPOS Backup" -Action $backupAction -Trigger (New-ScheduledTaskTrigger -Daily -At 23:00) `
        -Principal $account -Settings $backupSettings -Force | Out-Null
    Start-ScheduledTask -TaskName "WinesPOS Server"

    if ($LanHost) {
        Step "Letting the second till reach the server (shop network only)"
        Get-NetFirewallRule -DisplayName "WinesPOS second till" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
        New-NetFirewallRule -DisplayName "WinesPOS second till" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8000 `
            -Profile Private -RemoteAddress LocalSubnet | Out-Null
    }

    if ($SyncUrl -and $syncToken) {
        Step "Connecting this PC to the online server (secure tunnel)"
        try {
            $ssh = "$env:SystemRoot\System32\OpenSSH\ssh.exe"; $keygen = "$env:SystemRoot\System32\OpenSSH\ssh-keygen.exe"
            if (-not (Test-Path $keygen)) { throw "Windows OpenSSH client is not installed (Settings > Optional features)." }
            $TunnelDir = Join-Path $Data "tunnel"; New-Item -ItemType Directory -Force $TunnelDir | Out-Null
            $key = Join-Path $TunnelDir "id_ed25519"
            if (-not (Test-Path $key)) { & $keygen -t ed25519 -f $key -N '""' -C "shop-pc" | Out-Null }
            Set-FileAcl $TunnelDir @("*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F")
            $pub = (Get-Content "$key.pub" -Raw).Trim()
            $reply = Invoke-RestMethod -Method Post -Uri "$($SyncUrl.TrimEnd('/'))/api/sync/tunnel-key/" -TimeoutSec 20 `
                -Headers @{ Authorization = "Bearer $syncToken" } -ContentType "application/json" -Body (@{ public_key = $pub } | ConvertTo-Json)
            $remotePort = [int]$reply.port
            $hostName = ([Uri]$SyncUrl).Host
            $loop = @"
while (`$true) {
  & "$ssh" -N -T -R 127.0.0.1:${remotePort}:127.0.0.1:8000 -i "$key" -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -o ExitOnForwardFailure=yes -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$TunnelDir\known_hosts" tunnel@$hostName
  Start-Sleep -Seconds 10
}
"@
            Set-Content -Path (Join-Path $TunnelDir "tunnel.ps1") -Value $loop
            $tAction = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$TunnelDir\tunnel.ps1`""
            $tSettings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
            Register-ScheduledTask -TaskName "WinesPOS Tunnel" -Action $tAction -Trigger (New-ScheduledTaskTrigger -AtStartup) -Principal $account -Settings $tSettings -Force | Out-Null
            Start-ScheduledTask -TaskName "WinesPOS Tunnel"
            Write-Host "Tunnel registered ($($reply.result)) and started."
        } catch {
            Write-Warning "The secure tunnel was not set up: $($_.Exception.Message). Backups still sync; remote access (shop address) needs the manual tunnel steps."
        }
    }

    Step "Waiting for the server"
    $up = $false
    foreach ($i in 1..40) {
        try { if ((Invoke-WebRequest "http://127.0.0.1:8000/health/" -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200) { $up = $true; break } } catch { Start-Sleep -Seconds 2 }
    }
    if (-not $up) { throw "The server did not start. See $Logs and run: WinesPOSAdmin.exe manage selfcheck" }
    Write-Host "The server is running."
    Start-ScheduledTask -TaskName "WinesPOS Printer"
    & $Admin manage selfcheck
    if ($LASTEXITCODE -ne 0) { throw "The application self-check reported a failure. See $Logs\install.log." }
    Stop-Transcript | Out-Null
    exit 0
}
catch {
    $failure = $_
    $ErrorActionPreference = "Continue"
    Write-Host "Installation failed: $failure" -ForegroundColor Red
    Stop-Transcript | Out-Null
    exit 1
}
