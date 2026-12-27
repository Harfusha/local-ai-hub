[CmdletBinding()]
param(
    [ValidateSet('auto','cpu','integrated','low','balanced','medium','high','max')]
    [string]$Profile,
    [ValidateNotNullOrEmpty()]
    [string]$Config,
    [ValidateNotNullOrEmpty()]
    [string]$SetupChoices,
    [ValidatePattern('^[0-9a-fA-F]{40}$')]
    [string]$ExpectedRevision,
    [switch]$Interactive,
    [switch]$NonInteractive,
    [switch]$WithDesktop,
    [switch]$SkipDesktop,
    [switch]$AllowModelDownloads,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
if ($Interactive -and $NonInteractive) { throw '-Interactive and -NonInteractive are mutually exclusive.' }
if ($SkipDesktop -and $WithDesktop) { throw '-SkipDesktop and -WithDesktop are mutually exclusive.' }
if ($SetupChoices -and -not $NonInteractive) { throw '-SetupChoices requires -NonInteractive.' }

$Root = $PSScriptRoot
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw 'Git is required to identify the development source commit.' }
$RevisionOutput = & git -C $Root rev-parse --verify HEAD
if ($LASTEXITCODE -ne 0 -or -not $RevisionOutput) { throw 'Could not resolve development source commit.' }
$ActualRevision = ([string]$RevisionOutput).Trim()
if ($ExpectedRevision -and $ActualRevision -ine $ExpectedRevision) {
    throw "Source checkout does not match expected commit $ExpectedRevision."
}
$ExpectedRevision = $ActualRevision
$DirtyStatus = @(& git -C $Root status --porcelain=v1 --untracked-files=all)
if ($LASTEXITCODE -ne 0) { throw 'Could not inspect development source status.' }

$Python = $null
$PythonPrefix = @()
$VenvPython = Join-Path $Root '.venv\Scripts\python.exe'
$PythonCheck = 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'
function Test-DevPython([string]$Executable, [string[]]$Prefix = @()) {
    try {
        & $Executable @Prefix -c $PythonCheck 2>&1 | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

$PythonCommand = Get-Command python -ErrorAction SilentlyContinue
if ($PythonCommand -and ([IO.Path]::GetFullPath($PythonCommand.Source) -ine [IO.Path]::GetFullPath($VenvPython)) -and
        (Test-DevPython $PythonCommand.Source)) {
    $Python = $PythonCommand.Source
}
if (-not $Python) {
    $PythonCommand = Get-Command py -ErrorAction SilentlyContinue
    if ($PythonCommand) {
        foreach ($Version in @('3.14','3.13','3.12','3.11')) {
            $CandidatePrefix = @("-$Version")
            if (Test-DevPython $PythonCommand.Source $CandidatePrefix) {
                $Python = $PythonCommand.Source
                $PythonPrefix = $CandidatePrefix
                break
            }
        }
    }
}
if (-not $Python) { throw 'Python 3.11+ outside the managed .venv is required. Use the standard install.ps1 bootstrap if missing.' }

$SetupArgs = @(
    (Join-Path $Root 'tools\setup.py'),
    '--expected-revision', $ExpectedRevision,
    '--allow-dirty-source'
)
if ($Profile) { $SetupArgs += @('--profile', $Profile) }
if ($Config) {
    if (-not (Test-Path -LiteralPath $Config -PathType Leaf)) { throw "-Config must name a readable file: $Config" }
    $SetupArgs += @('--config', $Config)
}
if ($SetupChoices) {
    if (-not (Test-Path -LiteralPath $SetupChoices -PathType Leaf)) { throw "-SetupChoices must name a readable file: $SetupChoices" }
    $SetupArgs += @('--setup-choices', $SetupChoices)
}
if ($Interactive) { $SetupArgs += '--interactive' }
if ($NonInteractive) { $SetupArgs += '--non-interactive' }
if ($WithDesktop) { $SetupArgs += '--with-desktop' }
if ($SkipDesktop) { $SetupArgs += '--skip-desktop' }
if (-not $AllowModelDownloads) {
    $SetupArgs += @('--skip-model-pull', '--skip-local-nlp-preload')
}

Write-Host "Development install from HEAD $ExpectedRevision"
if ($DirtyStatus.Count) {
    Write-Host "Dirty entries in source tree: $($DirtyStatus.Count)"
} else {
    Write-Host 'Working tree is clean; development mode remains explicit.'
}
Write-Host 'Existing setup config and state are handled by the normal update transaction; full reinstall is not requested.'
if ($DryRun) {
    $DisplayCommand = @($Python) + $PythonPrefix + $SetupArgs
    Write-Host ('Dry run only: ' + ($DisplayCommand -join ' '))
    exit 0
}

& $Python @PythonPrefix $SetupArgs
exit $LASTEXITCODE
