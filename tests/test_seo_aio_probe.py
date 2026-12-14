"""Offline probe regression tests; all SDKs, keys and error bodies are synthetic.

Run with PYTHONDONTWRITEBYTECODE=1 /tmp/seo-aio-venv/bin/python -m unittest
    discover -s tests -p 'test_seo_aio_probe.py' -v
No installed Google SDK, credentials, DNS or network connections are used.
"""
from __future__ import annotations

from contextlib import contextmanager, redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import sys
import types
import unittest
from unittest import mock


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
SPEC = importlib.util.spec_from_file_location(
    "seo_aio_gemini_probe_under_test", SCRIPTS / "seo_aio_gemini_probe.py")
probe_module = importlib.util.module_from_spec(SPEC)
# The probe imports seo_aio_optimizer by its script-local name. Do not leave
# scripts on sys.path, inherit credentials or write production bytecode.
with mock.patch.dict(os.environ, {}, clear=True), \
        mock.patch.object(sys, "path", [str(SCRIPTS), *sys.path]), \
        mock.patch.object(sys, "dont_write_bytecode", True), \
        mock.patch.object(socket.socket, "connect", side_effect=AssertionError("Network forbidden")), \
        mock.patch.object(socket, "getaddrinfo", side_effect=AssertionError("DNS forbidden")):
    SPEC.loader.exec_module(probe_module)
    optimizer_module = sys.modules["seo_aio_optimizer"]


SYNTHETIC_KEY = "synthetic-probe-api-key-private-value"
RAW_MESSAGE = "synthetic-provider-message-private-value"
UNKNOWN_REASON = "SYNTHETIC_NONALLOWLISTED_REASON_PRIVATE_VALUE"
UNKNOWN_STATUS = "SYNTHETIC_NONALLOWLISTED_STATUS_PRIVATE_VALUE"
RAW_MODEL = "synthetic-noncandidate-model-private-value"
MODELS = probe_module.PROBE_MODELS
# Mock-only candidates, not claims about real model IDs or inference access.
SYNTHETIC_MODELS = ("synthetic-regular-flash-a", "synthetic-regular-flash-b",
                    "synthetic-regular-flash-c")


def response(text='{"probe":"ok"}'):
    return types.SimpleNamespace(text=text)


def provider_error(code=403, payload=None, *, status_code=None, use_details=True):
    exc = RuntimeError(f"{RAW_MESSAGE}: key={SYNTHETIC_KEY}; {UNKNOWN_REASON}")
    exc.code = code
    exc.status_code = status_code
    if payload is None:
        payload = {"error": {
            "status": "PERMISSION_DENIED", "message": RAW_MESSAGE,
            "details": [{"reason": "API_KEY_SERVICE_BLOCKED",
                         "metadata": {"key": SYNTHETIC_KEY, "body": RAW_MESSAGE}},
                        {"reason": UNKNOWN_REASON}]}}
    if use_details:
        exc.details = payload
    else:
        exc.response_json = payload
    return exc


@contextmanager
def mocked_probe_sdk(*, replies=None, list_results=None, constructor_errors=None,
                     close_errors=None, models=MODELS):
    """Two independent clients and inspectable SDK options, including models.list."""
    google = types.ModuleType("google")
    google.__path__ = []
    genai = types.ModuleType("google.genai")
    genai.__path__ = []
    sdk_types = types.ModuleType("google.genai.types")
    for name in ("HttpOptions", "HttpRetryOptions", "ListModelsConfig",
                 "GenerateContentConfig", "ThinkingConfig"):
        setattr(sdk_types, name, mock.Mock(
            name=name, side_effect=lambda **kwargs: types.SimpleNamespace(**kwargs)))
    clients = []
    for index in range(2):
        listing = ([types.SimpleNamespace(name="models/" + model) for model in models]
                   if list_results is None else list_results[index])
        list_mock = mock.Mock(name=f"models.list.{index}")
        if isinstance(listing, Exception):
            list_mock.side_effect = listing
        else:
            list_mock.return_value = listing
        clients.append(types.SimpleNamespace(
            models=types.SimpleNamespace(
                list=list_mock,
                generate_content=mock.Mock(
                    name=f"generate_content.{index}",
                    side_effect=([response() for _ in models] if replies is None
                                 else replies[index]))),
            close=mock.Mock(name=f"close.{index}", side_effect=(
                None if close_errors is None else close_errors[index]))))
    constructor_results = [
        clients[index] if constructor_errors is None or constructor_errors[index] is None
        else constructor_errors[index] for index in range(2)]
    genai.Client = mock.Mock(name="Client", side_effect=constructor_results)
    google.genai = genai
    genai.types = sdk_types
    modules = {module.__name__: module for module in (google, genai, sdk_types)}
    with mock.patch.dict(sys.modules, modules):
        yield types.SimpleNamespace(clients=clients, constructor=genai.Client, types=sdk_types)


class ProbeTests(unittest.TestCase):
    def setUp(self):
        # Clear the entire inherited environment; every test key is synthetic.
        self.enterContext(mock.patch.dict(os.environ, {}, clear=True))
        for name in ("connect", "connect_ex", "sendto"):
            self.enterContext(mock.patch.object(
                socket.socket, name, side_effect=AssertionError("Network forbidden")))
        for name in ("create_connection", "getaddrinfo"):
            self.enterContext(mock.patch.object(
                socket, name, side_effect=AssertionError("Network/DNS forbidden")))
        self.stdout = self.enterContext(redirect_stdout(io.StringIO()))
        self.stderr = self.enterContext(redirect_stderr(io.StringIO()))

    def tearDown(self):
        output = self.stdout.getvalue() + self.stderr.getvalue()
        for private in (SYNTHETIC_KEY, RAW_MESSAGE, UNKNOWN_REASON, UNKNOWN_STATUS, RAW_MODEL):
            self.assertNotIn(private, output)

    def records(self):
        records = []
        for line in self.stdout.getvalue().splitlines():
            self.assertTrue(line.startswith("GEMINI_PROBE "), line)
            records.append(json.loads(line[len("GEMINI_PROBE "):]))
        return records

    def reset_output(self):
        self.stdout.seek(0)
        self.stdout.truncate()

    def run_probe(self, *, models=None, **sdk_options):
        os.environ["GEMINI_API_KEY"] = " \t" + SYNTHETIC_KEY + "\n"
        with mocked_probe_sdk(models=MODELS if models is None else models, **sdk_options) as sdk:
            result = probe_module.probe() if models is None else probe_module.probe(models)
        return result, sdk, self.records()

    def assert_candidate_calls_and_close(self, sdk, models=MODELS):
        for client in sdk.clients:
            self.assertEqual(client.models.generate_content.call_count, len(models))
            self.assertEqual(
                [call.kwargs["model"] for call in client.models.generate_content.call_args_list],
                list(models))
            client.models.list.assert_called_once()
            client.close.assert_called_once_with()

    def test_candidate_defaults_match_optimizer_and_exclude_lite(self):
        self.assertEqual(probe_module.PROBE_MODELS,
                         tuple(dict.fromkeys((optimizer_module.MODEL, *optimizer_module.FALLBACK_MODELS))))
        self.assertEqual(probe_module.FALLBACK_PROBE_MODELS, optimizer_module.FALLBACK_MODELS)
        self.assertEqual(probe_module.probe.__defaults__[0], probe_module.PROBE_MODELS)
        self.assertTrue(probe_module.PROBE_MODELS)
        self.assertTrue(probe_module.FALLBACK_PROBE_MODELS)
        for model in (*probe_module.PROBE_MODELS, *probe_module.FALLBACK_PROBE_MODELS):
            self.assertNotIn("lite", model.lower())

    def test_import_deduplicates_candidates_without_reordering_fallbacks(self):
        synthetic_optimizer = types.ModuleType("seo_aio_optimizer")
        synthetic_optimizer.MODEL = SYNTHETIC_MODELS[0]
        synthetic_optimizer.FALLBACK_MODELS = (SYNTHETIC_MODELS[1], SYNTHETIC_MODELS[0],
                                              SYNTHETIC_MODELS[2], SYNTHETIC_MODELS[1])
        module = importlib.util.module_from_spec(SPEC)
        with mock.patch.dict(sys.modules, {"seo_aio_optimizer": synthetic_optimizer}), \
                mock.patch.object(sys, "dont_write_bytecode", True):
            SPEC.loader.exec_module(module)
        self.assertEqual(module.PROBE_MODELS, SYNTHETIC_MODELS)
        self.assertEqual(module.FALLBACK_PROBE_MODELS, synthetic_optimizer.FALLBACK_MODELS)

    def test_both_backends_generate_all_candidates_and_register_only_probed_models(self):
        listed = [types.SimpleNamespace(name="models/" + MODELS[0]),
                  types.SimpleNamespace(name="publishers/google/models/" + MODELS[-1]),
                  types.SimpleNamespace(name=MODELS[0]),
                  types.SimpleNamespace(name=RAW_MODEL), types.SimpleNamespace(name=None)]
        result, sdk, records = self.run_probe(list_results=[listed, []])
        self.assertTrue(result)
        self.assert_candidate_calls_and_close(sdk)
        self.assertEqual([record for record in records if record["operation"] == "list"], [
            {"backend": "developer", "operation": "list", "result": "success",
             "candidates_listed": sorted({MODELS[0], MODELS[-1]})},
            {"backend": "vertex", "operation": "list", "result": "success", "candidates_listed": []}])
        self.assertEqual(records[-1], {"operation": "summary", "successful_combinations": [
            {"backend": backend, "model": model}
            for backend in ("developer", "vertex") for model in MODELS]})
        self.assertEqual(len(records), 2 * (len(MODELS) + 1) + 1)
        self.assertTrue(all(record["http_status"] == 200 and record["result"] == "success"
                            for record in records if record["operation"] == "generate_content"))

    def test_explicit_client_options_single_sdk_attempt_and_json_schema(self):
        _, sdk, _ = self.run_probe()
        self.assertEqual(sdk.constructor.call_count, 2)
        self.assertEqual(sdk.types.HttpRetryOptions.call_args_list,
                         [mock.call(attempts=1), mock.call(attempts=1)])
        self.assertEqual(sdk.types.ListModelsConfig.call_args_list,
                         [mock.call(query_base=True, page_size=100)] * 2)
        for index, vertexai in enumerate((False, True)):
            call = sdk.constructor.call_args_list[index]
            self.assertEqual(call.args, ())
            self.assertEqual(set(call.kwargs), {"vertexai", "api_key", "http_options"})
            self.assertIs(call.kwargs["vertexai"], vertexai)
            self.assertEqual(call.kwargs["api_key"], SYNTHETIC_KEY)
            options = vars(call.kwargs["http_options"])
            self.assertEqual(set(options), {"base_url", "api_version", "timeout", "retry_options"})
            self.assertEqual(options["base_url"], "https://aiplatform.googleapis.com/" if vertexai
                             else "https://generativelanguage.googleapis.com/")
            self.assertEqual(options["api_version"], "v1" if vertexai else "v1beta")
            self.assertEqual(options["timeout"], 60000)
            self.assertEqual(vars(options["retry_options"]), {"attempts": 1})
            for generate_call in sdk.clients[index].models.generate_content.call_args_list:
                self.assertEqual(set(generate_call.kwargs), {"model", "contents", "config"})
                self.assertEqual(generate_call.kwargs["contents"],
                                 'Return a JSON object with the single field probe set to the string ok.')
                config = vars(generate_call.kwargs["config"])
                self.assertEqual(set(config), {"response_mime_type", "response_json_schema", "temperature",
                                              "max_output_tokens", "thinking_config"})
                self.assertEqual(config["response_mime_type"], "application/json")
                self.assertEqual(config["response_json_schema"], {
                    "type": "object", "properties": {"probe": {"type": "string"}}, "required": ["probe"]})
                self.assertEqual(config["temperature"], 1.0)
                self.assertEqual(config["max_output_tokens"], 1024)
                self.assertEqual(vars(config["thinking_config"]), {"thinking_level": "LOW"})

    def test_fallback_only_probes_optimizer_fallbacks_without_rechecking_vertex(self):
        os.environ["GEMINI_API_KEY"] = SYNTHETIC_KEY
        models = probe_module.FALLBACK_PROBE_MODELS
        with mocked_probe_sdk(models=models) as sdk:
            self.assertTrue(probe_module.probe(models, (False,)))
        sdk.constructor.assert_called_once()
        self.assertEqual(sdk.clients[0].models.generate_content.call_count, len(models))
        self.assertEqual([call.kwargs["model"] for call in
                          sdk.clients[0].models.generate_content.call_args_list], list(models))
        sdk.clients[0].models.list.assert_called_once()
        sdk.clients[0].close.assert_called_once_with()
        sdk.clients[1].models.list.assert_not_called()
        sdk.clients[1].models.generate_content.assert_not_called()
        sdk.clients[1].close.assert_not_called()
        self.assertEqual(self.records()[-1]["successful_combinations"], [
            {"backend": "developer", "model": model} for model in models])

    def test_list_failures_never_skip_generate_and_are_sanitized(self):
        result, sdk, records = self.run_probe(list_results=[provider_error(), provider_error(429)])
        self.assertTrue(result)
        self.assert_candidate_calls_and_close(sdk)
        listing = [record for record in records if record["operation"] == "list"]
        self.assertEqual([record["result"] for record in listing], ["error", "error"])
        self.assertEqual([record["http_status"] for record in listing], [403, 429])
        for record in listing:
            self.assertEqual(record["reasons"], ["API_KEY_SERVICE_BLOCKED"])
            self.assertEqual(record["api_status"], "PERMISSION_DENIED")
        self.assertEqual(len(records[-1]["successful_combinations"]), 2 * len(MODELS))

    def test_listing_iterator_failure_also_continues_generating(self):
        def broken_listing():
            yield types.SimpleNamespace(name="models/" + MODELS[0])
            raise provider_error()
        result, sdk, records = self.run_probe(list_results=[broken_listing(), broken_listing()])
        self.assertTrue(result)
        self.assert_candidate_calls_and_close(sdk)
        self.assertEqual([record["result"] for record in records if record["operation"] == "list"],
                         ["error", "error"])

    def test_invalid_output_is_never_registered_as_success(self):
        invalid = [None, "", "null", "[]", "{}", '"ok"', "true", "1",
                   '{"probe":null}', '{"probe":true}', '{"probe":1}', '{"probe":["ok"]}',
                   '{"probe":{"value":"ok"}}', '{"probe":"wrong"}',
                   '{"probe":"ok","extra":"not-requested"}', "not-json " + RAW_MESSAGE,
                   json.dumps({"probe": SYNTHETIC_KEY}), json.dumps({"message": RAW_MESSAGE})]
        for text in invalid:
            with self.subTest(text=text):
                self.reset_output()
                result, sdk, records = self.run_probe(
                    replies=[[response(text) for _ in MODELS] for _ in range(2)])
                self.assertFalse(result)
                self.assert_candidate_calls_and_close(sdk)
                generations = [record for record in records if record["operation"] == "generate_content"]
                expected = "error" if text is not None and text.startswith("not-json") else "invalid_output"
                self.assertEqual([record["result"] for record in generations], [expected] * (2 * len(MODELS)))
                self.assertEqual(records[-1], {"operation": "summary", "successful_combinations": []})
                self.assertNotIn(SYNTHETIC_KEY, self.stdout.getvalue())
                self.assertNotIn(RAW_MESSAGE, self.stdout.getvalue())

    def test_summary_contains_only_valid_responses_not_listed_or_failed_models(self):
        result, sdk, records = self.run_probe(models=SYNTHETIC_MODELS, replies=[
            [response(' { "probe" : "ok" } \n'), response("{}"), provider_error()],
            [response("null"), response(), response('{"probe":"wrong"}')]])
        self.assertTrue(result)
        self.assert_candidate_calls_and_close(sdk, SYNTHETIC_MODELS)
        self.assertEqual(records[-1]["successful_combinations"], [
            {"backend": "developer", "model": SYNTHETIC_MODELS[0]},
            {"backend": "vertex", "model": SYNTHETIC_MODELS[1]}])

    def test_all_generate_errors_are_sanitized_without_retry_and_return_false(self):
        result, sdk, records = self.run_probe(
            replies=[[provider_error() for _ in MODELS] for _ in range(2)])
        self.assertFalse(result)
        self.assert_candidate_calls_and_close(sdk)
        generations = [record for record in records if record["operation"] == "generate_content"]
        self.assertEqual(len(generations), 2 * len(MODELS))
        for record in generations:
            self.assertEqual(record["result"], "error")
            self.assertEqual(record["http_status"], 403)
            self.assertEqual(record["reasons"], ["API_KEY_SERVICE_BLOCKED"])
        self.assertEqual(records[-1]["successful_combinations"], [])

    def test_constructor_failure_is_sanitized_and_other_backend_still_runs(self):
        for failed_index in range(2):
            with self.subTest(backend=failed_index):
                self.reset_output()
                errors = [None, None]
                errors[failed_index] = provider_error()
                result, sdk, records = self.run_probe(constructor_errors=errors)
                self.assertTrue(result)
                self.assertEqual(sdk.constructor.call_count, 2)
                sdk.clients[failed_index].models.list.assert_not_called()
                sdk.clients[failed_index].models.generate_content.assert_not_called()
                sdk.clients[failed_index].close.assert_not_called()
                other = sdk.clients[1 - failed_index]
                self.assertEqual(other.models.generate_content.call_count, len(MODELS))
                other.close.assert_called_once_with()
                client_error = [record for record in records if record["operation"] == "client"]
                self.assertEqual(len(client_error), 1)
                self.assertEqual(client_error[0]["reasons"], ["API_KEY_SERVICE_BLOCKED"])
                self.assertEqual(len(records[-1]["successful_combinations"]), len(MODELS))

    def test_close_failure_hides_exception_and_keeps_successful_summary(self):
        result, sdk, records = self.run_probe(close_errors=[provider_error(), provider_error()])
        self.assertTrue(result)
        self.assert_candidate_calls_and_close(sdk)
        self.assertEqual([record for record in records if record["operation"] == "close"], [
            {"backend": "developer", "operation": "close", "result": "error"},
            {"backend": "vertex", "operation": "close", "result": "error"}])
        self.assertEqual(len(records[-1]["successful_combinations"]), 2 * len(MODELS))

    def test_missing_or_blank_key_never_uses_google_key_or_constructs_client(self):
        for key in (None, "", " \n\t"):
            with self.subTest(key=key):
                self.reset_output()
                env = {"GOOGLE_API_KEY": SYNTHETIC_KEY, "GOOGLE_GENAI_USE_VERTEXAI": "true"}
                if key is not None:
                    env["GEMINI_API_KEY"] = key
                with mock.patch.dict(os.environ, env, clear=True), mocked_probe_sdk() as sdk:
                    self.assertFalse(probe_module.probe())
                    sdk.constructor.assert_not_called()
                    for client in sdk.clients:
                        client.models.list.assert_not_called()
                        client.models.generate_content.assert_not_called()
                        client.close.assert_not_called()
                self.assertEqual(self.records(), [{"operation": "configuration", "result": "missing_secret"}])

    def test_error_fields_allowlists_status_and_reasons_and_deduplicates(self):
        payload = {"error": {"status": "PERMISSION_DENIED", "message": RAW_MESSAGE,
                    "details": [{"reason": reason, "metadata": {"key": SYNTHETIC_KEY}}
                                for reason in sorted(probe_module.REASONS)] + [
                        {"reason": "API_KEY_INVALID"}, {"reason": UNKNOWN_REASON},
                        {"reason": [UNKNOWN_REASON]}, {"reason": {"key": SYNTHETIC_KEY}},
                        None, RAW_MESSAGE, 1]}}
        for use_details in (True, False):
            with self.subTest(use_details=use_details):
                fields = probe_module.error_fields(provider_error(payload=payload, use_details=use_details))
                self.assertEqual(fields, {"http_status": 403, "api_status": "PERMISSION_DENIED",
                                          "reasons": sorted(probe_module.REASONS)})
                probe_module.emit(fields)
        for status in sorted(probe_module.STATUSES):
            with self.subTest(status=status):
                self.assertEqual(probe_module.error_fields(provider_error(payload={"error": {
                    "status": status, "message": RAW_MESSAGE}})),
                    {"http_status": 403, "api_status": status, "reasons": []})

    def test_error_fields_http_status_range_and_fallback(self):
        for code, fallback, expected in (
                (100, None, 100), (599, None, 599), (None, 429, 429), (0, 503, 503),
                (99, None, "unknown"), (600, None, "unknown"),
                (SYNTHETIC_KEY, None, "unknown"), ("403", None, "unknown"),
                (True, None, "unknown"), (None, RAW_MESSAGE, "unknown")):
            with self.subTest(code=code, fallback=fallback):
                fields = probe_module.error_fields(provider_error(code, status_code=fallback))
                self.assertEqual(fields["http_status"], expected)
                probe_module.emit(fields)

    def test_error_fields_message_phrases_emit_only_fixed_labels(self):
        phrases = {
            "API keys are not supported by this API": "API_KEY_NOT_SUPPORTED",
            "Reported as leaked": "API_KEY_LEAKED", "Model is overloaded": "MODEL_OVERLOADED",
            "HIGH DEMAND": "MODEL_HIGH_DEMAND", "API key not valid": "API_KEY_INVALID"}
        for phrase, label in phrases.items():
            with self.subTest(label=label):
                fields = probe_module.error_fields(provider_error(payload={"error": {
                    "message": f"{phrase}; {RAW_MESSAGE}; key={SYNTHETIC_KEY}",
                    "status": UNKNOWN_STATUS, "details": [{"reason": UNKNOWN_REASON}]}}))
                self.assertEqual(fields, {"http_status": 403, "reasons": [label]})
                probe_module.emit(fields)

    def test_error_fields_handles_malformed_payload_without_raw_output(self):
        payloads = [[], RAW_MESSAGE, {"error": None}, {"error": RAW_MESSAGE},
                    {"error": []}, {"error": {"details": RAW_MESSAGE}},
                    {"error": {"details": {"reason": UNKNOWN_REASON}}},
                    {"error": {"status": UNKNOWN_STATUS, "details": [None, [], {},
                        {"reason": []}, {"reason": {}}, {"reason": UNKNOWN_REASON}]}},
                    {"status": "NOT_FOUND", "message": RAW_MESSAGE},
                    {"error": {"status": [UNKNOWN_STATUS], "message": RAW_MESSAGE}},
                    {"error": {"status": {"key": SYNTHETIC_KEY}, "message": RAW_MESSAGE}}]
        for payload in payloads:
            with self.subTest(payload=payload):
                fields = probe_module.error_fields(provider_error(payload=payload))
                self.assertIn("http_status", fields)
                self.assertLessEqual(set(fields), {"http_status", "api_status", "reasons"})
                self.assertNotIn(UNKNOWN_REASON, fields.get("reasons", []))
                probe_module.emit(fields)


if __name__ == "__main__":
    unittest.main()
