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
    [switch]$SkipAgentConfig,
    [switch]$AllowModelDownloads,
    [ValidateNotNullOrEmpty()]
    [string[]]$CandidatePaths,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
if ($Interactive -and $NonInteractive) { throw '-Interactive and -NonInteractive are mutually exclusive.' }
if ($SkipDesktop -and $WithDesktop) { throw '-SkipDesktop and -WithDesktop are mutually exclusive.' }
if ($SetupChoices -and -not $NonInteractive) { throw '-SetupChoices requires -NonInteractive.' }
if ($Config -and -not (Test-Path -LiteralPath $Config -PathType Leaf)) { throw "-Config must name a readable file: $Config" }
if ($SetupChoices -and -not (Test-Path -LiteralPath $SetupChoices -PathType Leaf)) { throw "-SetupChoices must name a readable file: $SetupChoices" }

$Root = $PSScriptRoot
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw 'Git is required to identify the development source commit.' }
$RevisionOutput = & git -C $Root rev-parse --verify HEAD
if ($LASTEXITCODE -ne 0 -or -not $RevisionOutput) { throw 'Could not resolve development source commit.' }
$ActualRevision = ([string]$RevisionOutput).Trim()
if ($ExpectedRevision -and $ActualRevision -ine $ExpectedRevision) {
    throw "Source checkout does not match expected commit $ExpectedRevision."
}
$ExpectedRevision = $ActualRevision
$DirtyStatus = @(& git -C $Root -c core.quotepath=false status --porcelain=v1 --untracked-files=all)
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

$SourceRoot = $Root
$CandidateRoot = $null
$CandidateMode = $PSBoundParameters.ContainsKey('CandidatePaths')
if ($CandidateMode) {
    if (-not $CandidatePaths -or $CandidatePaths.Count -eq 0) { throw '-CandidatePaths requires at least one path.' }

    $DirtyMap = @{}
    foreach ($StatusLine in $DirtyStatus) {
        if ($StatusLine.Length -lt 4 -or $StatusLine[2] -ne ' ') { throw 'Could not parse source dirty paths safely.' }
        $StatusCode = $StatusLine.Substring(0, 2)
        $StatusPath = $StatusLine.Substring(3)
        if ($StatusCode.Contains('R') -or $StatusCode.Contains('C')) {
            $RenameParts = $StatusPath -split ' -> ', 2
            foreach ($RenamePath in $RenameParts) { $DirtyMap[$RenamePath.Replace('\', '/')] = 'ambiguous' }
        } else {
            $DirtyMap[$StatusPath.Replace('\', '/')] = $StatusCode
        }
    }

    $SelectedPaths = @()
    $SeenPaths = @{}
    $RootPrefix = [IO.Path]::GetFullPath($Root).TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
    foreach ($RawPath in $CandidatePaths) {
        if ([string]::IsNullOrWhiteSpace($RawPath) -or $RawPath.Contains("`n") -or $RawPath.Contains("`r") -or [IO.Path]::IsPathRooted($RawPath)) {
            throw "Invalid candidate path: $RawPath"
        }
        $RelativePath = $RawPath.Replace('\', '/')
        if ($RelativePath.Split('/') -contains '..' -or $RelativePath.Split('/') -contains '.') {
            throw "Candidate path must be a normalized repository-relative path: $RawPath"
        }
        $FullPath = [IO.Path]::GetFullPath((Join-Path $Root $RelativePath))
        if (-not $FullPath.StartsWith($RootPrefix, [StringComparison]::OrdinalIgnoreCase)) { throw "Candidate path escapes source root: $RawPath" }
        if ($SeenPaths.ContainsKey($RelativePath)) { throw "Duplicate candidate path: $RawPath" }
        if (-not $DirtyMap.ContainsKey($RelativePath)) { throw "Candidate path is not dirty: $RawPath" }
        if ($DirtyMap[$RelativePath] -eq 'ambiguous') { throw "Rename/copy candidate paths are not supported: $RawPath" }
        $SeenPaths[$RelativePath] = $true
        $SelectedPaths += $RelativePath
    }

    $CandidateRoot = Join-Path ([IO.Path]::GetTempPath()) ("local-ai-hub-candidate-" + [guid]::NewGuid().ToString('N'))
    try {
        & git clone --quiet --shared --no-checkout --no-tags $Root $CandidateRoot
        if ($LASTEXITCODE -ne 0) { throw 'Could not create isolated source candidate.' }
        & git -C $CandidateRoot checkout --quiet --detach $ExpectedRevision
        if ($LASTEXITCODE -ne 0) { throw 'Could not check out pinned candidate source revision.' }

        foreach ($RelativePath in $SelectedPaths) {
            $SourcePath = Join-Path $Root $RelativePath
            $TargetPath = Join-Path $CandidateRoot $RelativePath
            if (Test-Path -LiteralPath $SourcePath) {
                $CurrentPath = [IO.Path]::GetFullPath($SourcePath)
                while ($CurrentPath.StartsWith($RootPrefix, [StringComparison]::OrdinalIgnoreCase)) {
                    if (Test-Path -LiteralPath $CurrentPath) {
                        $CurrentItem = Get-Item -LiteralPath $CurrentPath -Force
                        if ($CurrentItem.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                            throw "Candidate path cannot traverse links or junctions: $RelativePath"
                        }
                    }
                    $CurrentPath = Split-Path -Parent $CurrentPath
                }
                $SourceItem = Get-Item -LiteralPath $SourcePath -Force
                if ($SourceItem.PSIsContainer -or ($SourceItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                    throw "Candidate path must be a regular file: $RelativePath"
                }
                $TargetDirectory = Split-Path -Parent $TargetPath
                if (-not (Test-Path -LiteralPath $TargetDirectory -PathType Container)) {
                    New-Item -ItemType Directory -Path $TargetDirectory -Force | Out-Null
                }
                $SourceHash = (Get-FileHash -LiteralPath $SourcePath -Algorithm SHA256).Hash
                Copy-Item -LiteralPath $SourcePath -Destination $TargetPath -Force
                $CopiedHash = (Get-FileHash -LiteralPath $TargetPath -Algorithm SHA256).Hash
                $CurrentHash = (Get-FileHash -LiteralPath $SourcePath -Algorithm SHA256).Hash
                if ($SourceHash -ne $CopiedHash -or $SourceHash -ne $CurrentHash) {
                    throw "Candidate source changed while copying: $RelativePath"
                }
            } elseif (Test-Path -LiteralPath $TargetPath) {
                Remove-Item -LiteralPath $TargetPath -Force
            }
        }

        $CandidateStatus = @(& git -C $CandidateRoot -c core.quotepath=false status --porcelain=v1 --untracked-files=all)
        if ($LASTEXITCODE -ne 0) { throw 'Could not verify isolated candidate paths.' }
        $ActualPaths = @()
        foreach ($StatusLine in $CandidateStatus) {
            if ($StatusLine.Length -lt 4 -or $StatusLine[2] -ne ' ') { throw 'Isolated candidate status could not be parsed safely.' }
            $StatusCode = $StatusLine.Substring(0, 2)
            if ($StatusCode.Contains('R') -or $StatusCode.Contains('C')) { throw 'Isolated candidate contains ambiguous rename/copy status.' }
            $ActualPaths += $StatusLine.Substring(3)
        }
        $ExpectedPaths = @($SelectedPaths | Sort-Object -CaseSensitive)
        $ActualPaths = @($ActualPaths | Sort-Object -CaseSensitive)
        if (($ExpectedPaths -join [char]0) -cne ($ActualPaths -join [char]0)) {
            throw 'Isolated candidate dirty paths differ from -CandidatePaths.'
        }
        $CandidateEvidence = @()
        foreach ($RelativePath in $SelectedPaths) {
            $TargetPath = Join-Path $CandidateRoot $RelativePath
            if (Test-Path -LiteralPath $TargetPath -PathType Leaf) {
                $TargetItem = Get-Item -LiteralPath $TargetPath -Force
                if ($TargetItem.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                    throw "Candidate path cannot resolve to a link or junction: $RelativePath"
                }
                $CandidateHash = (Get-FileHash -LiteralPath $TargetPath -Algorithm SHA256).Hash.ToLowerInvariant()
                $CandidateEvidence += "$RelativePath sha256=$CandidateHash"
            } else {
                $CandidateEvidence += "$RelativePath deleted"
            }
        }
        $SourceRoot = $CandidateRoot
    } catch {
        if ($CandidateRoot -and (Test-Path -LiteralPath $CandidateRoot)) {
            Remove-Item -LiteralPath $CandidateRoot -Recurse -Force
        }
        throw
    }
}

$SetupArgs = @(
    (Join-Path $SourceRoot 'tools\setup.py'),
    '--expected-revision', $ExpectedRevision,
    '--allow-dirty-source'
)
if ($CandidateMode) { $SetupArgs += '--candidate-runtime-overlay' }
if ($Profile) { $SetupArgs += @('--profile', $Profile) }
if ($Config) {
    $SetupArgs += @('--config', $Config)
}
if ($SetupChoices) {
    $SetupArgs += @('--setup-choices', $SetupChoices)
}
if ($Interactive) { $SetupArgs += '--interactive' }
if ($NonInteractive) { $SetupArgs += '--non-interactive' }
if ($WithDesktop) { $SetupArgs += '--with-desktop' }
if ($SkipDesktop) { $SetupArgs += '--skip-desktop' }
if ($SkipAgentConfig) { $SetupArgs += '--skip-agent-config' }
if (-not $AllowModelDownloads) {
    $SetupArgs += @('--skip-model-pull', '--skip-local-nlp-preload')
}

Write-Host "Development install from HEAD $ExpectedRevision"
if ($CandidateMode) {
    Write-Host "Exact dirty-path candidate: $($SelectedPaths.Count) path(s)"
    foreach ($EvidenceLine in $CandidateEvidence) { Write-Host "  $EvidenceLine" }
} elseif ($DirtyStatus.Count) {
    Write-Host "Dirty entries in source tree: $($DirtyStatus.Count)"
} else {
    Write-Host 'Working tree is clean; development mode remains explicit.'
}
Write-Host 'Existing setup config and state are handled by the normal update transaction; full reinstall is not requested.'
if ($DryRun) {
    $DisplayCommand = @($Python) + $PythonPrefix + $SetupArgs
    Write-Host ('Dry run only: ' + ($DisplayCommand -join ' '))
    if ($CandidateRoot -and (Test-Path -LiteralPath $CandidateRoot)) {
        Remove-Item -LiteralPath $CandidateRoot -Recurse -Force
    }
    exit 0
}

try {
    & $Python @PythonPrefix $SetupArgs
    exit $LASTEXITCODE
} finally {
    if ($CandidateRoot -and (Test-Path -LiteralPath $CandidateRoot)) {
        Remove-Item -LiteralPath $CandidateRoot -Recurse -Force
    }
}
