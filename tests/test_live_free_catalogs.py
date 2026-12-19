"""Offline regression tests for issue #1: promotional model discovery and fail-closed pricing."""
from __future__ import annotations

import copy
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import heuristics as h
import config_sync
import handlers
import onboarding


def model(mid, prompt="0", completion="0", tools=True, **extra):
    row = {"id": mid, "context_length": 128000,
           "pricing": {"prompt": prompt, "completion": completion},
           "supported_parameters": ["tools"] if tools else []}
    row.update(extra)
    return row


def catalog(*rows):
    return io.BytesIO(json.dumps({"data": rows}).encode())


class TestLiveFreeCatalogs(unittest.TestCase):
    def setUp(self):
        h.clear_candidate_cache()
        handlers.reset_session_unavailability()
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.addCleanup(h.clear_candidate_cache)
        self.addCleanup(handlers.reset_session_unavailability)
        env = patch.dict(os.environ, {"HERMES_HOME": self.home.name, "NOUS_API_KEY": "fixture-not-a-real-key", "OPENROUTER_API_KEY": "fixture-not-a-real-key"})
        env.start()
        self.addCleanup(env.stop)
        secret = patch("heuristics._read_secret_or_env", side_effect=lambda key: os.environ.get(key, ""))
        secret.start()
        self.addCleanup(secret.stop)
        cache = Path(self.home.name) / "cache"
        cache.mkdir()
        (cache / "model_catalog.json").write_text(json.dumps({
            "providers": {"nous": {"models": ["lab/paid", "lab/expired:free"]}}
        }))

    def free_ids(self, provider="nous", **kwargs):
        candidates = h.get_candidate_models(provider=provider, **kwargs)
        return [c.id for c in h.filter_and_rank_candidates(
            candidates, h.FallbackCriteria(free_only=True, require_tools=True)
        )]

    def test_live_nous_discovery_supersedes_populated_disk_catalog(self):
        rows = [model("lab/active:free"), model("lab/paid", "0.1", "0.1"),
                model("lab/no-tools:free", tools=False), model("lab/no-price:free", pricing={})]
        with patch("urllib.request.urlopen", return_value=catalog(*rows)) as urlopen:
            self.assertEqual(self.free_ids(), ["lab/active:free"])
            req = urlopen.call_args.args[0]
            self.assertEqual(req.full_url, "https://inference-api.nousresearch.com/v1/models")
            self.assertFalse(req.has_header("Authorization"))
            self.assertEqual(urlopen.call_args.kwargs["timeout"], 6.0)
        candidates = h.get_candidate_models("nous")
        self.assertNotIn("lab/expired:free", [c.id for c in candidates])
        self.assertIn("lab/paid", [c.id for c in candidates])

    def test_refresh_rotates_and_removes_expired_and_repriced_ids(self):
        with patch("urllib.request.urlopen", side_effect=[
            catalog(model("lab/old:free"), model("lab/deleted:free")),
            catalog(model("lab/old:free", "0.01", "0"), model("lab/new"))
        ]) as request, patch("heuristics.time.monotonic", side_effect=[100, 101, 401]):
            self.assertEqual(set(self.free_ids()), {"lab/old:free", "lab/deleted:free"})
            self.assertEqual(set(self.free_ids()), {"lab/old:free", "lab/deleted:free"})
            self.assertEqual(self.free_ids(), ["lab/new"])
            self.assertEqual(request.call_count, 2)

    def test_authoritative_empty_and_forced_refresh(self):
        with patch("urllib.request.urlopen", side_effect=[catalog(model("lab/a:free")), catalog()]):
            self.assertEqual(self.free_ids(), ["lab/a:free"])
            self.assertEqual(h.get_candidate_models("nous", force_refresh=True), [])

    def test_network_error_removes_stale_promotion_without_paid_fallback(self):
        with patch("urllib.request.urlopen", side_effect=[catalog(model("lab/old:free")), OSError("network")]):
            self.assertEqual(self.free_ids(), ["lab/old:free"])
            self.assertEqual(self.free_ids(force_refresh=True), [])
            candidates = h.get_candidate_models("nous")
            self.assertNotIn("lab/expired:free", [c.id for c in candidates])
            self.assertIn("lab/paid", [c.id for c in candidates])

    def test_free_only_rejects_missing_invalid_and_nonzero_prices(self):
        for provider in ("nous", "openrouter"):
            for prompt, completion in [(None, "0"), ("0", None), ("", "0"), ("NaN", "0"),
                                       ("Infinity", "0"), ("-1", "0"), (False, "0"),
                                       ("0.00000000000000000001", "0"), ("0", "0.1")]:
                with self.subTest(provider=provider, prompt=prompt, completion=completion):
                    c = h.enrich_model_metadata("lab/name:free", provider, model("lab/name:free", prompt, completion))
                    self.assertFalse(c.is_free)
            c = h.enrich_model_metadata("glm-4.7-flash", provider, model("glm-4.7-flash", "0.01", "0"))
            self.assertFalse(c.is_free)
            self.assertEqual(c.input_cost_per_m, 10000)
            row = model("lab/name:free")
            row["pricing"]["request"] = "0.01"
            self.assertFalse(h.enrich_model_metadata(row["id"], provider, row).is_free)

    def test_tools_explicit_negative_or_missing_overrides_known_specs(self):
        for provider in ("nous", "openrouter"):
            for row in (model("glm-4.7-flash", tools=False),
                        {"id": "glm-4.7-flash", "pricing": {"prompt": 0, "completion": 0}}):
                c = h.enrich_model_metadata(row["id"], provider, row)
                self.assertTrue(c.is_free)
                self.assertFalse(c.supports_tools)
                self.assertEqual(h.filter_and_rank_candidates([c], h.FallbackCriteria(free_only=True, require_tools=True)), [])
                self.assertEqual(h.filter_and_rank_candidates([c], h.FallbackCriteria(free_only=True, require_tools=False)), [c])

    def test_real_nous_catalog_shape_and_expiration(self):
        # Relevant fields observed in the public Nous model catalog on 2026-12-19.
        observed = {
            "id": "upstage/solar-mini-4-5:free",
            "context_length": 524288,
            "pricing": {"prompt": "0", "completion": "0", "input_cache_read": "0"},
            "supported_parameters": ["tool_choice", "tools"],
            "expiration_date": None,
            "endpoints": ["/api/v1/chat/completions", "/api/v1/responses"],
        }
        expired = model("lab/expired", expiration_date="2000-01-01")
        batch = model("lab/batch", endpoints=["/api/v1/batches"])
        tiered = model("lab/tiered", pricing={"prompt": "0", "completion": "0",
                       "overrides": [{"min_prompt_tokens": 1000, "prompt": "1"}]})
        with patch("urllib.request.urlopen", return_value=catalog(observed, expired, batch, tiered)):
            self.assertEqual(self.free_ids(), [observed["id"]])

    def test_nous_never_inherits_other_provider_pricing(self):
        cache = Path(self.home.name) / "cache" / "openrouter_models.json"
        cache.write_text(json.dumps({"lab/paid": model("lab/paid")}))
        with patch("urllib.request.urlopen", side_effect=OSError):
            self.assertFalse(any(c.is_free for c in h.get_candidate_models("nous")))

    def test_openrouter_outage_and_offline_mode_do_not_offer_static_free_models(self):
        with patch("urllib.request.urlopen", side_effect=OSError) as urlopen:
            self.assertEqual(self.free_ids("openrouter"), [])
            self.assertEqual(self.free_ids("openrouter", allow_network=False), [])
            self.assertEqual(urlopen.call_count, 1)

    def test_offline_report_does_not_network_or_poison_live_cache(self):
        with patch("urllib.request.urlopen") as urlopen:
            report = onboarding.check_free_model_providers(config={}, allow_network=False)
            urlopen.assert_not_called()
            for provider in ("nous", "openrouter", "gemini"):
                self.assertEqual(next(r for r in report if r["provider"] == provider)["free_model_count"], 0)
        with patch("urllib.request.urlopen", return_value=catalog(model("lab/live:free"))) as urlopen:
            self.assertEqual(self.free_ids(), ["lab/live:free"])
            urlopen.assert_called_once()

    def test_report_and_cross_provider_resolution_agree(self):
        def request(req, **kwargs):
            mid = "lab/nous:free" if "nousresearch" in req.full_url else "lab/or:free"
            return catalog(model(mid))
        with patch("urllib.request.urlopen", side_effect=request), patch(
            "heuristics.discover_existing_providers", return_value=["nous", "openrouter"]
        ), patch("onboarding.discover_existing_providers", return_value=["nous", "openrouter"]):
            report = onboarding.check_free_model_providers(config={})
            chain = h.resolve_fallback_entry({"provider": "auto", "providers": ["nous", "openrouter"],
                                              "criteria": {"free_only": True, "require_tools": True}})
            self.assertEqual({c["provider"] for c in chain}, {"nous", "openrouter"})
            for route in chain:
                row = next(r for r in report if r["provider"] == route["provider"])
                self.assertIn(route["model"], row["sample_free_models"])

    def test_gemini_account_free_tier_not_inferred_from_slug_or_cached_zero_cost(self):
        (Path(self.home.name) / "cache" / "models_dev.json").write_text(json.dumps({
            "gemini": {"models": {"gemini-foo": {"cost": {"input": 0, "output": 0}, "tool_call": True}}}
        }))
        self.assertEqual(self.free_ids("gemini"), [])
        self.assertTrue(h.get_candidate_models("gemini"))

    def test_custom_base_url_cannot_inherit_public_catalog_free_pricing(self):
        with patch("urllib.request.urlopen", return_value=catalog(model("lab/free"))):
            self.assertEqual(self.free_ids(base_url="https://example.invalid/v1"), [])

    def test_managed_free_routes_require_configured_provider(self):
        cfg = {"fallback_heuristics": True,
               "fallback_providers": [{"provider": "nous", "criteria": {"free_only": True}}]}
        with patch("config_sync.is_provider_available", return_value=False), patch(
            "config_sync.discover_existing_providers", return_value=[]
        ), patch("urllib.request.urlopen") as request:
            self.assertEqual(config_sync.sync_fallback_chain_to_config(cfg, save=False), [])
            request.assert_not_called()

    def test_unauthenticated_nous_switch_keeps_free_alias_policy(self):
        cfg = {"fallback_heuristics": True,
               "fallback_providers": [{"provider": "nous", "criteria": {"free": True}}]}
        with patch("config_sync.discover_existing_providers", return_value=["openrouter"]), patch(
            "config_sync.is_provider_available", side_effect=lambda p, **kw: p == "openrouter"
        ), patch("urllib.request.urlopen", return_value=catalog(
            model("lab/paid", "1", "1"), model("lab/free")
        )):
            chain = config_sync.sync_fallback_chain_to_config(cfg, save=False)
            self.assertEqual([r["model"] for r in chain], ["lab/free"])
            self.assertTrue(chain[0]["_resolved_criteria"]["free_only"])

    def test_pre_turn_refresh_replaces_old_managed_route_and_preserves_primary(self):
        cfg = {"model": {"provider": "openrouter", "default": "primary"},
               "fallback_heuristics": True,
               "fallback_providers": [{"provider": "nous", "model": "old:free",
                 "_managed_by_heuristic_plugin": True, "_resolved_criteria": {"free_only": True}}],
               "fallback_heuristic_rules": [{"provider": "nous", "criteria": {"free_only": True}}]}
        with patch("handlers.load_hermes_config", return_value=cfg), patch("handlers.save_hermes_config") as save, patch(
            "urllib.request.urlopen", side_effect=[catalog(model("new:free")), catalog()]
        ):
            handlers.pre_llm_call_hook()
            self.assertEqual([r["model"] for r in cfg["fallback_providers"]], ["new:free"])
            before = copy.deepcopy(cfg)
            handlers.pre_llm_call_hook()
            self.assertEqual(cfg, before)
            save.assert_called_once()
            h.clear_candidate_cache()
            handlers.pre_llm_call_hook()
            self.assertEqual(cfg["fallback_providers"], [])
            self.assertEqual(cfg["model"]["default"], "primary")
            self.assertEqual(save.call_count, 2)


if __name__ == "__main__":
    unittest.main()
