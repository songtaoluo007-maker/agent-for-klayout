#!/usr/bin/env bash
# One-click installer & updater for Agent Channel for KLayout (Linux / macOS, v5.1 / grain 0.5.1)
# Usage:
#   ./install.sh                # Safe copy install (recommended for teams)
#   ./install.sh --dev-link     # Symlink install (for developers)
#   ./install.sh --skip-pip     # Skip pip install (air-gapped intranet)
#   ./install.sh --uninstall    # Remove installed salt grain

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$SCRIPT_DIR/plugin"
KLAYOUT_SALT="${KLAYOUT_SALT_DIR:-$HOME/.klayout/salt}"
DST="$KLAYOUT_SALT/agent_for_klayout"
KLINK_SALT="$KLAYOUT_SALT/klink_plugin"

DEV_LINK=0
SKIP_PIP=0
UNINSTALL=0
PYTHON_OVERRIDE=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dev-link) DEV_LINK=1; shift ;;
    --skip-pip) SKIP_PIP=1; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    --python) PYTHON_OVERRIDE="${2:-}"; shift 2 ;;
    -h|--help)
      echo "Usage: $0 [--dev-link] [--skip-pip] [--uninstall] [--python /path/to/python3]"
      exit 0 ;;
    *) echo "[FAIL] Unknown option: $1"; exit 1 ;;
  esac
done

if [[ "$UNINSTALL" -eq 1 ]]; then
  echo "[Agent Installer] Removing $DST ..."
  rm -rf "$DST"
  echo "[OK] Removed $DST (personal memory in ~/.klayout/agent_channel or ~/KLayout/agent_channel preserved)."
  exit 0
fi

if [[ ! -f "$SRC/grain.xml" ]]; then
  echo "[FAIL] Missing $SRC/grain.xml. Run this script from the repository root."
  exit 1
fi

find_python() {
  local cand
  for cand in "$PYTHON_OVERRIDE" python3 python; do
    [[ -z "$cand" ]] && continue
    if command -v "$cand" >/dev/null 2>&1; then
      if "$cand" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >/dev/null 2>&1; then
        command -v "$cand"
        return 0
      fi
    fi
  done
  return 1
}

echo "[1/4] Checking Python 3.10+ ..."
PY_EXE="$(find_python || true)"
if [[ -z "$PY_EXE" ]]; then
  echo "[FAIL] Python 3.10+ not found. Please install Python 3.10+ or pass --python /path/to/python3."
  exit 1
fi
PY_VER="$("$PY_EXE" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])')"
echo "  [OK] Python $PY_VER ($PY_EXE)"

if [[ "$SKIP_PIP" -eq 0 ]]; then
  echo "[2/4] Installing/verifying klayout-klink & pillow + klink KLayout plugin ..."
  if ! "$PY_EXE" -c "import klink, PIL" >/dev/null 2>&1; then
    "$PY_EXE" -m pip install --upgrade klayout-klink pillow || echo "  [WARN] pip install failed; install wheels manually or use --skip-pip."
  else
    echo "  [OK] klink & Pillow already installed"
  fi
  if [[ ! -f "$KLINK_SALT/grain.xml" ]]; then
    "$PY_EXE" -m klink.cli plugin install || klink plugin install || true
  fi
  if [[ -f "$KLINK_SALT/grain.xml" ]]; then
    echo "  [OK] klink_plugin ready at $KLINK_SALT"
  else
    echo "  [WARN] klink_plugin not detected at $KLINK_SALT; run 'klink plugin install' manually if needed."
  fi
else
  echo "[2/4] Skipped pip install (--skip-pip)"
fi

echo "[3/4] Installing Agent Channel plugin into $DST ..."
mkdir -p "$KLAYOUT_SALT"
rm -rf "$DST"

if [[ "$DEV_LINK" -eq 1 ]]; then
  ln -s "$SRC" "$DST"
  echo "  [OK] Symlinked $DST -> $SRC"
else
  mkdir -p "$DST"
  cp -R "$SRC"/. "$DST"/
  find "$DST" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
  find "$DST" -name "*.pyc" -delete 2>/dev/null || true
  echo "  [OK] Copied plugin safely into $DST"
fi

echo "[4/4] Post-install check ..."
if [[ -f "$DST/grain.xml" ]]; then
  echo "  [OK] Agent grain verified: $DST/grain.xml"
else
  echo "  [FAIL] Missing $DST/grain.xml"
  exit 1
fi

echo ""
echo "================ Installation Complete ================"
echo "Restart KLayout in edit mode:"
echo "  klayout -e"
echo "Then click the '诊断' (Doctor) button in the Agent sidebar to verify klink & API connectivity."
