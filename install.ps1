[CmdletBinding()]
param(
    [ValidatePattern('^[0-9a-fA-F]{40}$')]
    [string]$ExpectedRevision,
    [ValidateNotNullOrEmpty()]
    [string]$Config,
    [ValidateNotNullOrEmpty()]
    [string]$InstallDir,
    [ValidateNotNullOrEmpty()]
    [string]$MigrateFrom,
    [switch]$ArchiveIncompleteRecovery,
    [ValidateNotNullOrEmpty()]
    [string]$StateBackupParent,
    [ValidateNotNullOrEmpty()]
    [string]$SetupChoices,
    [ValidateNotNullOrEmpty()]
    [string[]]$OllamaModel,
    [ValidatePattern('^[a-f0-9]{64}$')]
    [string]$ExpectedInstallConfig,
    [switch]$Interactive,
    [switch]$NonInteractive,
    [switch]$FullReinstall,
    [string]$ConfirmFullReinstall,
    [switch]$SkipModelPull,
    [switch]$NoBackupExistingState,
    [switch]$PreserveCurrentState,
    [switch]$SkipTools,
    [switch]$SkipAgentConfig,
    [switch]$SkipService,
    [switch]$LeaveManagedOllamaRunning,
    [switch]$SkipDesktop,
    [switch]$WithDesktop,
    [switch]$SkipOllamaInstall,
    [switch]$SkipLocalNlpPreload,
    [switch]$SkipLayaRuntime,
    [switch]$SkipAstIndex,
    [switch]$SkipPerformance,
    [switch]$SkipProfiling,
    [switch]$SkipTokenEconomy,
    [switch]$SkipCompanionSkills,
    [switch]$AdoptExistingHubBlocks,
    [switch]$ProgressEvents
)

$ErrorActionPreference = 'Stop'
# Reject incompatible requests before probing or installing prerequisites.
if ($Interactive -and $NonInteractive) { throw '-Interactive and -NonInteractive are mutually exclusive.' }
if ($SkipDesktop -and $WithDesktop) { throw '-SkipDesktop and -WithDesktop are mutually exclusive.' }
if ($SetupChoices -and -not $NonInteractive) { throw '-SetupChoices requires -NonInteractive.' }
if ([bool]$InstallDir -ne [bool]$MigrateFrom) { throw '-InstallDir and -MigrateFrom must be supplied together.' }
if ($MigrateFrom -and -not $Config) { throw '-MigrateFrom requires -Config pointing to the existing installed config.toml.' }
if ($ArchiveIncompleteRecovery -and -not $MigrateFrom) { throw '-ArchiveIncompleteRecovery requires -MigrateFrom.' }
if ($ConfirmFullReinstall -and -not $FullReinstall) { throw '-ConfirmFullReinstall requires -FullReinstall.' }
if ($FullReinstall -and $NonInteractive -and -not $ConfirmFullReinstall) { throw 'Non-interactive full reinstall requires -ConfirmFullReinstall.' }
if ($PreserveCurrentState -and ($FullReinstall -or $NoBackupExistingState -or $StateBackupParent)) {
    throw '-PreserveCurrentState cannot be combined with full reinstall or state backup options.'
}
foreach ($option in @('Config', 'SetupChoices')) {
    if ($PSBoundParameters.ContainsKey($option) -and -not (Test-Path -LiteralPath $PSBoundParameters[$option] -PathType Leaf)) {
        throw "-$option must name a readable file: $($PSBoundParameters[$option])"
    }
}
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw 'Git is required to verify the installer source commit.' }
$RevisionOutput = & git -C $Root rev-parse --verify HEAD
if ($LASTEXITCODE -ne 0 -or -not $RevisionOutput) { throw 'Could not resolve installer source commit. Refusing install/update.' }
$ActualRevision = ([string]$RevisionOutput).Trim()
if ($ExpectedRevision -and $ActualRevision -ine $ExpectedRevision) {
    throw "Source checkout does not match expected verified commit $ExpectedRevision. Refusing install/update."
}
$ExpectedRevision = $ActualRevision
$SourceStatus = & git -C $Root status --porcelain=v1 --untracked-files=all
if ($LASTEXITCODE -ne 0) { throw 'Could not inspect source checkout status. Refusing install/update.' }
if ($SourceStatus) { throw 'Source checkout is dirty. Preserve changes, use the verified clean commit, then rerun install/update.' }
Write-Host "[local-ai-hub] Verified clean source commit: $ActualRevision"

function Test-Python311([string]$Exe, [string[]]$Prefix = @()) {
    try {
        & $Exe @Prefix -c "import sys; import venv, ensurepip; raise SystemExit(0 if sys.version_info >= (3,11) else 1)" *> $null
        return $LASTEXITCODE -eq 0
    } catch { return $false }
}

$Python = $null
$PythonPrefix = @()
foreach ($candidate in @(
    @{Exe='py'; Prefix=@('-3.14')},
    @{Exe='py'; Prefix=@('-3.13')},
    @{Exe='py'; Prefix=@('-3.12')},
    @{Exe='py'; Prefix=@('-3.11')},
    @{Exe='python'; Prefix=@()},
    @{Exe='python3'; Prefix=@()}
)) {
    if (Get-Command $candidate.Exe -ErrorAction SilentlyContinue) {
        if (Test-Python311 $candidate.Exe $candidate.Prefix) {
            $Python = $candidate.Exe; $PythonPrefix = $candidate.Prefix; break
        }
    }
}

if (-not $Python -and $env:LOCALAPPDATA) {
    # Discover an existing per-user Python even when its launcher/PATH was not
    # registered (for example, in a terminal opened before Python installation).
    foreach ($version in @('314', '313', '312', '311')) {
        $candidate = Join-Path $env:LOCALAPPDATA "Programs\Python\Python$version\python.exe"
        if ((Test-Path -LiteralPath $candidate -PathType Leaf) -and (Test-Python311 $candidate)) {
            $Python = $candidate; $PythonPrefix = @(); break
        }
    }
}

if (-not $Python) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "Python 3.11+ with venv and ensurepip was not found and winget is unavailable. Install Python 3.11+ and rerun install.ps1; see $(Join-Path $Root 'docs/INSTALLER_RECOVERY.md')."
    }
    Write-Host '[local-ai-hub] Installing Python 3.14 with winget...'
    & winget install --id Python.Python.3.14 -e --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) {
        throw "Python installation failed. See $(Join-Path $Root 'docs/INSTALLER_RECOVERY.md')."
    }
    # winget can install Python before the current PowerShell process sees the new
    # launcher/PATH. Probe both the launcher and the standard per-user install path.
    if ((Get-Command py -ErrorAction SilentlyContinue) -and (Test-Python311 'py' @('-3.14'))) {
        $Python = 'py'; $PythonPrefix = @('-3.14')
    } else {
        $candidate = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python314\python.exe'
        if ((Test-Path $candidate) -and (Test-Python311 $candidate @())) {
            $Python = $candidate; $PythonPrefix = @()
        } else {
            throw "Python 3.14 was installed but is not visible to this process. Open a new terminal and rerun install.ps1; see $(Join-Path $Root 'docs/INSTALLER_RECOVERY.md')."
        }
    }
}

# setup.py creates isolated tool/runtime environments; fail here with a useful
# message rather than much later if this Python build omitted the venv module.
& $Python @PythonPrefix -m venv --help *> $null
if ($LASTEXITCODE -ne 0) { throw "The selected Python build does not provide the stdlib venv module; see $(Join-Path $Root 'docs/INSTALLER_RECOVERY.md')." }

$argsList = @($PythonPrefix) + @((Join-Path $Root 'tools\setup.py'), '--expected-revision', $ExpectedRevision)
if ($Config) { $argsList += @('--config', $Config) }
if ($InstallDir) { $argsList += @('--install-dir', $InstallDir) }
if ($MigrateFrom) { $argsList += @('--migrate-from', $MigrateFrom) }
if ($ArchiveIncompleteRecovery) { $argsList += '--archive-incomplete-recovery' }
if ($StateBackupParent) { $argsList += @('--state-backup-parent', $StateBackupParent) }
if ($SetupChoices) { $argsList += @('--setup-choices', $SetupChoices) }
foreach ($model in $OllamaModel) { $argsList += @('--ollama-model', $model) }
if ($ExpectedInstallConfig) { $argsList += @('--expected-install-config', $ExpectedInstallConfig) }
if ($Interactive) { $argsList += '--interactive' }
if ($NonInteractive) { $argsList += '--non-interactive' }
if ($FullReinstall) { $argsList += '--full-reinstall' }
if ($ConfirmFullReinstall) { $argsList += @('--confirm-full-reinstall', $ConfirmFullReinstall) }
if ($SkipModelPull) { $argsList += '--skip-model-pull' }
if ($NoBackupExistingState) { $argsList += '--no-backup-existing-state' }
if ($PreserveCurrentState) { $argsList += '--preserve-current-state' }
if ($SkipTools) { $argsList += '--skip-tools' }
if ($SkipAgentConfig) { $argsList += '--skip-agent-config' }
if ($SkipService) { $argsList += '--skip-service' }
if ($LeaveManagedOllamaRunning) { $argsList += '--leave-managed-ollama-running' }
if ($SkipDesktop) { $argsList += '--skip-desktop' }
if ($WithDesktop) { $argsList += '--with-desktop' }
if ($SkipOllamaInstall) { $argsList += '--skip-ollama-install' }
if ($SkipLocalNlpPreload) { $argsList += '--skip-local-nlp-preload' }
if ($SkipLayaRuntime) { $argsList += '--skip-laya-runtime' }
if ($SkipAstIndex) { $argsList += '--skip-ast-index' }
if ($SkipPerformance) { $argsList += '--skip-performance' }
if ($SkipProfiling) { $argsList += '--skip-profiling' }
if ($SkipTokenEconomy) { $argsList += '--skip-token-economy' }
if ($SkipCompanionSkills) { $argsList += '--skip-companion-skills' }
if ($AdoptExistingHubBlocks) { $argsList += '--adopt-existing-hub-blocks' }
if ($ProgressEvents) { $argsList += '--progress-events' }
& $Python @argsList
exit $LASTEXITCODE
