"""No secrets or inference required. Exercise plugin entry points against synthetic providers."""
import argparse
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cli
import config_sync as sync
import handlers
import heuristics as h
import reliability as r

ULTRA = "nvidia/ultra:free"
FLASH = "step/flash:free"
LIGHT = "nvidia/light:free"
OR = "openrouter"


def route(model, provider=OR):
    return dict(model=model, provider=provider)


class Reliability(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.cfg = dict(model=dict(default=ULTRA, provider=OR), fallback_heuristics=True,
                        fallback_heuristic_settings=dict(strict_free_only=True, free_only=True,
                                                         providers=[OR, "nous"]),
                        fallback_providers=[route(FLASH, "nous"), route(LIGHT)])
        self.auth = {"logged_in": False}
        self.down = {ULTRA}
        self.requests = []
        self.now = 1800000000
        self.catalog = [ULTRA, LIGHT, FLASH]
        self.start(patch.dict(os.environ, HERMES_HOME=self.folder.name, OPENROUTER_API_KEY="fixture"))
        self.start(patch.object(h, "_get_hermes_home", side_effect=lambda: Path(os.environ["HERMES_HOME"])))
        self.start(patch.dict(sys.modules, {"hermes_cli.auth": SimpleNamespace(
            get_nous_auth_status=lambda: self.auth)}))
        self.start(patch.object(h, "_read_secret_or_env", side_effect=lambda name: os.getenv(name, "")))
        self.start(patch("urllib.request.urlopen", side_effect=self.fetch))
        self.start(patch("time.time", side_effect=lambda: self.now))
        for mod in (handlers, cli, sync):
            self.start(patch.object(mod, "load_hermes_config", return_value=self.cfg))
            self.start(patch.object(mod, "save_hermes_config"))
        self.reset()
        self.addCleanup(self.reset)

    def start(self, obj):
        self.addCleanup(obj.stop)
        return obj.start()

    def reset(self):
        h.clear_candidate_cache()
        handlers.reset_session_unavailability()
        r._endpoint_cache.clear()

    def fetch(self, req, timeout):
        url = req if isinstance(req, str) else req.full_url
        self.requests.append(url)
        if url.endswith("/endpoints"):
            status = -5 if any(m in url for m in self.down) else 0
            payload = {"endpoints": [{"status": status, "uptime_last_5m": 100}]}
        else:
            payload = [{"id": mid, "context_length": 128000,
                        "pricing": {"prompt": "0", "completion": "0"},
                        "supported_parameters": ["tools"]}
                       for mid in self.catalog if (mid == FLASH) == ("nousresearch" in url)]
        return io.BytesIO(json.dumps({"data": payload}).encode())

    def sync(self):
        return sync.sync_fallback_chain_to_config(self.cfg, save=False)

    def request(self, model=ULTRA, **extra):
        return handlers.llm_request_middleware(dict(model=model, **extra), provider=OR)

    def test_original_incident_and_recovery(self):
        self.assertEqual([e["model"] for e in self.sync()], [LIGHT])
        req = self.request(messages=[{"role": "user", "content": "hello"}])
        send = Mock(return_value="hello")
        self.assertEqual(handlers.llm_execution_middleware(req, send, provider=OR), "hello")
        send.assert_called_once_with(dict(req, model=LIGHT))
        self.assertEqual(req["model"], LIGHT)
        self.assertEqual(self.cfg["model"]["default"], ULTRA)
        self.auth.update(logged_in=True)
        self.down.clear()
        self.reset()
        self.assertEqual([e["model"] for e in self.sync()][:2], [FLASH, LIGHT])
        self.assertEqual(self.request()["model"], ULTRA)

    def test_provider_exception_and_same_provider_next_attempt(self):
        self.down.clear()
        exc = RuntimeError("Provider returned error")
        exc.status_code = 400
        exc.body = {"metadata": {"raw": "DEGRADED function cannot be invoked"}}
        send = Mock(side_effect=exc)
        with self.assertRaises(RuntimeError):
            handlers.llm_execution_middleware(route(ULTRA), send, provider=OR)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(self.request()["model"], LIGHT)
        self.now += 301
        self.assertEqual(self.request()["model"], ULTRA)

    def test_bad_schema_never_bans_route(self):
        handlers.api_request_error_hook(provider=OR, model=ULTRA, status_code=400,
                                        error_message="invalid request schema")
        self.assertEqual(r.failures(), {})

    def test_retry_after_and_per_model_scope(self):
        handlers.api_request_error_hook(provider=OR, model=ULTRA, status_code=429,
                                        headers={"Retry-After": "47"})
        self.assertEqual(r.failures(), {(OR, ULTRA): ("rate_limit", 47)})
        self.now += 48
        self.assertFalse(r.failures())

    def test_exponential_backoff_and_duplicate_event(self):
        for _ in range(2):
            r.record(OR, LIGHT, "degraded")
        self.assertEqual(r.failures()[OR, LIGHT][1], 300)
        self.now += 301
        r.record(OR, LIGHT, "degraded")
        self.assertEqual(r.failures()[OR, LIGHT][1], 600)

    def test_auth_scope_and_relogin(self):
        r.record("nous", FLASH, "authentication")
        self.assertIn(("nous", ""), r.failures())
        Path(self.folder.name, "auth.json").write_text("{}")
        self.assertFalse(r.failures())

    def test_profile_isolation(self):
        r.record(OR, LIGHT, "unavailable")
        with patch.dict(os.environ, HERMES_HOME=self.folder.name + "/other"):
            self.assertFalse(r.failures())
        self.assertTrue(r.failures())

    def test_expired(self):
        self.auth.update(needs_refresh=True)
        self.assertEqual(r.auth("nous", self.cfg), "expired")

    def test_unknown_health_is_not_outage(self):
        with patch("urllib.request.urlopen", side_effect=TimeoutError):
            self.assertEqual(r.endpoint(ULTRA, float("inf")), "unknown")

    def test_endpoint_cache(self):
        for _ in range(2):
            self.assertEqual(r.endpoint(ULTRA, float("inf")), "degraded")
        self.assertEqual(len(self.requests), 1)

    def test_mixed_endpoints(self):
        with patch("urllib.request.urlopen", return_value=io.BytesIO(
                b'{"data":{"endpoints":[{"status":-5},{"status":0,"uptime_last_5m":99}]}}')):
            self.assertEqual(r.endpoint(LIGHT, float("inf")), "healthy")

    def test_strict_blocks_without_backup(self):
        self.cfg["fallback_providers"] = []
        for data in ({"model":"paid"}, {"model":"missing:free"}, {"model":LIGHT, "models":["paid"]},
                     {"model":LIGHT, "extra_body":{"model":"paid"}}, {"model":LIGHT, "plugins":["web"]}):
            send = Mock()
            handlers.llm_execution_middleware(data, send, provider=OR)
            send.assert_not_called()

    def test_custom_url(self):
        self.assertEqual(handlers.llm_request_middleware(
            {"model":LIGHT}, provider=OR, base_url="https://other.test")["model"], r.BLOCKED)

    def test_park_and_restore(self):
        manual = [route("not-free"), route(FLASH, "nous"), route(LIGHT)]
        self.cfg["fallback_providers"] = manual
        for _ in range(3):
            self.sync()
        self.assertEqual(len(self.cfg["fallback_parked_routes"]), 2)
        self.cfg["fallback_heuristics"] = False
        self.assertEqual(self.sync(), manual)

    def test_legacy(self):
        self.cfg["fallback_model"] = route("paid")
        self.sync()
        self.assertNotIn("fallback_model", self.cfg)
        self.cfg["fallback_heuristic_settings"]["strict_free_only"] = False
        self.sync()
        self.assertEqual(self.cfg["fallback_model"], route("paid"))

    def test_ranking_skips_bad_model_before_limit(self):
        self.cfg["fallback_providers"] = []
        self.cfg["model"]["default"] = "other:free"
        self.cfg["fallback_heuristic_settings"]["max_candidates"] = 1
        self.assertEqual([e["model"] for e in self.sync()], [LIGHT])

    def test_doctor_no_inference(self):
        parser = argparse.ArgumentParser()
        cli.setup_cli_parser(parser)
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli.cmd_fallback(parser.parse_args(["doctor", "--refresh", "--json"]))
        rows = json.loads(buf.getvalue())["routes"]
        self.assertEqual([x["skip"] for x in rows], ["degraded", "auth missing", ""])
        self.assertNotIn("fixture", buf.getvalue())
        self.assertTrue(all(u.endswith(("/models", "/endpoints")) for u in self.requests))

    def test_disabled_no_probes(self):
        self.cfg["fallback_heuristics"] = False
        self.assertEqual(self.request()["model"], ULTRA)
        self.assertFalse(self.requests)

    def test_cli_enable_and_reversible_legacy(self):
        self.cfg.pop("fallback_heuristic_settings")
        self.cfg["fallback_model"] = route("paid")
        parser = argparse.ArgumentParser()
        cli.setup_cli_parser(parser)
        args = parser.parse_args("set enabled=true reliability=true strict_free_only=true free_only=true providers=openrouter,nous".split())
        with redirect_stdout(io.StringIO()):
            cli.cmd_fallback(args)
        self.assertNotIn("fallback_model", self.cfg)
        self.assertEqual([item["model"] for item in self.cfg["fallback_providers"]], [LIGHT])
        self.assertIn("Reauthenticate Nous", handlers.handle_slash_command("doctor"))
        with redirect_stdout(io.StringIO()):
            cli.cmd_fallback(parser.parse_args(["off"]))
        self.assertEqual(self.cfg["fallback_model"], route("paid"))
        self.assertEqual(self.cfg["fallback_providers"][0], route(FLASH, "nous"))

    def test_no_route_allows_no_provider_execution(self):
        self.cfg["fallback_providers"] = []
        payload = handlers.llm_request_middleware(
            {"model": ULTRA, "messages": [{"content": "private"}]},
            middleware_schema_version="hermes.middleware.v1", provider=OR)
        self.assertEqual(payload["request"], {"model": r.BLOCKED})
        terminal = Mock()
        handlers.llm_execution_middleware(payload["request"], terminal, provider=OR)
        terminal.assert_not_called()

    def test_transient_failure_does_not_mutate_primary(self):
        self.cfg["fallback_heuristic_settings"]["auto_switch_primary_when_unavailable"] = True
        sync.ensure_available_model_or_fallback(config=self.cfg, failed_provider=OR,
                                                failed_model=ULTRA, save=False)
        self.assertEqual(self.cfg["model"]["default"], ULTRA)

    def test_auth_loss_and_recovery_between_turns(self):
        self.auth["logged_in"] = True
        self.sync()
        handlers.api_request_error_hook(provider="nous", model=FLASH, status_code=401)
        self.assertEqual(self.cfg["fallback_providers"][0]["model"], LIGHT)
        Path(self.folder.name, "auth.json").touch()
        handlers.pre_llm_call_hook()
        self.assertEqual(self.cfg["fallback_providers"][0]["model"], FLASH)

    def test_stale_success_cannot_erase_failure(self):
        r.record(OR, LIGHT, "unavailable")
        r.succeeded(OR, LIGHT, self.now-10)
        self.assertTrue(r.failures())
        r.succeeded(OR, LIGHT, self.now+1)
        self.assertFalse(r.failures())

    def test_repriced_static_is_parked(self):
        self.catalog.remove(LIGHT)
        self.assertEqual(self.sync(), [])
        self.assertEqual(len(self.cfg["fallback_parked_routes"]), 2)

    def test_pricing_probe_failure_closed(self):
        with patch("urllib.request.urlopen", side_effect=TimeoutError):
            self.assertEqual(self.request()["model"], r.BLOCKED)

    def test_native_middleware_contract(self):
        """Optional integration with the installed Hermes middleware dispatcher."""
        try:
            from hermes_cli.middleware import run_llm_execution_middleware
            from importlib import import_module
            plugins = import_module("hermes_cli.plugins")
        except ImportError:
            self.skipTest("Hermes dispatcher unavailable")
        manager = SimpleNamespace(_middleware={"llm_execution":[handlers.llm_execution_middleware]})
        with patch.object(plugins, "_delivery_manager", return_value=manager):
            terminal = Mock(return_value="hello")
            result = run_llm_execution_middleware({"model": ULTRA}, terminal, provider=OR)
            self.assertEqual(result, "hello")
            terminal.assert_called_once_with({"model": LIGHT})
            self.cfg["fallback_providers"] = []
            run_llm_execution_middleware({"model": "paid"}, terminal, provider=OR)
            self.assertEqual(terminal.call_count, 1)

    def test_native_error_classifier_hints(self):
        body = {"error":{"metadata":{"provider_name":"Nvidia",
                "raw":'{"detail":"Function id abc: DEGRADED function cannot be invoked"}'}}}
        event = dict(provider=OR, model=ULTRA, status_code=400, error_body=body)
        verdict = handlers.classify_degraded_endpoint(**event)
        self.assertEqual(verdict["reason"], "server_error")
        self.assertTrue(verdict["should_fallback"])
        self.assertFalse(verdict["retryable"])
        self.assertFalse(verdict["should_rotate_credential"])
        self.assertIn((OR, ULTRA), r.failures())
        for change in (dict(provider="other"), dict(status_code=403), dict(error_body={}),
                       dict(error_body={"message":"bad request"})):
            self.assertIsNone(handlers.classify_degraded_endpoint(**{**event, **change}))
        self.cfg["fallback_heuristics"] = False
        self.assertIsNone(handlers.classify_degraded_endpoint(**event))

    def test_http_date_retry(self):
        from email.utils import formatdate
        self.assertEqual(r.retry_after(formatdate(self.now+37, usegmt=True)), 37)
        self.assertEqual(r.retry_after("invalid"), 0)

    def test_cooldown_persists_across_new_session(self):
        r.record(OR, LIGHT, "rate_limit", 45)
        self.reset()
        self.assertEqual(self.sync(), [])
        self.now += 46
        self.assertEqual(self.sync()[0]["model"], LIGHT)

    def test_active_credentials_with_no_inference_permission(self):
        self.auth.update(logged_in=True, inference_credential_present=False)
        self.assertEqual(r.auth("nous", self.cfg), "missing")

    def test_no_credential_or_prompt_text_in_health_db(self):
        handlers.api_request_error_hook(provider=OR, model=ULTRA, status_code=401,
                                        error_message="private-prompt and secret-token")
        data = Path(self.folder.name, "fallback-health", "routes.sqlite3").read_bytes()
        for word in (b"private-prompt", b"secret-token", b"fixture"):
            self.assertNotIn(word, data)

    def test_only_cross_provider_survives(self):
        self.down.add(LIGHT)
        self.auth.update(logged_in=True)
        self.assertEqual([item["provider"] for item in self.sync()], ["nous"])
        req = self.request(messages=[{"content":"private"}])
        self.assertEqual(req, {"model": r.HANDOFF})
        terminal = Mock()
        class Envelope(Exception):
            def __init__(self, original):
                self.original = original
        with patch.dict(sys.modules, {"hermes_cli.middleware": SimpleNamespace(
                _DownstreamExecutionError=Envelope)}):
            with self.assertRaises(Envelope) as caught:
                handlers.llm_execution_middleware(req, terminal, provider=OR)
        terminal.assert_not_called()
        verdict = handlers.classify_degraded_endpoint(error=caught.exception.original)
        self.assertTrue(verdict["should_fallback"])
        self.assertFalse(verdict["should_rotate_credential"])
        self.assertFalse(verdict["retryable"])
        self.assertEqual(r.failures(), {})
        # A separate provider client gets a rebuilt request, not the old client's headers.
        terminal.return_value = "hello"
        self.assertEqual(handlers.llm_execution_middleware(
            {"model": FLASH}, terminal, provider="nous"), "hello")
        terminal.assert_called_once_with({"model": FLASH})

    def test_no_handoff_when_provider_switch_disabled(self):
        self.auth.update(logged_in=True)
        self.cfg["fallback_heuristic_settings"]["allow_provider_switch"] = False
        self.cfg["fallback_providers"] = [route(FLASH, "nous")]
        self.assertEqual(self.request()["model"], r.BLOCKED)

    def test_old_host_does_not_dispatch_placeholder(self):
        terminal = Mock()
        with patch.dict(sys.modules, {"hermes_cli.middleware": SimpleNamespace()}):
            handlers.llm_execution_middleware({"model":r.HANDOFF}, terminal, provider=OR)
        terminal.assert_not_called()

    def test_read_failure_blocks_then_recovers(self):
        for failed in (OSError("unreadable"), {}, None):
            terminal = Mock()
            with patch.object(handlers, "load_hermes_config", side_effect=[failed, failed]):
                req = self.request("billable", messages=[{"content":"private"}])
                self.assertEqual(req, {"model": r.BLOCKED})
                handlers.llm_execution_middleware({"model":"billable"}, terminal, provider=OR)
                terminal.assert_not_called()
        self.assertEqual(self.request()["model"], LIGHT)

    def test_mid_request_config_loss(self):
        terminal = Mock()
        req = self.request()
        with patch.object(handlers, "load_hermes_config", side_effect=OSError):
            handlers.llm_execution_middleware(req, terminal, provider=OR)
        terminal.assert_not_called()

    def test_stale_automatic_save_defers_to_concurrent_edit(self):
        import copy
        old = copy.deepcopy(self.cfg)
        result = copy.deepcopy(old)
        result["fallback_providers"] = []
        self.cfg["fallback_model"] = route("new")
        handlers._save_refresh(old, result)
        handlers.save_hermes_config.assert_not_called()

    def test_legacy_merge_is_lossless_across_restart_and_disable(self):
        original = route("paid")
        additional = route("another-paid")
        self.cfg["fallback_model"] = original
        self.sync()
        self.cfg["fallback_model"] = [additional, original]
        for _ in range(2):
            self.reset()
            self.sync()
            self.assertEqual(self.cfg["fallback_saved_legacy"], [original, additional])
            self.assertNotIn("fallback_model", self.cfg)
        self.cfg["fallback_model"] = route("last")
        self.cfg["fallback_heuristics"] = False
        self.sync()
        self.assertEqual(self.cfg["fallback_model"], [original, additional, route("last")])

    def test_failure_propagates_through_real_dispatcher(self):
        try:
            from hermes_cli.middleware import run_llm_execution_middleware
            from importlib import import_module
            plugins = import_module("hermes_cli.plugins")
        except ImportError:
            self.skipTest("Hermes dispatcher unavailable")
        self.down.add(LIGHT)
        self.auth["logged_in"] = True
        self.sync()
        manager = SimpleNamespace(_middleware={"llm_execution":[handlers.llm_execution_middleware]})
        with patch.object(plugins, "_delivery_manager", return_value=manager):
            terminal = Mock()
            with self.assertRaises(r.RouteUnavailable):
                run_llm_execution_middleware(self.request(), terminal, provider=OR)
            terminal.assert_not_called()
            with patch.object(handlers, "load_hermes_config", side_effect=OSError):
                run_llm_execution_middleware({"model":"paid"}, terminal, provider=OR)
            terminal.assert_not_called()


class ConfigReadTests(unittest.TestCase):
    def test_broken_raw_config_cannot_downgrade_to_defaults(self):
        for raw in (ValueError("bad yaml"), None, [], {}, {"fallback_heuristic_settings":{"strict_free_only":True}}):
            fake = SimpleNamespace(get_config_path=lambda: "fixture",
                                   read_config_doc=Mock(side_effect=[raw]),
                                   load_config=lambda: {"model": {"default": "paid"}})
            with patch.dict(sys.modules, {"hermes_cli.config": fake}):
                with self.assertRaises(sync.ConfigUnavailable):
                    sync.load_hermes_config()
                send = Mock()
                handlers.llm_execution_middleware({"model":"paid"}, send, provider=OR)
                send.assert_not_called()

    def test_error_never_writes_default_configuration(self):
        fake = SimpleNamespace(load_config=Mock(side_effect=OSError), save_config=Mock())
        with patch.dict(sys.modules, {"hermes_cli.config":fake}):
            handlers.on_session_start_hook()
            handlers.pre_llm_call_hook()
            handlers.api_request_error_hook(status_code=401, provider=OR, model=ULTRA)
            fake.save_config.assert_not_called()

    def test_automatic_refresh_uses_host_lock_and_rechecks(self):
        import threading
        lock = threading.RLock()
        file_lock = threading.RLock()
        fake = SimpleNamespace(_CONFIG_LOCK=lock, _path_write_lock=lambda *_: file_lock,
                               supports_file_tooling=lambda: True, get_config_path=lambda:"fixture")
        old = {"fallback_model":route("old")}
        new = {"fallback_model":route("new")}
        def save(data):
            self.assertTrue(lock._is_owned() and file_lock._is_owned())
            self.assertEqual(data, new)
        with patch.dict(sys.modules, {"hermes_cli.config":fake}), patch.object(
                handlers, "load_hermes_config", return_value=old), patch.object(
                handlers, "save_hermes_config", side_effect=save) as write:
            handlers._save_refresh(old, new)
            write.assert_called_once()
