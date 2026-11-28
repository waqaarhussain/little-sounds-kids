$ErrorActionPreference = 'Stop'
$tokens = $null
$parseErrors = $null
[System.Management.Automation.Language.Parser]::ParseFile(
    (Join-Path $PSScriptRoot '..\helper.ps1'), [ref]$tokens, [ref]$parseErrors
) | Out-Null
if ($parseErrors.Count) { throw ($parseErrors | Out-String) }
. (Join-Path $PSScriptRoot '..\helper.ps1')

$oldDownloads = $env:LITTLE_LEARNERS_DOWNLOADS
$env:LITTLE_LEARNERS_DOWNLOADS = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $env:LITTLE_LEARNERS_DOWNLOADS | Out-Null
$backup = Join-Path $env:LITTLE_LEARNERS_DOWNLOADS 'little-sounds-sticker-pack.tar.gz'

function global:Read-Host {
    param([string]$Prompt)
    if ($global:LLAnswers.Count -eq 0) { throw 'Unexpected helper prompt' }
    return $global:LLAnswers.Dequeue()
}
function global:ssh {
    $global:LLCalls.Add(@{Command='ssh'; Arguments=@($args)}) | Out-Null
    $global:LLTrustCalls.Add(@{Arguments=@($args)}) | Out-Null
    $global:LASTEXITCODE = 0
    if ($global:LLFailSsh) { $global:LASTEXITCODE = 7 }
}
function global:scp {
    $global:LLCalls.Add(@{Command='scp'; Arguments=@($args)}) | Out-Null
    $global:LLTrustCalls.Add(@{Arguments=@($args)}) | Out-Null
    $global:LASTEXITCODE = 0
    if ($global:LLFailUpload) {
        $global:LASTEXITCODE = 9
        return
    }
    if ($args[-2] -like 'root@*') {
        [IO.File]::WriteAllText($args[-1], 'downloaded fixture')
    }
}
function Reset-Fixture([string[]]$Answers) {
    $global:LLAnswers = New-Object System.Collections.Queue
    foreach ($answer in $Answers) { $global:LLAnswers.Enqueue($answer) }
    $global:LLCalls = New-Object System.Collections.ArrayList
    $global:LLFailSsh = $false
    $global:LLFailUpload = $false
}
function Assert-True($Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}
$global:LLTrustCalls = New-Object System.Collections.ArrayList
try {
    [IO.File]::WriteAllText($backup, 'original fixture')
    Reset-Fixture @('2','203.0.113.10','0')
    helper
    Assert-True ($global:LLCalls.Count -eq 2) 'Expected upload followed by installation'
    Assert-True ($global:LLCalls[0].Command -eq 'scp') 'Upload must happen before installation'
    Assert-True ($global:LLCalls[0].Arguments[-1] -eq 'root@203.0.113.10:/root/little-sounds-sticker-pack.tar.gz') 'Wrong remote backup destination'
    Assert-True ($global:LLCalls[1].Arguments[-1] -like '*bootstrap.sh*') 'Installer bootstrap was not invoked'

    Reset-Fixture @('2','203.0.113.10','0')
    $global:LLFailUpload = $true
    helper
    Assert-True ($global:LLCalls.Count -eq 1) 'Failed upload must not start installation'

    Reset-Fixture @('3','203.0.113.20','0')
    helper
    Assert-True ([IO.File]::ReadAllText($backup) -eq 'downloaded fixture') 'Download was not saved'
    $previous = @(Get-ChildItem -LiteralPath $env:LITTLE_LEARNERS_DOWNLOADS -Filter '*.previous-*')
    Assert-True ($previous.Count -eq 1) 'Previous backup was not preserved'
    Assert-True ([IO.File]::ReadAllText($previous[0].FullName) -eq 'original fixture') 'Previous backup was damaged'

    Reset-Fixture @('1','203.0.113.20','0')
    $global:LLFailSsh = $true
    helper
    Assert-True ($global:LLCalls.Count -eq 1) 'Failed backup creation must not download an older file'

    Reset-Fixture @('2','example.com; id','0')
    helper
    Assert-True ($global:LLCalls.Count -eq 0) 'Invalid server address was not rejected'
    foreach ($call in $global:LLTrustCalls) {
        Assert-True ($call.Arguments -contains 'StrictHostKeyChecking=no') 'Helper connection did not enable requested automatic host trust'
        Assert-True ($call.Arguments -contains 'UserKnownHostsFile=NUL') 'Helper connection still uses the saved host-key file'
    }
    Write-Host 'PowerShell helper transfer, automatic host trust and failure checks passed.'
} finally {
    Remove-Item -LiteralPath $env:LITTLE_LEARNERS_DOWNLOADS -Recurse -Force
    $env:LITTLE_LEARNERS_DOWNLOADS = $oldDownloads
    foreach ($name in @('Read-Host','ssh','scp','helper')) {
        Remove-Item ("Function:\global:" + $name) -ErrorAction SilentlyContinue
    }
}

$global:LASTEXITCODE = 0
