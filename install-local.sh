#!/bin/bash
# Install this checkout in the active Hermes home. No elevated permissions required.
set -euo pipefail
umask 077
src=$(cd "$(dirname "$0")" && pwd -P)
home=${HERMES_HOME:-"$HOME/.hermes"}
id=model-fallback-heuristic
target="$home/plugins/$id"
command -v hermes >/dev/null || { echo "Hermes CLI missing" >&2; exit 1; }
[[ -f "$home/config.yaml" && ! -L "$home/config.yaml" ]] || {
  echo "Expected a regular config.yaml in $home. Check HERMES_HOME." >&2; exit 1;
}
mkdir -p "$home/plugins" "$home/fallback-backups"
backup=$(mktemp -d "$home/fallback-backups/install.XXXXXXXX")
echo "Backup: $backup"
cp -p "$home/config.yaml" "$backup/config.yaml"
mkdir "$backup/new"
cp "$src"/*.py "$src/plugin.yaml" "$backup/new/"
if [[ -e "$target" || -L "$target" ]]; then
  mv "$target" "$backup/previous"
fi
restore() {
  echo "Install failed. Restoring config and plugin." >&2
  if [[ -d "$target" ]]; then mv "$target" "$backup/failed"; fi
  if [[ -e "$backup/previous" || -L "$backup/previous" ]]; then mv "$backup/previous" "$target"; fi
  cp -p "$backup/config.yaml" "$home/config.yaml"
}
trap restore ERR
mv "$backup/new" "$target"
hermes plugins enable "$id"
hermes fallback-heuristic doctor --help
trap - ERR
echo "Installed. Run hermes fallback-heuristic doctor --refresh before enabling strict routing."
