**Fork installation** — See [Reliability mode, testing and rollback](RELIABILITY.md) for this branch. The catalog instructions below install upstream.

<p align="center">
  <img src="assets/cover.png" alt="Model Fallback Heuristic (model-fallback-heuristic) — Dynamic model switching for Hermes Agent" width="100%" />
</p>

<h1 align="center">Model Fallback Heuristic (<code>model-fallback-heuristic</code>)</h1>

<p align="center">
  <strong>Dynamic multi-provider model routing, capability heuristics, and zero-LLM-call automatic failover for <a href="https://github.com/NousResearch/hermes-agent">Hermes Agent</a>.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Hermes_Plugin-%3E%3D0.19-f59e0b?style=flat-square" alt="Hermes >= 0.19" />
  <img src="https://img.shields.io/badge/Providers-25%2B_Supported-f97316?style=flat-square" alt="25+ Providers" />
  <img src="https://img.shields.io/badge/Offline_Failover-Zero_LLM_Calls-10b981?style=flat-square" alt="Zero LLM Calls" />
  <img src="https://img.shields.io/badge/License-MIT-blue?style=flat-square" alt="MIT License" />
</p>

---

## ⚡ Why This Plugin Exists (Especially for Free-Model Workflows)

When your chosen model goes down, gets deprecated, or hits a quota wall — and your fallback models are either **undefined** or **hardcoded to models that are unavailable too** — your agent is dead in the water.

This plugin is **especially useful if you rely on free models** (across OpenRouter, Google AI Studio, NVIDIA NIM, OpenCode Zen, KiloCode, Nous Portal, Z.AI, etc.):

If you are relying on a free model and you get **rate-limited (`429`)** or hit a provider capacity cap:
1. **Your workflows are blocked** — autonomous loops, subagents, coding sessions, and scheduled jobs grind to an immediate halt.
2. **Switching to another model requires manual work** — you *cannot* ask your agent to pick and switch to another model for you... **because your agent needs a working model just to run!**

### Before vs. After `hermes-fallback`

| Scenario | ❌ BEFORE (Without Fallback Heuristics) | ✅ AFTER (With Fallback Heuristics) |
|---|---|---|
| **Workflow Continuity when Rate-Limited (`429`) or Offline** | **Workflows are blocked.** Long-running tasks, subagents, and cron jobs crash or stall as soon as your free model hits a rate limit or provider outage. | **Your workflows keep going!** Hermes automatically fails over to the next best matching model across your existing providers in real time. |
| **Switching to Another Working Model / Provider** | **Requires manual work.** You can't ask your agent to find and switch to another model *because your agent needs a working model just to run!* You have to stop, browse catalogs, and edit config by hand. | **Happens automatically with zero LLM calls.** The heuristic engine runs even when your model is completely offline — ranking and switching models/providers automatically (or via `/fallback switch`). |
| **Fallback Configuration Maintenance** | **Undefined or brittle hardcoded slugs.** Hardcoded fallback models frequently get deprecated, renamed, or rate-limited on the same provider at the same time. | **Capability-based & cross-provider.** Declare *what* you need (`provider=auto`, `min_context=128k`, `min_params=30b`, `free_only=true`) and let the heuristic resolve live models dynamically. |

> [!IMPORTANT]
> **Fallback Heuristics works even when your primary model is completely offline.**
> All candidate discovery, filtering, ranking, and `config.yaml` synchronization run deterministically in pure Python **without making a single LLM call**. When a model or provider fails, **the model switch happens automatically** across your existing providers — **your workflows keep going without interruption!**

> 📌 **Remember:** You don't need to hardcode fragile model slugs that might disappear next week. Define *what kind of model you need* (e.g., *"largest parameter count across my configured providers with at least 128k context and tool support"*), and **Model Fallback Heuristic** resolves the best live candidate automatically.

---

## 🧭 How Automatic Failover Works

```mermaid
flowchart LR
    A["Primary Model Call"] --> B{"Available?"}
    B -- "Yes" --> C["Workflow Continues"]
    B -- "No (429 / 5xx / 401 / Offline)" --> D["Heuristic Engine (Zero LLM Calls)"]
    D --> E["Scan Existing Authenticated Providers"]
    E --> F["Filter & Rank by Params, Context, Tier, Tools, Provider"]
    F --> G["Auto-Switch Route & Materialize Fallback Chain"]
    G --> C
```

1. **Pre-Flight Check (`on_session_start` & `pre_llm_call`)**: Before your agent makes its first LLM call, the plugin resolves the top-ranked candidates from your authenticated providers and writes `fallback_providers` in `~/.hermes/config.yaml` (via `hermes_cli.config.save_config`).
2. **Mid-Session Error Recovery (`api_request_error`, `llm_request` & `llm_execution`)**: If a model returns `429 Too Many Requests`, `502/503` provider overload, `404` retired model, or provider-wide quota/credit/auth exhaustion (`401/402/403` or `429 insufficient_quota` / `credit balance` / `billing hard limit` / `TERMINAL_QUOTA_EXHAUSTED`), the plugin records the failed route (or entire exhausted provider) for the session, excludes it, and dynamically rewrites `fallback_providers` in `config.yaml` from your remaining providers while `llm_request` middleware routes per-request model parameters.
3. **Cross-Provider Switching**: Unlike single-provider fallbacks, `provider` is a first-class heuristic parameter with `one_per_provider: true` by default — seamlessly diversifying fallback slots across distinct providers (e.g. `openai` → `anthropic` → `gemini` → `openrouter`) when a provider hits rate limits or runs out of quota.

> [!NOTE]
> **What `config.yaml` Keys Are Written by Hooks:**
> When `auto_sync_config: true` (the default), the `on_session_start`, `pre_llm_call`, and `api_request_error` hooks rewrite **`fallback_providers`** in `~/.hermes/config.yaml` at session start and after API errors (preserving any manual non-heuristic entries).
> By default, **`auto_switch_primary_when_unavailable` is `false`**, so hooks never silently overwrite your primary `model.provider` or `model.default` in `config.yaml` (and never mutate live `AIAgent` internals). To switch your primary model in `config.yaml`, run `/fallback switch` / `hermes fallback-heuristic switch` (then `/model <provider>/<model>` for the live session), or explicitly opt in by setting `auto_switch_primary_when_unavailable: true`.

---

## 🚀 Installation

Install directly from the official Hermes Plugin Catalog (`Hermes >= 0.23.1`):

```bash
hermes plugins install model-fallback-heuristic
```

Or clone manually into your Hermes plugins directory (`~/.hermes/plugins/model-fallback-heuristic`):

```bash
git clone https://github.com/tomkubik/hermes-fallback.git ~/.hermes/plugins/model-fallback-heuristic
```

Or symlink an existing local checkout:

```bash
ln -s "/path/to/hermes-fallback" ~/.hermes/plugins/model-fallback-heuristic
```

Verify the plugin installation with Hermes:

```bash
hermes plugins validate ~/.hermes/plugins/model-fallback-heuristic
```

---

## 🎁 First-Launch Onboarding: Free-Model Provider Check

On the **first launch of the plugin** (or whenever you run `hermes fallback-heuristic setup` or `/fallback setup`), the plugin automatically scans live/cached provider catalogs (`models.dev`, OpenRouter `/api/v1/models`, Nous Portal `freeRecommendedModels`, and Hermes provider registries) to show **every provider offering free (`$0`) models** and guide you to create API keys with 2–3 providers of your choice.

> [!TIP]
> **Best Practice for Unstoppable Free Workflows:**
> Create free API keys with **at least 2–3 different providers** (for example: **OpenRouter** + **Google AI Studio (Gemini)** + **NVIDIA NIM** or **OpenCode Zen**). That way, if one provider rate-limits your IP or account, Hermes immediately fails over to a different provider's free tier and your workflow never stops!

### Running the First-Launch Setup

```bash
# Launch interactive setup (scans free providers, lets you pick by number/name, and saves keys via hermes_cli.config.save_env_value)
hermes fallback-heuristic setup

# Or choose your preferred fallback providers directly
hermes fallback-heuristic setup openrouter,gemini,nvidia

# Re-run the live free-model provider check anytime
hermes fallback-heuristic free-providers
```

> 📌 **Remember:** In an active Hermes chat session, you can also run `/fallback setup` or `/fallback setup openrouter,gemini,nvidia` — it executes locally without needing an LLM response! You can also manage provider credentials anytime via `hermes setup` or `hermes auth`.

---

## 💳 Paid-Model Cross-Provider Quota Failover

`model-fallback-heuristic` also works out of the box with **paid providers** (`openai`, `anthropic`, `gemini`, `deepseek`, `xai`, `openrouter`, `bedrock`, `vertex`, etc.) so your workflows keep running when one provider exhausts its credits or hits an account quota cap:

- **`one_per_provider: true` *(default)***: When multiple providers are configured, each slot in `fallback_providers` is filled from a **different** provider (1 top match per provider) instead of filling all 3 slots with backup models from the same quota-limited account.
- **`exclude_primary_provider: true` *(opt-in)***: Strictly excludes your active primary provider from `fallback_providers` so every failover jumps straight to another provider.
- **Cost & Tier Controls (`paid_only`, `max_cost`, `sort_by: cheapest`)**: Filter exclusively to paid models, cap the blended USD cost per 1M tokens (`max_cost: 5.0`), or rank lowest-cost qualifying models first (`cheapest`).
- **Provider-Wide `429` Quota Detection**: When an upstream provider returns `insufficient_quota`, `exceeded your current quota`, `credit balance`, `billing hard limit`, or `TERMINAL_QUOTA_EXHAUSTED` (even over HTTP `429`), the hook marks the entire exhausted provider unavailable for the session and immediately re-syncs `fallback_providers` to your other providers.

```bash
# Terminal CLI: strict cross-provider paid failover capped at $5/1M blended cost, preferring anthropic -> openai -> gemini
hermes fallback-heuristic set providers=anthropic,openai,gemini sort_by=provider_preference paid_only=true max_cost=5 one_per_provider=true exclude_primary_provider=true

# Or rank cheapest paid models with >=128k context across all configured providers
hermes fallback-heuristic resolve --paid-only --min-context 128k --sort-by cheapest
```

```text
# In-session slash command (no LLM call needed):
/fallback set providers=anthropic,openai,gemini sort_by=cheapest paid_only=true max_cost=5 exclude_primary_provider=true
```

---

## 🎛️ Heuristic Parameters & Ranking Strategies

You can combine any of the following parameters to control how replacement models are filtered and ranked:

| Parameter | Type / Values | Description |
|---|---|---|
| `provider` | `auto` / `existing` / `<id>` | Target a single provider or `"auto"` / `"existing"` to search across all authenticated providers. |
| `providers` | `list[str]` | Ordered preference list of providers to search (e.g. `["openrouter", "gemini", "nvidia", "anthropic"]`). |
| `exclude_providers` | `list[str]` | Providers to exclude from candidate resolution. |
| `allow_provider_switch` | `bool` (default `true`) | Allow switching to a different authenticated provider when your primary model/provider fails. |
| `prefer_current_provider` | `bool` (default `false`) | Try candidates on your currently active provider before switching to another provider. |
| `one_per_provider` | `bool` (default `true`) | Cap selection to one top-ranked fallback model per distinct provider when multiple providers are searched. |
| `exclude_primary_provider` | `bool` (default `false`) | Exclude the active primary provider from materialized fallbacks so failover always switches providers. |
| `sort_by` | `str` | Primary ranking strategy (see table below). |
| `min_context` / `max_context` | `int` or `"128k"`, `"1m"` | Minimum / maximum context window length in tokens. |
| `min_params` / `max_params` | `float` or `"30b"`, `"70b"` | Minimum / maximum model parameter size in billions (`B`). |
| `free_only` | `bool` (default `false`) | Restrict candidate selection strictly to free (`$0` / `:free`) models. |
| `paid_only` | `bool` (default `false`) | Restrict candidate selection strictly to paid models (exclude free/`$0` models). |
| `max_cost` | `float` (default `0.0`) | Maximum blended USD cost per 1M tokens (`(3 * input + output) / 4`; `0.0` = unlimited). |
| `require_tools` | `bool` (default `true`) | Require tool/function-calling support so agent workflows don't break. |
| `flash_only` | `bool` (default `false`) | Restrict to fast/flash/mini/haiku/turbo tier models. |
| `vendor` | `str` | Filter by model creator/family (`anthropic`, `google`, `qwen`, `deepseek`, `meta-llama`, `nvidia`). |
| `name_filter` | `str` | Substring or glob filter on model ID/name (e.g. `coder`, `*flash*`). |
| `reasoning_effort` | `str` | Reasoning effort for fallback models (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `default`). |
| `max_candidates` | `int` (default `3`) | Number of concrete fallback candidates materialized per heuristic rule. |

### Verified free-only discovery

For Nous and OpenRouter the resolver uses the provider's public live model catalog as
the authority for free pricing. Both prompt and completion prices must be explicitly
zero; a model name ending in `:free` alone is not sufficient. Supported tool calling
must be explicitly advertised by the live catalog when `require_tools` is enabled.
No LLM request or credential transmission is needed for catalog discovery.

Live lookups are cached for up to five minutes per Hermes profile; unsuccessful
lookups are retried after 30 seconds. Expired or repriced promotions are removed
on refresh. If the live catalog is unavailable, offline catalogs can still supply
non-promotional candidates for ordinary resolution, but cannot certify free routes.
The managed free fallback chain is refreshed before each turn, using the existing
catalog cache. If no eligible route exists, the managed free chain is empty.

`free-providers` now reports resolver-discovered free candidates, not static example
names or every Gemini model. The report is a catalog view, not proof of account
entitlement, remaining quota, or tool-call success. Generic remote provider catalogs
(including Gemini) are not trusted as free-tier verification. Consequently they
remain available for normal resolution, but are excluded from free-only selection
until provider-specific verification exists. Local-provider behavior is unchanged.

**Important:** Manual fallback entries, paid rules, and the primary model retain
their existing behavior; `free_only` applies to the generated heuristic candidates,
not every potential Hermes route. Catalog prices may change during the cache window
or between discovery and inference. Use the provider's billing controls to prevent
unexpected charges; live metadata is not a billing guarantee. The plugin does not
probe inference to determine account-level free quota.

### Supported `sort_by` Strategies

- **`largest_parameter_count`** *(default)*: Ranks models with the highest parameter count (`B`) first, breaking ties by context window and release date.
- **`greatest_context`**: Ranks models with the largest context window (e.g. `1M`–`2M` tokens) first.
- **`latest`**: Ranks the most recently released models first using catalog timestamps and date snapshots.
- **`latest_flash`**: Filters to fast/flash-tier models and ranks the newest ones first.
- **`smallest`**: Ranks the smallest, fastest models first (while still honoring `min_params` / `min_context`).
- **`provider_preference`**: Ranks strictly in the order of your `providers` list, then by parameter size and context window within each provider.
- **`cheapest`**: Ranks lowest blended USD-per-1M-token cost models first (known pricing before unknown pricing), combining cleanly with `paid_only` and `min_context` / `min_params`.

> [!NOTE]
> **Tool Support Safety (`require_tools: true`):**
> By default, `require_tools` is enabled so Hermes never falls back to a chat-only model that cannot execute tool calls during an agentic workflow.

---

## 🛠️ Zero-LLM-Call Usage (Works When Your Model Is Offline)

Because you can't use an LLM to fix an offline LLM, every command in this plugin runs **100% locally without a model call**.

### 1. Terminal CLI (`hermes fallback-heuristic`)

```bash
# View current primary model, heuristic settings, available providers, and fallback chain
hermes fallback-heuristic status

# First-launch free provider wizard & live catalog check
hermes fallback-heuristic setup
hermes fallback-heuristic free-providers

# List all configured/authenticated providers (or pass --all to see all 25+ supported providers)
hermes fallback-heuristic providers --all

# Preview ranked candidate models across all your existing providers
hermes fallback-heuristic resolve --provider auto --min-params 30B --min-context 128k --sort-by largest_parameter_count

# Preview only FREE models across OpenRouter, Gemini, and NVIDIA
hermes fallback-heuristic resolve --providers openrouter,gemini,nvidia --free-only --sort-by greatest_context

# Immediately switch your active model & provider in config.yaml to the best available match
hermes fallback-heuristic switch --provider auto --min-context 128k --sort-by largest_parameter_count

# Configure persistent heuristic settings and auto-sync fallback_providers in config.yaml
hermes fallback-heuristic set provider=auto providers=openrouter,gemini,nvidia min_context=128k free_only=true sort_by=largest_parameter_count

# Re-materialize fallback_providers in config.yaml on demand
hermes fallback-heuristic sync
```

### 2. In-Session Slash Commands (`/fallback` or `/fallback-heuristic`)

Slash commands are intercepted locally by Hermes before any LLM call is made:

```text
/fallback status
/fallback setup
/fallback setup openrouter,gemini,nvidia
/fallback free-providers
/fallback providers
/fallback set provider=existing sort_by=largest_parameter_count min_context=128k free_only=true
/fallback resolve provider=openrouter,gemini,nvidia sort_by=greatest_context
/fallback switch provider=existing sort_by=latest_flash
/fallback sync
/fallback on
/fallback off
```

> 📌 **Remember:** If your session gets stuck mid-conversation because your primary model just went offline or hit a rate limit, type `/fallback switch` right in the chat prompt — it will switch your active provider and model immediately without needing the dead model to respond!

### 3. Declarative `config.yaml` Configuration

You can configure plugin settings under `plugins.entries.model-fallback-heuristic.settings`:

```yaml
fallback_heuristics: true

plugins:
  enabled:
    - model-fallback-heuristic
  entries:
    model-fallback-heuristic:
      enabled: true
      settings:
        enabled: true
        provider: auto
        providers:
          - openrouter
          - gemini
          - nvidia
          - opencode-zen
          - nous
        exclude_providers: []
        allow_provider_switch: true
        prefer_current_provider: false
        one_per_provider: true
        exclude_primary_provider: false
        sort_by: largest_parameter_count
        min_context: 128000
        min_params: 30
        free_only: true
        paid_only: false
        max_cost: 0.0
        require_tools: true
        flash_only: false
        reasoning_effort: default
        max_candidates: 3
        auto_sync_config: true
        auto_switch_primary_when_unavailable: false
```

Or declare multi-rule heuristic chains directly inside `fallback_providers`:

```yaml
fallback_heuristics: true

fallback_providers:
  # Tier 1: Largest free model with >=128k context across OpenRouter, Gemini, or NVIDIA
  - provider: existing
    providers: [openrouter, gemini, nvidia]
    criteria:
      sort_by: largest_parameter_count
      min_context: 128k
      min_params: 30b
      free_only: true
      allow_provider_switch: true
      require_tools: true

  # Tier 2: Fastest free Flash model on OpenRouter or OpenCode Zen
  - provider: existing
    providers: [openrouter, opencode-zen, kilocode]
    heuristic: latest_flash_free

  # Tier 3: Any available model across any configured provider (including local Ollama)
  - provider: existing
    criteria:
      sort_by: greatest_context
      allow_provider_switch: true
```

> [!WARNING]
> **Static vs. Heuristic Fallbacks:**
> If you also have manual static entries in `fallback_providers` (e.g. `{provider: openai, model: gpt-4o-mini}`), the plugin preserves them intact alongside its managed heuristic entries. Running `hermes fallback-heuristic clear` or `/fallback clear` only removes heuristic rules unless you explicitly clear all entries.

---

## 🔌 All Supported Model Providers

**Model Fallback Heuristic** works with all canonical Hermes providers as well as custom OpenAI-compatible endpoints:

| Provider ID | Accepted Aliases | Credential / Discovery Source |
|---|---|---|
| `openrouter` | `or`, `open-router` | `OPENROUTER_API_KEY` / auth store / config |
| `gemini` | `google`, `google-gemini`, `vertex` | `GEMINI_API_KEY` / `GOOGLE_API_KEY` |
| `nvidia` | `nim`, `nvidia-nim` | `NVIDIA_API_KEY` |
| `opencode-zen` | `zen` | `OPENCODE_ZEN_API_KEY` / `OPENCODE_API_KEY` |
| `kilocode` | `kilo` | `KILOCODE_API_KEY` |
| `nous` | `nous-portal`, `nousresearch` | `NOUS_API_KEY` / `hermes login` OAuth (`auth.json`) |
| `anthropic` | `claude` | `ANTHROPIC_API_KEY` / `CLAUDE_CODE_OAUTH_TOKEN` |
| `openai` | — | `OPENAI_API_KEY` |
| `openai-codex` | `codex` | `OPENAI_API_KEY` / Codex OAuth |
| `deepseek` | — | `DEEPSEEK_API_KEY` |
| `zai` | `z-ai`, `glm`, `zhipu` | `GLM_API_KEY` / `ZAI_API_KEY` / `Z_AI_API_KEY` |
| `kimi-coding` | `kimi`, `moonshot`, `kimi-cn` | `KIMI_API_KEY` / `MOONSHOT_API_KEY` |
| `minimax` | `minimax-cn` | `MINIMAX_API_KEY` |
| `xai` | `grok`, `x-ai` | `XAI_API_KEY` |
| `huggingface` | `hf` | `HF_TOKEN` / `HUGGINGFACE_API_KEY` |
| `ai-gateway` | `vercel`, `vercel-ai-gateway` | `AI_GATEWAY_API_KEY` |
| `opencode-go` | `opencode` | `OPENCODE_GO_API_KEY` |
| `alibaba` | `dashscope`, `qwen-portal`, `qwen-oauth` | `DASHSCOPE_API_KEY` / Qwen OAuth |
| `copilot` | `github-copilot`, `copilot-acp` | `GH_TOKEN` / `GITHUB_TOKEN` / OAuth |
| `xiaomi` | `mimo` | `XIAOMI_API_KEY` / `MIMO_API_KEY` |
| `bedrock` | `aws-bedrock` | `AWS_ACCESS_KEY_ID` / `AWS_BEARER_TOKEN_BEDROCK` |
| `ollama` / `lmstudio` / `vllm` | `local` | Local endpoint or configured `base_url` |
| `custom:<name>` | `custom` | Any entry in `custom_providers` in `config.yaml` |

---

## 🤖 Agent Tools & Lifecycle Hooks Reference

When an LLM is active, the plugin also exposes 4 native tools so the agent can inspect or adjust routing on your behalf:

- `fallback_heuristic_resolve` — Preview and rank candidate models across any or all providers using heuristic filters.
- `fallback_heuristic_switch` — Switch the active model and/or provider to the top heuristic match.
- `fallback_heuristic_configure` — View or update persistent heuristic rules and settings in `config.yaml`.
- `fallback_heuristic_providers` — List all authenticated providers and run the live free-model provider check.

---

## 🧪 Running Tests

```bash
pytest tests/test_plugin.py -v
```

---

## 📄 License

Released under the [MIT License](LICENSE).
