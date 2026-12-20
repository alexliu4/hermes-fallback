# Reliability mode on macOS

This branch includes live free catalog discovery. The additional routing policy is opt-in.
Use an up-to-date Hermes build with the transform_api_error_classification hook.
Run as your normal user in the same Hermes home as the gateway. If your plugin has a
different installation folder, resolve the duplicate before proceeding.

## Install and back up

Finish active jobs, exit other Hermes sessions, and stop your gateway if running.
Check the plugin list and your active home. This script expects a regular config.yaml
and the standard plugin directory. It copies this checkout's Python modules and
manifest. You can move the checkout later. Keep the printed backup path private.

```bash
hermes --version
hermes plugins list
hermes gateway stop
git clone --branch feat/reliable-free-failover --single-branch https://github.com/alexliu4/hermes-fallback.git ~/hermes-fallback-reliability
cd ~/hermes-fallback-reliability
bash install-local.sh
hermes fallback-heuristic doctor --refresh
```

The installer saves config.yaml and moves any previous standard install into a private
directory under the active Hermes home. It rolls back if enabling the plugin or checking
the doctor command returns an error. It never copies auth.json or .env.
Keep using the fork for updates. A catalog update could reinstall upstream.

## Configure and verify

For missing Nous credentials, run `hermes model`, complete Nous Portal login and
reselect your desired primary on OpenRouter. This may change the active model.
Check /status in a fresh session. A Portal login and an OpenRouter key are independent.

```bash
hermes fallback-heuristic set enabled=true auto_sync_config=true reliability=true strict_free_only=true free_only=true providers=openrouter,nous one_per_provider=true require_tools=true
hermes fallback-heuristic sync
hermes fallback-heuristic doctor --refresh
hermes fallback-heuristic doctor --json
```

Look for a healthy free OpenRouter fallback and a usable Nous login. Unknown endpoint
health means no conclusive telemetry. Configured indicates local credentials only.
Existing explicit rules take precedence over default provider preferences. Manual routes
come first. Ineligible manual entries appear as parked and retain their positions.
Use the plugin CLI to edit parked entries. Run sync after changing credentials or rules.
If nothing qualifies, check the catalog, auth and any minimum size/context filters.

Run the simulated failure suite from the checkout using Python 3.11+ with PyYAML.
It uses a temporary profile, synthetic catalogs and simulated inference. The dispatcher
test skips if the Hermes Python package cannot be imported.

```bash
python3 -m unittest discover -s tests -p test_reliability.py -v
```

Use the Python interpreter from your Hermes environment if the system Python lacks dependencies.
After checking doctor, run a fresh CLI test. This sends one prompt and normal Hermes context
to your configured provider. Use a non-sensitive profile. Check the actual served model
in provider activity, since /status can show the saved primary during a temporary rewrite.

```bash
hermes chat --provider openrouter -m 'nvidia/nemotron-3-ultra-550b-a55b:free' -q 'Reply with only hello.'
hermes fallback-heuristic doctor
hermes gateway start
```

Start the gateway only if you use it. If Ultra is healthy it should answer directly.
A simulated failure is preferable to intentionally breaking real credentials.
The plugin also supports /fallback doctor. To retry before cooldown expiry, use
`hermes fallback-heuristic reset-health` then `hermes fallback-heuristic sync`.
This clears all local cooldowns in the profile. It does not repair expired logins.

## Routing boundaries

* Only the public OpenRouter and Nous catalogs are supported in strict mode. Both zero
  pricing and a :free ID are required. Unknown prices, alternate hosts and explicit
  model arrays or paid plugin options are rejected. A verified same-provider alternative
  may replace the request. If none exists, in-process execution is withheld. An isolated
  host cannot wrap execution, so its request hook instead emits a non-routable placeholder
  without the original messages. The caller may report a generic error.
* Hermes owns same-turn cross-provider retries. The classification hook recognizes the
  NVIDIA degraded-function 400 and requests failover. A real schema 400 does not
  quarantine the route. A running agent can already have a snapshot of an older chain.
  The next turn refreshes eligibility. Execution middleware never calls downstream twice.
* This is a routing guard, not an account spending cap. Calls outside plugin middleware,
  auxiliary models, unrelated tools, host failures and catalog changes between refreshes
  can escape the policy. Use provider-side limits as a separate protection.
* Successful catalog results are cached up to five minutes. OpenRouter endpoint
  metadata is cached for 60 seconds (20 seconds for unknown). Each policy pass checks
  up to eight IDs within a 2.5-second scheduling budget, separate from catalog and
  authentication calls. No inference is used to probe endpoints. Nous may refresh login.
* The profile's fallback-health/routes.sqlite3 stores route IDs, classifications, times,
  counts and an auth-change fingerprint. Rate limits honor Retry-After up to seven days.
  Outages start at five minutes, doubling to one hour. Auth failures expire on detected
  credential changes or after 24 hours. The next eligible request probes recovery.
  Reliability mode retains the saved primary. Explicit user switches are respected.
* To use health checks without strict pricing, set strict_free_only=false. Disabling
  heuristics restores user routes, including any previously parked paid entries.

## Roll back

Stop active sessions first. Replace the backup path below with the installer output.
This restores the whole backed-up config, so review any intervening changes first.

```bash
hermes gateway stop
home="${HERMES_HOME:-$HOME/.hermes}"
backup="/replace/with/printed/backup/path"
plugin="$home/plugins/model-fallback-heuristic"
(
  set -eu
  test -f "$backup/config.yaml"
  test ! -e "$backup/replaced"
  cp -p "$home/config.yaml" "$backup/config.before-rollback.yaml"
  mv "$plugin" "$backup/replaced"
  if [ -e "$backup/previous" ] || [ -L "$backup/previous" ]; then
    mv "$backup/previous" "$plugin"
  fi
  cp -p "$backup/config.yaml" "$home/config.yaml"
)
hermes plugins list
```

Restart the gateway after verifying the previous plugin and configuration.
