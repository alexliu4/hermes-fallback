#!/bin/bash
# Transactional installation in one explicit Hermes home. Never use sudo.
set -euo pipefail
umask 077
src=$(cd "$(dirname "$0")" && pwd -P)
home=${HERMES_HOME:-"$HOME/.hermes"}
id=model-fallback-heuristic
command -v hermes >/dev/null || { echo "Hermes CLI missing" >&2; exit 1; }
[[ "$home" == /* && -f "$home/config.yaml" && ! -L "$home/config.yaml" ]] || {
  echo "Expected an absolute Hermes home with a regular config.yaml" >&2; exit 1;
}
export HERMES_HOME="$home"
target="$home/plugins/$id"
[[ ! -L "$home/plugins" && ! -L "$home/fallback-backups" ]] || {
  echo "Refusing to modify shared plugin or backup directories" >&2; exit 1;
}
mkdir -p "$home/plugins" "$home/fallback-backups"
lock="$home/fallback-backups/install.lock"
mkdir "$lock" || { echo "Installation already running or left a lock at $lock" >&2; exit 1; }
backup=
committed=0
staged=0
finish() {
  rc=$?
  trap - EXIT
  trap '' INT HUP TERM
  set +e
  if [[ $committed == 0 && $staged == 1 ]]; then
    echo "Restoring prior plugin and config from $backup" >&2
    # The stage disappears only after it was moved to the live path.
    if [[ ! -e "$backup/new" && -d "$target" ]]; then
      mv "$target" "$backup/failed" || echo "Manual restore required: $backup" >&2
    fi
    if [[ -e "$backup/previous" || -L "$backup/previous" ]]; then
      if [[ ! -e "$target" && ! -L "$target" ]]; then
        mv "$backup/previous" "$target" || echo "Restore $backup/previous manually" >&2
      else
        echo "Target occupied. Restore $backup/previous manually" >&2
      fi
    fi
    cp -p "$backup/config.yaml" "$backup/restore" && mv -f "$backup/restore" "$home/config.yaml" ||
      echo "Restore $backup/config.yaml manually" >&2
  fi
  rmdir "$lock"
  exit "$rc"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
backup=$(mktemp -d "$home/fallback-backups/install.XXXXXXXX")
echo "Backup: $backup"
cp -p "$home/config.yaml" "$backup/config.yaml"
mkdir "$backup/new"
for file in __init__.py cli.py config_sync.py handlers.py heuristics.py onboarding.py reasoning.py reliability.py schemas.py plugin.yaml; do
  cp "$src/$file" "$backup/new/"
done
python3 - "$backup/new" <<'PY'
from pathlib import Path
import sys
stage = Path(sys.argv[1])
for path in stage.glob("*.py"):
    compile(path.read_bytes(), str(path), "exec")
manifest = (stage / "plugin.yaml").read_text().splitlines()
if "name: model-fallback-heuristic" not in manifest or "version: 0.4.1" not in manifest:
    raise SystemExit("Unexpected plugin manifest")
PY
staged=1
if [[ -e "$target" || -L "$target" ]]; then
  mv "$target" "$backup/previous"
fi
mv "$backup/new" "$target"
hermes plugins enable "$id"
result=$(hermes fallback-heuristic verify-install)
printf '%s\n' "$result"
grep -Fxq 'Verified model-fallback-heuristic 0.4.1' <<<"$result"
committed=1
echo "Installed. Run hermes fallback-heuristic doctor --refresh to check routes."
