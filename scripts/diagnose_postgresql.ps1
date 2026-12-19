#requires -Version 5.1
#requires -RunAsAdministrator
<#
Collect PostgreSQL startup diagnostics on the Windows host.
Attempts one normal service start if stopped. Does not change PostgreSQL
configuration, permissions, PID files, WAL files, or database contents.
#>

[CmdletBinding()]
param(
    [switch]$CollectCrashDetails
)

$ErrorActionPreference = 'Stop'
$serviceName = 'postgresql-x64-19'
$dataDirectory = 'C:\Program Files\PostgreSQL\19\data'
$projectDirectory = Split-Path -Parent $PSScriptRoot
$reportDirectory = Join-Path $projectDirectory 'outputs'
$reportPath = Join-Path $reportDirectory 'postgresql-diagnostics.json'
$since = (Get-Date).AddHours(-4)

function Read-ServiceSnapshot {
    Get-CimInstance Win32_Service -Filter "Name='$serviceName'" |
        Select-Object Name, State, ProcessId, StartName, StartMode,
            ExitCode, ServiceSpecificExitCode, PathName
}

function Test-PostgreSqlPort {
    $connection = New-Object System.Net.Sockets.TcpClient
    try {
        $pending = $connection.ConnectAsync('127.0.0.1', 5432)
        if (-not $pending.Wait(3000)) { return $false }
        return $connection.Connected
    }
    catch { return $false }
    finally { $connection.Dispose() }
}

$report = [ordered]@{
    captured_at = (Get-Date).ToString('o')
    service_before = $null
    start_attempted = $false
    start_error = $null
    service_after = $null
    processes = @()
    listeners = @()
    tcp_5432_available = $false
    application_events = @()
    system_events = @()
    postgres_logs = @()
    postmaster_pid = $null
    relevant_configuration = @()
    data_directory_access = @()
    api_database_health = $null
    crash_artifacts = @()
    crash_archive_files = @()
    collection_errors = @()
}

if ($CollectCrashDetails) {
    try {
        # PostgreSQL's documented opt-in crash dump directory. No ACL changes.
        $crashDumpDirectory = Join-Path $dataDirectory 'crashdumps'
        New-Item -ItemType Directory -Path $crashDumpDirectory -Force | Out-Null
        Write-Host 'PostgreSQL crash dump collection enabled for this investigation.'
    }
    catch { $report.collection_errors += $_.Exception.ToString() }
}

try {
    $report.service_before = Read-ServiceSnapshot
    if ($null -eq $report.service_before) {
        throw "Service $serviceName was not found."
    }
    if ($report.service_before.State -eq 'Stopped') {
        $report.start_attempted = $true
        Write-Host 'Attempting one normal PostgreSQL service start...'
        try { Start-Service -Name $serviceName -ErrorAction Stop }
        catch { $report.start_error = $_.Exception.ToString() }
    }
    $report.service_after = Read-ServiceSnapshot
}
catch { $report.collection_errors += $_.Exception.ToString() }

try {
    $pgProcesses = @(Get-Process -Name postgres, pg_ctl -ErrorAction SilentlyContinue)
    $report.processes = @($pgProcesses | Select-Object ProcessName, Id, Path)
    $report.listeners = @(
        Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
            Where-Object { $_.LocalPort -eq 5432 -or $_.OwningProcess -in $pgProcesses.Id } |
            Select-Object LocalAddress, LocalPort, OwningProcess
    )
    $report.tcp_5432_available = Test-PostgreSqlPort
}
catch { $report.collection_errors += $_.Exception.ToString() }

try {
    $report.application_events = @(
        Get-WinEvent -FilterHashtable @{ LogName = 'Application'; StartTime = $since } -ErrorAction SilentlyContinue |
            Where-Object {
                $_.ProviderName -eq 'PostgreSQL' -or
                ($_.ProviderName -in @('Application Error', 'Windows Error Reporting') -and
                    $_.Message -match 'postgres|pg_ctl')
            } |
            Select-Object -First 20 @{n='time';e={$_.TimeCreated.ToString('o')}}, ProviderName, Id, Message
    )
}
catch { $report.collection_errors += $_.Exception.ToString() }

try {
    $report.system_events = @(
        Get-WinEvent -FilterHashtable @{
            LogName = 'System'; ProviderName = 'Service Control Manager'; StartTime = $since
        } -ErrorAction SilentlyContinue |
            Where-Object { $_.Message -match $serviceName } |
            Select-Object -First 15 @{n='time';e={$_.TimeCreated.ToString('o')}}, Id, Message
    )
}
catch { $report.collection_errors += $_.Exception.ToString() }

try {
    $logDirectory = Join-Path $dataDirectory 'log'
    $encoding = [System.Text.Encoding]::GetEncoding(1251)
    $report.postgres_logs = @(
        Get-ChildItem -LiteralPath $logDirectory -File |
            Sort-Object LastWriteTime -Descending |
            Select-Object -First 3 |
            ForEach-Object {
                # The active PostgreSQL log is open for writing. Share read/write
                # access instead of ReadAllLines' more restrictive file sharing.
                $stream = [System.IO.File]::Open(
                    $_.FullName,
                    [System.IO.FileMode]::Open,
                    [System.IO.FileAccess]::Read,
                    ([System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete)
                )
                $reader = $null
                try {
                    $reader = [System.IO.StreamReader]::new($stream, $encoding)
                    $lines = $reader.ReadToEnd() -split '\r?\n'
                }
                finally {
                    if ($null -ne $reader) { $reader.Dispose() }
                    else { $stream.Dispose() }
                }
                [pscustomobject]@{
                    file = $_.FullName
                    modified_at = $_.LastWriteTime.ToString('o')
                    tail = @($lines | Select-Object -Last 80)
                }
            }
    )
    $pidPath = Join-Path $dataDirectory 'postmaster.pid'
    if (Test-Path -LiteralPath $pidPath) {
        $report.postmaster_pid = @(Get-Content -LiteralPath $pidPath)
    }
    foreach ($configurationFile in @('postgresql.conf', 'postgresql.auto.conf')) {
        $configurationPath = Join-Path $dataDirectory $configurationFile
        $report.relevant_configuration += @(
            Select-String -LiteralPath $configurationPath -Pattern (
                '^\s*(listen_addresses|port|logging_collector|log_destination|log_directory|' +
                'log_filename|event_source|shared_preload_libraries|data_directory|hba_file|' +
                'external_pid_file|ssl|shared_memory_type|dynamic_shared_memory_type)\s*='
            ) | ForEach-Object { $_.Line }
        )
    }
    $report.data_directory_access = @(
        (Get-Acl -LiteralPath $dataDirectory).Access |
            Select-Object @{n='identity';e={$_.IdentityReference.Value}}, FileSystemRights, AccessControlType, IsInherited
    )
}
catch { $report.collection_errors += $_.Exception.ToString() }

try {
    $report.api_database_health = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/health/db' -TimeoutSec 15
}
catch { $report.api_database_health = @{ error = $_.Exception.Message } }

New-Item -ItemType Directory -Path $reportDirectory -Force | Out-Null
# Save the basic report before collecting optional crash artifacts.
$report | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $reportPath -Encoding UTF8
if ($CollectCrashDetails) {
    $artifactDirectory = Join-Path $reportDirectory 'postgresql-crash-details'
    New-Item -ItemType Directory -Path $artifactDirectory -Force | Out-Null
    try {
        $werArchive = 'C:\ProgramData\Microsoft\Windows\WER\ReportArchive'
        Get-ChildItem -LiteralPath $werArchive -Directory -Filter 'AppCrash_postgres.exe_*' |
            Sort-Object LastWriteTime -Descending |
            Select-Object -First 3 |
            ForEach-Object {
                $archiveDirectory = $_
                $report.crash_archive_files += @(
                    Get-ChildItem -LiteralPath $archiveDirectory.FullName -File |
                        ForEach-Object {
                            # Avoid serializing PowerShell's extended DateTime
                            # properties recursively in Windows PowerShell 5.1.
                            [pscustomobject]@{
                                file = [string]$_.FullName
                                size_bytes = [long]$_.Length
                                modified_at = $_.LastWriteTime.ToString('o')
                            }
                        }
                )
                $werFile = Join-Path $_.FullName 'Report.wer'
                if (Test-Path -LiteralPath $werFile) {
                    $identifier = $_.Name.Substring($_.Name.Length - 36)
                    $destination = Join-Path $artifactDirectory ($identifier + '.wer')
                    Copy-Item -LiteralPath $werFile -Destination $destination -Force
                    $report.crash_artifacts += $destination
                }
                Get-ChildItem -LiteralPath $archiveDirectory.FullName -File |
                    Where-Object { $_.Extension -in @('.dmp', '.mdmp', '.hdmp') -and $_.Length -le 100MB } |
                    Select-Object -First 2 |
                    ForEach-Object {
                        $destination = Join-Path $artifactDirectory ($archiveDirectory.Name.Substring($archiveDirectory.Name.Length - 36) + '-' + $_.Name)
                        Copy-Item -LiteralPath $_.FullName -Destination $destination -Force
                        $report.crash_artifacts += $destination
                    }
            }
    }
    catch { $report.collection_errors += $_.Exception.ToString() }
    try {
        Get-ChildItem -LiteralPath (Join-Path $dataDirectory 'crashdumps') -File |
            Where-Object { $_.Extension -in @('.dmp', '.mdmp') } |
            Sort-Object LastWriteTime -Descending |
            Select-Object -First 2 |
            ForEach-Object {
                if ($_.Length -le 100MB) {
                    $destination = Join-Path $artifactDirectory $_.Name
                    Copy-Item -LiteralPath $_.FullName -Destination $destination -Force
                    $report.crash_artifacts += $destination
                }
                else {
                    $report.collection_errors += "Dump larger than 100 MiB, retained at: $($_.FullName)"
                }
            }
    }
    catch { $report.collection_errors += $_.Exception.ToString() }
    try {
        # Copy only PostgreSQL dumps whose exact paths appear in its WER events.
        $werTempRoot = [System.IO.Path]::GetFullPath('C:\ProgramData\Microsoft\Windows\WER\Temp') + '\'
        $temporaryDumps = @(
            foreach ($eventRecord in $report.application_events) {
                if ($eventRecord.ProviderName -eq 'Windows Error Reporting') {
                    foreach ($match in [regex]::Matches($eventRecord.Message, '(?i)C:\\ProgramData\\Microsoft\\Windows\\WER\\Temp\\[^\r\n]*\.(?:dmp|mdmp|hdmp)')) {
                        $sourcePath = [System.IO.Path]::GetFullPath($match.Value.Trim())
                        if ($sourcePath.StartsWith($werTempRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
                            $sourcePath
                        }
                    }
                }
            }
        ) | Select-Object -Unique -First 4
        foreach ($sourcePath in $temporaryDumps) {
            if (Test-Path -LiteralPath $sourcePath) {
                $dumpFile = Get-Item -LiteralPath $sourcePath
                if ($dumpFile.Length -le 100MB) {
                    $destination = Join-Path $artifactDirectory $dumpFile.Name
                    Copy-Item -LiteralPath $dumpFile.FullName -Destination $destination -Force
                    $report.crash_artifacts += $destination
                }
            }
        }
    }
    catch { $report.collection_errors += $_.Exception.ToString() }
    Write-Host "Crash artifacts collected: $($report.crash_artifacts.Count)"
}
$report | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $reportPath -Encoding UTF8
Write-Host "Service state: $($report.service_after.State)"
Write-Host "TCP 5432 available: $($report.tcp_5432_available)"
Write-Host "Report saved: $reportPath"
