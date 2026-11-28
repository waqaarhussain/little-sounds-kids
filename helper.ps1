# Run in Windows PowerShell on your PC. Requires Windows OpenSSH (ssh and scp).
function global:helper {
    # Automatic host trust is scoped to these helper commands only.
    $connectionOptions = @('-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=NUL')
    function Get-LittleLearnersDownloads {
        if ($env:LITTLE_LEARNERS_DOWNLOADS) {
            $folder = $env:LITTLE_LEARNERS_DOWNLOADS
        } else {
            try {
                $shell = New-Object -ComObject Shell.Application
                $folder = $shell.NameSpace('shell:Downloads').Self.Path
            } catch {
                $folder = Join-Path $env:USERPROFILE 'Downloads'
            }
            if (-not $folder) { $folder = Join-Path $env:USERPROFILE 'Downloads' }
        }
        if (-not (Test-Path -LiteralPath $folder -PathType Container)) {
            New-Item -ItemType Directory -Path $folder -Force -ErrorAction Stop | Out-Null
        }
        return (Join-Path $folder 'little-sounds-sticker-pack.tar.gz')
    }

    function Read-LittleLearnersHost([string]$Prompt) {
        $address = (Read-Host $Prompt).Trim()
        if ($address -notmatch '^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$') {
            throw 'Enter an IPv4 address or hostname only, without a username, spaces or URL.'
        }
        return $address
    }

    function Receive-LittleLearnersBackup([string]$Address, [string]$Destination) {
        $temporary = $Destination + '.' + [guid]::NewGuid().ToString('N') + '.download'
        try {
            & scp @connectionOptions ("root@" + $Address + ":/root/stickers/little-sounds-sticker-pack.tar.gz") $temporary
            if ($LASTEXITCODE -ne 0) { throw 'Backup download failed. Your previous local backup was kept.' }
            if (-not (Test-Path -LiteralPath $temporary -PathType Leaf)) { throw 'The backup download did not create a file.' }
            if ((Get-Item -LiteralPath $temporary).Length -eq 0) { throw 'The downloaded backup was empty.' }
            if (Test-Path -LiteralPath $Destination) {
                $previous = $Destination + '.previous-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,6)
                Move-Item -LiteralPath $Destination -Destination $previous -ErrorAction Stop
            }
            Move-Item -LiteralPath $temporary -Destination $Destination -ErrorAction Stop
            Write-Host ("Backup saved to " + $Destination) -ForegroundColor Green
        } finally {
            if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force }
        }
    }

    foreach ($command in @('ssh', 'scp')) {
        if (-not (Get-Command $command -ErrorAction SilentlyContinue)) {
            Write-Host ("Missing " + $command + ". Enable the Windows OpenSSH Client feature first.") -ForegroundColor Red
            return
        }
    }

    while ($true) {
        Write-Host ''
        Write-Host 'Little Learners migration helper' -ForegroundColor Cyan
        Write-Host '1. Create a fresh backup on the old VPS and download it'
        Write-Host '2. Upload the backup from Downloads and install on the NEW VPS'
        Write-Host '3. Download the existing backup from the old VPS'
        Write-Host '0. Exit'
        $choice = Read-Host 'Choose'
        try {
            switch ($choice) {
                '1' {
                    $address = Read-LittleLearnersHost 'Old VPS IP or hostname'
                    Write-Host 'Let generation jobs finish before continuing. Enter the root SSH password when asked.'
                    $backupCommand = '/usr/bin/flock /var/lib/little-sounds-jobs/generation.lock /usr/bin/python3 /opt/little-sounds/sticker_pack.py create --output /root/stickers/little-sounds-sticker-pack.tar.gz'
                    & ssh @connectionOptions -t ("root@" + $address) $backupCommand
                    if ($LASTEXITCODE -ne 0) { throw 'Creating the backup failed. Download was not started.' }
                    Receive-LittleLearnersBackup $address (Get-LittleLearnersDownloads)
                }
                '2' {
                    $backup = Get-LittleLearnersDownloads
                    if (-not (Test-Path -LiteralPath $backup -PathType Leaf)) {
                        throw ("No backup found at " + $backup + ". Use option 1 or 3 first.")
                    }
                    if ((Get-Item -LiteralPath $backup).Length -eq 0) { throw 'The local backup is empty.' }
                    $address = Read-LittleLearnersHost 'NEW VPS IP or hostname'
                    Write-Host 'Uploading your local backup. Enter the NEW VPS root password when asked.'
                    & scp @connectionOptions $backup ("root@" + $address + ":/root/little-sounds-sticker-pack.tar.gz")
                    if ($LASTEXITCODE -ne 0) { throw 'Backup upload failed. Installation was not started.' }
                    $installCommand = 'curl -fL --retry 3 https://raw.githubusercontent.com/waqaarhussain/little-sounds-kids/main/bootstrap.sh -o /root/little-learners-bootstrap.sh && bash /root/little-learners-bootstrap.sh'
                    & ssh @connectionOptions -t ("root@" + $address) $installCommand
                    if ($LASTEXITCODE -ne 0) { throw 'Installation did not complete. Keep the old VPS and review the output above.' }
                    Write-Host ("Installation finished. Open http://" + $address + "/ and check books and both albums.") -ForegroundColor Green
                    Write-Host 'Add your API key again. Keep the old VPS until the restored content is checked.'
                }
                '3' {
                    $address = Read-LittleLearnersHost 'Old VPS IP or hostname'
                    Receive-LittleLearnersBackup $address (Get-LittleLearnersDownloads)
                }
                '0' { return }
                default { Write-Host 'Choose 1, 2, 3 or 0.' }
            }
        } catch {
            Write-Host $_.Exception.Message -ForegroundColor Red
        }
    }
}

if ($MyInvocation.InvocationName -ne '.') { helper }
