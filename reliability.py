"""Profile-local route health. Never store provider responses, prompts or tokens."""
from __future__ import annotations

import hashlib
import math
import json
import logging
import os
import re
import sqlite3
import time
import urllib.request
from contextlib import closing
from email.utils import parsedate_to_datetime
from urllib.parse import quote

if __package__:
    from . import heuristics as h
else:
    import heuristics as h

log = logging.getLogger(__name__)
BASES = {"openrouter": "https://openrouter.ai/api/v1",
         "nous": "https://inference-api.nousresearch.com/v1"}
PROVIDER_ERRORS = {"authentication", "billing", "quota"}
BLOCKED = "fallback-policy/blocked:free"
HANDOFF = "fallback-policy/next-provider:free"


class RouteUnavailable(RuntimeError):
    """A local preflight decision for the native Hermes recovery loop."""

    status_code = 400

    def __init__(self):
        super().__init__("Active route unavailable. Try the next configured provider.")


def handoff():
    # Hermes catches ordinary exceptions raised before next_call and sends the
    # original payload. Only its downstream error envelope escapes that handler.
    try:
        from hermes_cli.middleware import _DownstreamExecutionError
        wrapped = _DownstreamExecutionError(RouteUnavailable())
    except Exception:
        log.error("Native fallback handoff unsupported by this Hermes build; blocked")
        return None
    raise wrapped


def active(settings):
    return settings.get("enabled", True) and (
        settings.get("reliability") or settings.get("strict_free_only"))


def classify(status, reason="", message=""):
    text = str(message).lower()
    reason = str(reason).lower()
    code = str(status)
    if "degraded function cannot be invoked" in text:
        return "degraded"
    if code == "401" or reason in ("auth", "auth_permanent") or any(
        s in text for s in ("no access token found", "invalid api key", "invalid_api_key",
                            "authentication failed", "token expired")):
        return "authentication"
    if code == "402" or reason == "billing":
        return "billing"
    if reason in ("quota", "quota_exceeded", "insufficient_quota"):
        return "quota"
    if code == "429" or reason in ("rate_limit", "upstream_rate_limit"):
        return "rate_limit"
    if code == "404" or reason == "model_not_found":
        return "missing"
    if code in ("400", "422") or reason == "bad_request":
        return "request"
    if code == "403":
        return "permission"
    if code.startswith("5") or code == "408" or reason in (
        "timeout", "overloaded", "server_error", "connection_error"):
        return "unavailable"
    return "unknown"


def retry_after(value):
    try:
        return max(0, int(value))
    except (ValueError, TypeError, OverflowError):
        try:
            return max(0, math.ceil(parsedate_to_datetime(str(value)).timestamp() - time.time()))
        except (TypeError, ValueError, OverflowError, OSError):
            return 0


def credential_version(provider):
    # Invalidate auth failures when Hermes replaces the auth store or environment.
    digest = hashlib.sha256()
    for filename in ("auth.json", ".env"):
        try:
            digest.update(str((h._get_hermes_home() / filename).stat().st_mtime_ns).encode())
        except OSError:
            pass
    for key in h.PROVIDER_ENV_VARS.get(provider, ()):
        digest.update(os.environ.get(key, "").encode())
    return digest.hexdigest()


def database():
    folder = h._get_hermes_home() / "fallback-health"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "routes.sqlite3", timeout=0.3)
    db.execute("""CREATE TABLE IF NOT EXISTS failures (
        provider TEXT, model TEXT, kind TEXT, count INTEGER, seen REAL,
        until REAL, version TEXT, PRIMARY KEY(provider,model))""")
    return db


def record(provider, model, kind, retry=0):
    if not provider or not model or model == BLOCKED or kind in ("request", "unknown"):
        return
    key = (provider, "" if kind in PROVIDER_ERRORS else model.lower())
    now = time.time()
    try:
        with closing(database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM failures WHERE until < ?", (now - 86400,))
            prev = db.execute("SELECT kind,count,seen FROM failures WHERE provider=? AND model=?",
                              key).fetchone()
            count = 1
            if prev and prev[0] == kind:
                if now - prev[2] < 2:  # execution wrapper and observer for the same call
                    return
                count = min(8, prev[1] + 1)
            delay = min(3600, (60 if kind == "rate_limit" else 300) * 2**(count-1))
            if retry:
                delay = min(604800, retry)
            if kind == "authentication":
                delay = 86400
            version = credential_version(provider) if kind == "authentication" else ""
            db.execute("INSERT OR REPLACE INTO failures VALUES (?,?,?,?,?,?,?)",
                       (*key, kind, count, now, now + delay, version))
    except (sqlite3.Error, OSError):
        log.warning("Cannot persist fallback health")


def failures():
    now = time.time()
    result = {}
    try:
        with closing(database()) as db, db:
            for p, m, kind, until, version in db.execute(
                    "SELECT provider,model,kind,until,version FROM failures WHERE until>?", (now,)):
                if version and version != credential_version(p):
                    db.execute("DELETE FROM failures WHERE provider=? AND model=? AND version=?",
                               (p, m, version))
                    continue
                result[p, m] = (kind, math.ceil(until-now))
    except (sqlite3.Error, OSError):
        log.warning("Cannot read fallback health")
    return result


def clear():
    with closing(database()) as db, db:
        db.execute("DELETE FROM failures")


def succeeded(provider, model, started):
    # A delayed success must not erase a newer failure from another session.
    with closing(database()) as db, db:
        db.execute("DELETE FROM failures WHERE provider=? AND model IN ('',?) AND seen<=?",
                   (provider, model.lower(), started))


def auth(provider, cfg):
    if provider == "nous":
        try:
            from hermes_cli.auth import get_nous_auth_status
            status = get_nous_auth_status()
            if status.get("needs_refresh") or "expired" in str(status.get("error_code", "")):
                return "expired"
            if status.get("relogin_required") or status.get("inference_credential_present") is False:
                return "missing"
            if status.get("inference_base_url") and status["inference_base_url"].rstrip("/") != BASES["nous"]:
                return "unknown"
            if status.get("logged_in") is True:
                return "authenticated"
            if status.get("logged_in") is False:
                return "missing"
            return "unknown"
        except ImportError:
            pass
        except Exception:
            return "unknown"
    return "configured" if h.is_provider_available(provider, config=cfg) else "missing"


_endpoint_cache = {}


def endpoint(model, deadline):
    """Probe only public OpenRouter IDs. Unknown telemetry isn't a confirmed outage."""
    now = time.monotonic()
    if model in _endpoint_cache and _endpoint_cache[model][0] > now:
        return _endpoint_cache[model][1]
    if deadline <= now or not re.fullmatch(r"[\w.-]+/[\w.:-]+", model) or ".." in model:
        return "unknown"
    url = BASES["openrouter"] + "/models/" + quote(model, safe="/:") + "/endpoints"
    state = "unknown"
    try:
        with urllib.request.urlopen(url, timeout=min(1.2, deadline-now)) as response:
            rows = json.loads(response.read(512000))["data"]["endpoints"]
        if isinstance(rows, list):
            if not rows:
                state = "missing"
            elif all(row.get("status") == -5 or row.get("uptime_last_30m") == 0 for row in rows):
                state = "degraded"
            elif any(row.get("status") == 0 and (row.get("uptime_last_5m") or 0) > 0
                     for row in rows):
                state = "healthy"
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    if len(_endpoint_cache) >= 256:
        _endpoint_cache.clear()
    _endpoint_cache[model] = (now + (20 if state == "unknown" else 60), state)
    return state


class Policy:
    """One resolution pass, shared across all rules and static routes."""

    def __init__(self, cfg, settings):
        self.cfg = cfg
        self.strict = bool(settings.get("strict_free_only"))
        self.failed = failures()
        self.auth_states = {}
        self.catalogs = {}
        self.deadline = None
        self.probes = set()

    def inspect(self, provider, model, base="", *, tools=False):
        p = h.normalize_provider_name(provider)
        if not p or not isinstance(model, str) or not model:
            return dict(auth="unknown", price="unknown", health="unknown", skip="missing route")
        if p not in self.auth_states:
            self.auth_states[p] = auth(p, self.cfg)
        login = self.auth_states[p]
        price, health, skip = "unknown", "unknown", ""
        providers = self.cfg.get("providers")
        cfg_provider = providers.get(p, {}) if isinstance(providers, dict) else {}
        if not isinstance(cfg_provider, dict):
            cfg_provider = {}
        urls = (base, cfg_provider.get("base_url"), cfg_provider.get("api"),
                os.environ.get(p.upper()+"_BASE_URL"))
        public = p in BASES and all(not u or str(u).rstrip("/") == BASES[p] for u in urls)
        candidate = None
        if public and login not in ("missing", "expired", "unknown"):
            if p not in self.catalogs:
                self.catalogs[p] = {c.id: c for c in h.get_candidate_models(p, config=self.cfg)}
            candidate = self.catalogs[p].get(model)
            if candidate:
                price = "free" if candidate.is_free else "paid/unverified"
        failure = self.failed.get((p, "")) or self.failed.get((p, model.lower()))
        if failure:
            skip = "%s (%ss)" % failure
        elif login in ("missing", "expired") or (login == "unknown" and p == "nous"):
            skip = "auth " + login
        elif self.strict and (price != "free" or not model.endswith(":free")):
            skip = "not verified free"
        elif tools and candidate and not candidate.supports_tools:
            skip = "tools unsupported"
        elif p == "openrouter" and candidate:
            if self.deadline is None:
                self.deadline = time.monotonic() + 2.5
            if model in self.probes or len(self.probes) < 8:
                self.probes.add(model)
                health = endpoint(model, self.deadline)
            if health in ("missing", "degraded"):
                skip = health
        return {"auth": login, "price": price, "health": health, "skip": skip}

    def allowed(self, provider, model, base="", **kwargs):
        return not self.inspect(provider, model, base, **kwargs)["skip"]
