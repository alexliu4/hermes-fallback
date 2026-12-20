#!/bin/bash
# Run in a clean, separate home. Never switch the caller's active profile.
set -euo pipefail
umask 077
src=$(cd "$(dirname "$0")" && pwd -P)
if [[ $# -eq 0 ]]; then
  lab=$(mktemp -d "${TMPDIR:-/tmp}/hermes-fallback.XXXXXXXX")
  lab=$(cd "$lab" && pwd -P)
  mkdir "$lab/.hermes" "$lab/work"
  printf '%s\n' 'fallback_heuristics: false' > "$lab/.hermes/config.yaml"
  printf '%s\n' "$lab" > "$lab/.fallback-lab"
  echo "New test home: $lab"
  printf 'For later commands run: export LAB=%q\n' "$lab"
  set -- "$lab" install
fi
lab=$1
shift
[[ "$lab" == /* && "$lab" != "$HOME" && -f "$lab/.fallback-lab" &&
    "$(cat "$lab/.fallback-lab")" == "$lab" && ! -L "$lab/.hermes" &&
    -d "$lab/.hermes" && -d "$lab/work" ]] || { echo "Invalid lab directory" >&2; exit 2; }
cd "$lab/work"
run_lab() {
  env -i PATH="$PATH" HOME="$lab" HERMES_HOME="$lab/.hermes" TMPDIR="$lab/work" \
    TERM="${TERM:-xterm}" LANG="${LANG:-en_US.UTF-8}" PYTHONNOUSERSITE=1 "$@"
}
case "${1:-}" in
  install)
    run_lab bash "$src/install-local.sh"
    run_lab hermes fallback-heuristic set enabled=true auto_sync_config=true \
      reliability=true strict_free_only=true free_only=true providers=openrouter,nous \
      one_per_provider=true require_tools=true
    run_lab hermes fallback-heuristic check-handoff
    ;;
  tests)
    cd "$src"
    run_lab python3 -m unittest discover -s tests -p test_reliability.py -v
    ;;
  doctor|verify-install|check-handoff|sync|reset-health)
    run_lab hermes fallback-heuristic "$@"
    ;;
  model)
    run_lab hermes model
    ;;
  hello)
    run_lab hermes chat --provider openrouter -m 'nvidia/nemotron-3-ultra-550b-a55b:free' -q 'Reply with only hello.'
    ;;
  *) echo 'Use install, tests, doctor, verify-install, sync, reset-health, model or hello' >&2; exit 2 ;;
esac
