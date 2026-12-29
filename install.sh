#!/usr/bin/env sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
EXPECTED_REVISION=""

fail_usage() { echo "$*" >&2; exit 2; }

# Validate a function's positional arguments so the original argv remains intact.
# No eval, word splitting or glob expansion is needed when forwarding paths,
# deletion confirmations and repeatable model selections to Python.
validate_arguments() {
  INTERACTIVE=0 NON_INTERACTIVE=0 FULL_REINSTALL=0 CONFIRMED=0
  SKIP_DESKTOP=0 WITH_DESKTOP=0 SETUP_CHOICES=0
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --profile|--expected-revision|--config|--setup-choices|--ollama-model|--confirm-full-reinstall|--expected-install-config)
        if [ "$#" -lt 2 ] || [ -z "$2" ]; then fail_usage "$1 requires a value."; fi
        case "$2" in --*) fail_usage "$1 requires a value before $2." ;; esac
        case "$1" in
          --profile)
            case "$2" in auto|cpu|integrated|low|balanced|medium|high|max) ;; *) fail_usage "Unsupported profile: $2" ;; esac ;;
          --expected-revision) EXPECTED_REVISION=$2 ;;
          --config|--setup-choices)
            if [ ! -f "$2" ] || [ ! -r "$2" ]; then fail_usage "$1 must name a readable file: $2"; fi
            if [ "$1" = "--setup-choices" ]; then SETUP_CHOICES=1; fi ;;
          --confirm-full-reinstall) CONFIRMED=1 ;;
          --expected-install-config)
            case "$2" in *[!0-9a-f]*) fail_usage "--expected-install-config must be a SHA-256 revision." ;; esac
            if [ "${#2}" -ne 64 ]; then fail_usage "--expected-install-config must be a SHA-256 revision."; fi ;;
        esac
        shift 2 ;;
      --skip-model-pull|--skip-tools|--skip-agent-config|--skip-service|--leave-managed-ollama-running|--skip-ollama-install|--skip-local-nlp-preload|--skip-laya-runtime|--skip-ast-index|--skip-performance|--skip-profiling|--skip-token-economy|--skip-companion-skills|--adopt-existing-hub-blocks|--progress-events)
        shift ;;
      --interactive) INTERACTIVE=1; shift ;;
      --non-interactive) NON_INTERACTIVE=1; shift ;;
      --full-reinstall) FULL_REINSTALL=1; shift ;;
      --skip-desktop) SKIP_DESKTOP=1; shift ;;
      --with-desktop) WITH_DESKTOP=1; shift ;;
      -h|--help)
        cat <<'USAGE'
Usage: ./install.sh [options]
  --expected-revision <40-character-commit-SHA>
  --config <TOML file>             Import configuration, including install/state paths
  --profile auto|cpu|integrated|low|balanced|medium|high|max
  --interactive | --non-interactive
  --setup-choices <JSON file>      Saved component choices; requires --non-interactive
  --skip-desktop | --with-desktop  Keep headless or install the verified desktop
  --ollama-model <model>           Limit model provisioning; repeat for each model
  --full-reinstall --confirm-full-reinstall 'DELETE <state path>'
  --skip-model-pull, --skip-tools, --skip-agent-config, --skip-service,
  --leave-managed-ollama-running  Stop Hub without attempting to stop Ollama
  --skip-ollama-install, --skip-local-nlp-preload, --skip-laya-runtime,
  --skip-ast-index, --skip-performance, --skip-profiling, --skip-token-economy,
  --skip-companion-skills, --adopt-existing-hub-blocks, --progress-events
  --expected-install-config <SHA-256>  Require the reviewed configuration revision
USAGE
        exit 0 ;;
      *) fail_usage "Unknown option: $1" ;;
    esac
  done
  if [ "$INTERACTIVE" = 1 ] && [ "$NON_INTERACTIVE" = 1 ]; then fail_usage "--interactive and --non-interactive are mutually exclusive."; fi
  if [ "$SKIP_DESKTOP" = 1 ] && [ "$WITH_DESKTOP" = 1 ]; then fail_usage "--skip-desktop and --with-desktop are mutually exclusive."; fi
  if [ "$SETUP_CHOICES" = 1 ] && [ "$NON_INTERACTIVE" = 0 ]; then fail_usage "--setup-choices requires --non-interactive."; fi
  if [ "$CONFIRMED" = 1 ] && [ "$FULL_REINSTALL" = 0 ]; then fail_usage "--confirm-full-reinstall requires --full-reinstall."; fi
  if [ "$FULL_REINSTALL" = 1 ] && [ "$NON_INTERACTIVE" = 1 ] && [ "$CONFIRMED" = 0 ]; then fail_usage "Non-interactive full reinstall requires --confirm-full-reinstall."; fi
}

validate_arguments "$@"

if [ -n "$EXPECTED_REVISION" ]; then
  case "$EXPECTED_REVISION" in
    *[!0-9a-fA-F]*) echo "--expected-revision must be a 40-character verified commit SHA." >&2; exit 2 ;;
  esac
  if [ "${#EXPECTED_REVISION}" -ne 40 ]; then echo "--expected-revision must be a 40-character verified commit SHA." >&2; exit 2; fi
fi
if ! command -v git >/dev/null 2>&1; then echo "Git is required to verify the installer source commit." >&2; exit 2; fi
ACTUAL_REVISION=$(git -C "$ROOT" rev-parse --verify HEAD) || { echo "Could not resolve installer source commit." >&2; exit 2; }
if [ "$(printf '%s' "$ACTUAL_REVISION" | tr '[:upper:]' '[:lower:]')" != "$(printf '%s' "$EXPECTED_REVISION" | tr '[:upper:]' '[:lower:]')" ]; then
  if [ -n "$EXPECTED_REVISION" ]; then echo "Source checkout does not match expected verified commit $EXPECTED_REVISION. Refusing install/update." >&2; exit 2; fi
fi
EXPECTED_REVISION=$ACTUAL_REVISION
SOURCE_STATUS=$(git -C "$ROOT" status --porcelain=v1 --untracked-files=all) || { echo "Could not inspect installer source status. Refusing install/update." >&2; exit 2; }
if [ -n "$SOURCE_STATUS" ]; then
  echo "Source checkout is dirty. Preserve changes, use the verified clean commit, then rerun install/update." >&2; exit 2
fi
echo "[local-ai-hub] Verified clean source commit: $ACTUAL_REVISION"

python_ok() {
  "$1" -c 'import sys; import venv, ensurepip; raise SystemExit(0 if sys.version_info >= (3,11) else 1)' >/dev/null 2>&1
}

PYTHON=""
for candidate in python3.14 python3.13 python3.12 python3.11 python3 python; do
  if command -v "$candidate" >/dev/null 2>&1 && python_ok "$candidate"; then
    PYTHON=$candidate
    break
  fi
done

as_root() {
  if [ "$(id -u 2>/dev/null || echo 1)" = "0" ]; then
    "$@"
  elif command -v sudo >/dev/null 2>&1; then
    sudo "$@"
  else
    echo "Administrator privileges are required to install Python automatically." >&2
    return 1
  fi
}

if [ -z "$PYTHON" ]; then
  echo "[local-ai-hub] Python 3.11+ with venv and ensurepip not found; attempting platform package-manager installation."
  case "$(uname -s)" in
    Darwin)
      if command -v brew >/dev/null 2>&1; then
        brew install python@3.14 || { echo "Python installation failed; see $ROOT/docs/INSTALLER_RECOVERY.md." >&2; exit 1; }
        # A newly installed versioned Homebrew formula may not be on this shell's PATH.
        BREW_PYTHON_PREFIX=$(brew --prefix python@3.14)
        if python_ok "$BREW_PYTHON_PREFIX/bin/python3.14"; then PYTHON="$BREW_PYTHON_PREFIX/bin/python3.14"; fi
      else
        echo "Homebrew is required for automatic Python installation on macOS. Install Python 3.11+ and rerun; see $ROOT/docs/INSTALLER_RECOVERY.md." >&2; exit 1
      fi
      ;;
    Linux)
      if command -v apt-get >/dev/null 2>&1; then
        as_root apt-get update || { echo "Python package index update failed; see $ROOT/docs/INSTALLER_RECOVERY.md." >&2; exit 1; }
        VERSIONED_PYTHON=""
        for candidate in python3.14 python3.13 python3.12 python3.11; do
          if apt-cache show "$candidate" >/dev/null 2>&1 && apt-cache show "$candidate-venv" >/dev/null 2>&1; then
            VERSIONED_PYTHON=$candidate
            break
          fi
        done
        if [ -n "$VERSIONED_PYTHON" ]; then
          as_root apt-get install -y "$VERSIONED_PYTHON" "$VERSIONED_PYTHON-venv" || { echo "Python installation failed; see $ROOT/docs/INSTALLER_RECOVERY.md." >&2; exit 1; }
        else
          as_root apt-get install -y python3 python3-venv python3-pip || { echo "Python installation failed; see $ROOT/docs/INSTALLER_RECOVERY.md." >&2; exit 1; }
        fi
      elif command -v dnf >/dev/null 2>&1; then
        as_root dnf install -y python3 python3-pip || { echo "Python installation failed; see $ROOT/docs/INSTALLER_RECOVERY.md." >&2; exit 1; }
      elif command -v zypper >/dev/null 2>&1; then
        as_root zypper --non-interactive install python3 python3-pip || { echo "Python installation failed; see $ROOT/docs/INSTALLER_RECOVERY.md." >&2; exit 1; }
      elif command -v apk >/dev/null 2>&1; then
        as_root apk add --no-cache python3 py3-pip || { echo "Python installation failed; see $ROOT/docs/INSTALLER_RECOVERY.md." >&2; exit 1; }
      elif command -v pacman >/dev/null 2>&1; then
        as_root pacman -S --noconfirm --needed python python-pip || { echo "Python installation failed; see $ROOT/docs/INSTALLER_RECOVERY.md." >&2; exit 1; }
      else
        echo "No supported package manager found. Install Python 3.11+ and rerun; see $ROOT/docs/INSTALLER_RECOVERY.md." >&2; exit 1
      fi
      ;;
    *) echo "Unsupported bootstrap platform. Install Python 3.11+ and run tools/setup.py; see $ROOT/docs/INSTALLER_RECOVERY.md." >&2; exit 1 ;;
  esac
  if [ -z "$PYTHON" ]; then
    for candidate in python3.14 python3.13 python3.12 python3.11 python3 python; do
      if command -v "$candidate" >/dev/null 2>&1 && python_ok "$candidate"; then PYTHON=$candidate; break; fi
    done
  fi
fi

if [ -z "$PYTHON" ]; then echo "Python 3.11+ installation did not produce a usable interpreter; see $ROOT/docs/INSTALLER_RECOVERY.md." >&2; exit 1; fi
if ! "$PYTHON" -m venv --help >/dev/null 2>&1; then
  echo "Python '$PYTHON' does not provide the stdlib venv module required by Local AI Hub; see $ROOT/docs/INSTALLER_RECOVERY.md." >&2
  exit 1
fi
exec "$PYTHON" "$ROOT/tools/setup.py" "$@" --expected-revision "$EXPECTED_REVISION"
