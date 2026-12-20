# Testing 0.4.1 on macOS

Use a fresh test home before installing in the profile that runs your gateway.
The helper makes a temporary home with its own default Hermes profile, config,
plugin directory, working directory and health database. It launches each command
with a clean environment and separate HOME and HERMES_HOME. A regular named
profile can still consult the default account store. This helper avoids that
shared root. It never switches your preferred profile or starts a gateway.

This is configuration isolation. It runs as your macOS user and cannot isolate
the OS keychain, browser sign-ins or filesystem access. Only use trusted plugin
code. Use the actual Hermes executable on PATH and a recent Python 3.11+.
The installer requires Hermes's in-process middleware and error classification
hooks. Keep existing plugin isolation protections in place if the check refuses
your installation.

## 1. Create the test profile

Keep your production gateway running. From Terminal, use a fresh checkout.

```bash
git clone --single-branch --branch feat/reliable-free-failover https://github.com/alexliu4/hermes-fallback.git ~/hermes-fallback-lab-041
cd ~/hermes-fallback-lab-041
git rev-parse HEAD
bash test-profile.sh
```

Review any Hermes plugin permission prompt. The script prints a unique
`export LAB=...` line before doing any work. Copy that line into the same terminal.
The helper never sets LAB in your parent shell. With no arguments it creates
a new lab each time. Keep the path private. If setup stopped partway, retry with
`bash test-profile.sh "$LAB" install` after resolving the error.

## 2. Verify without credentials

```bash
bash test-profile.sh "$LAB" verify-install
bash test-profile.sh "$LAB" tests
bash test-profile.sh "$LAB" check-handoff
bash test-profile.sh "$LAB" doctor --json
```

* Confirm the printed plugin path is inside the temporary home and version is 0.4.1.
* The simulated suite exercises failover, cooldown, recovery, configuration errors
  and preservation. Two host integration tests can skip if python3 cannot import
  Hermes. The separate check-handoff command uses Hermes's installed Python runtime.
* Expect "Native fallback handoff passed (zero provider calls)". The check injects
  a local handoff decision and verifies that the installed dispatcher and classifier
  request fallback without credential rotation. It does not exercise a live retry.
* Before login an empty route list is normal. Check that enabled, reliability and
  strict_free_only are all true. No paid inference is required. Catalog and
  credential checks can use the network.

## 3. Optional live test

Use separate test credentials with provider-side limits. The helper does not
copy production secrets. If the browser offers an existing login, check which
account is selected. Skip login with shared single-use OAuth credentials if
you want complete separation from your current sessions.

```bash
bash test-profile.sh "$LAB" model
bash test-profile.sh "$LAB" sync
bash test-profile.sh "$LAB" doctor --refresh
```

Choose OpenRouter and the free Nemotron Ultra ID in the lab. For cross-provider
testing, sign into Nous in the lab too, then reselect OpenRouter as primary.
Confirm a free eligible fallback appears before sending a non-sensitive prompt.

```bash
bash test-profile.sh "$LAB" hello
bash test-profile.sh "$LAB" doctor --json
```

The hello command sends a real prompt with the lab's context. Check provider
activity for the actual model and charge. A healthy primary should answer directly.
The mock suite covers simultaneous NVIDIA failures without breaking real credentials.
If any verification fails, keep your production setup unchanged. Only use the
wrapper for lab commands. A bare hermes command uses your normal profile.

Temporary storage can be cleared by macOS. When finished, open the printed lab
directory in Finder and move just that test directory to Trash. It may contain login
credentials. Revoke any temporary API key at the provider.

## 4. Optional deployment after validation

Finish active jobs, exit other Hermes sessions, and stop your gateway if running.
Check the plugin list and your active home. This script expects a regular config.yaml
and the standard plugin directory. It copies this checkout's Python modules and
manifest. You can move the checkout later. Keep the printed backup path private.

```bash
hermes --version
hermes plugins list
hermes gateway stop
cd ~/hermes-fallback-lab-041
# Use the same commit you tested.
bash install-local.sh
hermes fallback-heuristic doctor --refresh
```

The installer saves config.yaml and moves any previous standard install into a private
directory under the active Hermes home. It rolls back if enabling the plugin or checking
the installed version fails. It also restores on INT, TERM and HUP. SIGKILL and
power loss can prevent cleanup. In that case check the backup directory before
removing a stale install.lock. It never copies auth.json or .env.
Keep using the fork for updates. A catalog update could reinstall upstream.

## Configure and verify

For missing Nous credentials, run `hermes model`, complete Nous Portal login and
reselect your desired primary on OpenRouter. This may change the active model.
Check /status in a fresh session. A Portal login and an OpenRouter key are independent.

```bash
hermes fallback-heuristic set enabled=true auto_sync_config=true reliability=true strict_free_only=true free_only=true providers=openrouter,nous one_per_provider=true require_tools=true
hermes fallback-heuristic check-handoff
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
  may replace the request. If only another provider qualifies, execution signals
  Hermes to rebuild the request with its fallback client. If nothing qualifies,
  the plugin withholds execution. Invalid or unreadable configuration blocks calls
  until a valid read succeeds. No stale credentials are reused.
* Native handoff relies on the private Hermes downstream exception envelope.
  Rerun check-handoff after Hermes upgrades. Process-isolated plugin hosts lack the
  required execution callback and are unsupported. If an upgrade changes this
  contract, revert the plugin before relying on routing safeguards.
* Hermes owns same-turn cross-provider retries. The classification hook recognizes the
  NVIDIA degraded-function 400 and requests failover. A real schema 400 does not
  quarantine the route. A running agent can already have a snapshot of an older chain.
  The next turn refreshes eligibility. Execution middleware never calls downstream twice.
* Enforce spending caps separately at the provider. Calls outside plugin middleware,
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
