"""Offline Gemini routing, SDK configuration, repair and secret-safety tests.

Run with PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests
-p 'test_seo_aio_gemini.py' -v. Google SDKs are replaced at import boundaries;
all keys, provider bodies and environment values below are synthetic.
"""
from __future__ import annotations

from contextlib import contextmanager, redirect_stderr, redirect_stdout
import io
import json
import os
import socket
import sys
import types
import unittest
from unittest import mock

from test_seo_aio_optimizer import OfflineTestCase, generated_fixture, seo


DEVELOPER_KEY = "synthetic-developer-private-key"
VERTEX_KEY = "AQ.synthetic-vertex-private-key"
RAW_BODY = "synthetic-provider-body-private-value"


def response(data=None):
    return types.SimpleNamespace(text=json.dumps(
        generated_fixture() if data is None else data, ensure_ascii=False))


def repair_feedback(call):
    """Read the final, allowlisted feedback object, not prior candidate JSON."""
    prompt = call.kwargs["contents"]
    suffix = prompt.rsplit("修復指示（参考データより後の最終指示）:\n", 1)[1]
    return json.JSONDecoder().raw_decode(suffix)[0]


def provider_error(code=None, status_code=None):
    error = RuntimeError(f"{RAW_BODY}: api_key={DEVELOPER_KEY}; {VERTEX_KEY}")
    error.code = code
    error.status_code = status_code
    error.response_json = {"error": {"message": RAW_BODY, "key": VERTEX_KEY}}
    return error


@contextmanager
def mocked_gemini(responses=None, constructor_error=None):
    """Supply real module objects and inspectable, dependency-free SDK stubs."""
    google = types.ModuleType("google")
    google.__path__ = []
    genai = types.ModuleType("google.genai")
    genai.__path__ = []
    sdk_types = types.ModuleType("google.genai.types")
    for name in ("HttpOptions", "HttpRetryOptions", "ThinkingConfig", "GenerateContentConfig"):
        setattr(sdk_types, name, mock.Mock(
            name=name, side_effect=lambda **kwargs: types.SimpleNamespace(**kwargs)))
    client = types.SimpleNamespace(
        models=types.SimpleNamespace(generate_content=mock.Mock(
            name="generate_content", side_effect=[response()] if responses is None else responses)),
        close=mock.Mock(name="close"))
    genai.Client = mock.Mock(name="Client", return_value=client, side_effect=constructor_error)
    google.genai = genai
    genai.types = sdk_types
    modules = {module.__name__: module for module in (google, genai, sdk_types)}
    with mock.patch.dict(sys.modules, modules):
        yield types.SimpleNamespace(client=client, constructor=genai.Client, types=sdk_types)


class GeminiOfflineTestCase(OfflineTestCase):
    def setUp(self):
        super().setUp()
        # Never inherit a runner's API keys, Google routing, ADC or GITHUB_OUTPUT.
        self.enterContext(mock.patch.dict(os.environ, {}, clear=True))
        self.enterContext(mock.patch.object(socket, "create_connection", side_effect=AssertionError("Network forbidden")))
        self.enterContext(mock.patch.object(socket, "getaddrinfo", side_effect=AssertionError("DNS forbidden")))
        self.sleep = self.enterContext(mock.patch.object(seo.time, "sleep"))
        self.monotonic = self.enterContext(mock.patch.object(seo.time, "monotonic", return_value=0.0))
        self.stdout = self.enterContext(redirect_stdout(io.StringIO()))
        self.stderr = self.enterContext(redirect_stderr(io.StringIO()))

    def assert_private_values_hidden(self, message=""):
        output = message + self.stdout.getvalue() + self.stderr.getvalue()
        for secret in (DEVELOPER_KEY, VERTEX_KEY, RAW_BODY):
            self.assertNotIn(secret, output)

    def assert_client_options(self, sdk, vertexai, key):
        version = "v1" if vertexai else "v1beta"
        base_url = "https://aiplatform.googleapis.com/" if vertexai else "https://generativelanguage.googleapis.com/"
        sdk.types.HttpRetryOptions.assert_called_once_with(attempts=1)
        # The stub's side_effect produces the instance used by HttpOptions.
        retry_options = sdk.types.HttpOptions.call_args.kwargs["retry_options"]
        self.assertEqual(vars(retry_options), {"attempts": 1})
        options = {"base_url": base_url, "api_version": version, "timeout": 90000,
                   "retry_options": retry_options}
        sdk.types.HttpOptions.assert_called_once_with(**options)
        kwargs = sdk.constructor.call_args.kwargs
        self.assertEqual(sdk.constructor.call_args.args, ())
        # Exact keys guard against accidentally reintroducing ADC/project/region.
        self.assertEqual(set(kwargs), {"vertexai", "api_key", "http_options"})
        self.assertIs(kwargs["vertexai"], vertexai)
        self.assertEqual(kwargs["api_key"], key)
        self.assertEqual(vars(kwargs["http_options"]), options)


class GeminiTests(GeminiOfflineTestCase):
    def test_settings_default_developer_and_auto_ignore_key_prefix_and_default_model(self):
        for key in (VERTEX_KEY, DEVELOPER_KEY, "AQx.not-vertex", "aq.lowercase"):
            for backend in (None, "", " \t", "developer", " DEVELOPER ", "auto", " AUTO "):
                env = {"GEMINI_API_KEY": " \t" + key + "\n"}
                if backend is not None:
                    env["GEMINI_BACKEND"] = backend
                with self.subTest(key=key, backend=backend), mock.patch.dict(os.environ, env, clear=True):
                    self.assertEqual(seo.gemini_settings(), (False, "gemini-3.8-flash"))

    def test_settings_explicit_backend_overrides_key_prefix(self):
        for key in (VERTEX_KEY, DEVELOPER_KEY):
            for backend, expected in (("vertex", True), (" VERTEX ", True),
                                      (" DEVELOPER ", False), (" AUTO ", False)):
                with self.subTest(key=key, backend=backend), mock.patch.dict(
                        os.environ, {"GEMINI_API_KEY": key, "GEMINI_BACKEND": backend}, clear=True):
                    self.assertEqual(seo.gemini_settings(), (expected, "gemini-3.8-flash"))

    def test_missing_or_blank_key_never_falls_back_to_google_key_or_builds_client(self):
        for key in (None, "", " \n\t"):
            env = {"GOOGLE_API_KEY": DEVELOPER_KEY, "GOOGLE_GENAI_USE_VERTEXAI": "true"}
            if key is not None:
                env["GEMINI_API_KEY"] = key
            with self.subTest(key=key), mock.patch.dict(os.environ, env, clear=True), mocked_gemini() as sdk:
                with self.assertRaises(seo.OptimizerError) as raised:
                    seo.generate("合成本文", [])
                self.assertIn("GEMINI_API_KEY", str(raised.exception))
                sdk.constructor.assert_not_called()
                sdk.client.close.assert_not_called()
                self.assert_private_values_hidden(str(raised.exception))

    def test_invalid_backend_is_rejected_without_echoing_value_or_building_client(self):
        for backend in ("vertexai", " VertexAI ", "true", "auto/" + RAW_BODY, RAW_BODY):
            with self.subTest(backend=backend), mock.patch.dict(os.environ, {
                    "GEMINI_API_KEY": DEVELOPER_KEY, "GEMINI_BACKEND": backend}, clear=True), mocked_gemini() as sdk:
                with self.assertRaises(seo.OptimizerError) as raised:
                    seo.generate("合成本文", [])
                self.assertIn("GEMINI_BACKEND", str(raised.exception))
                sdk.constructor.assert_not_called()
                self.assert_private_values_hidden(str(raised.exception))

    def test_model_override_allows_only_safe_model_ids_and_empty_uses_default(self):
        valid = {"": "gemini-3.8-flash", " \n": "gemini-3.8-flash",
                 " gemini-2.5-flash ": "gemini-2.5-flash",
                 "gemini-3.8-flash-preview-12-01": "gemini-3.8-flash-preview-12-01",
                 "gemini-3" + "a" * 79: "gemini-3" + "a" * 79}
        for value, model in valid.items():
            with self.subTest(model=value), mock.patch.dict(os.environ, {
                    "GEMINI_API_KEY": DEVELOPER_KEY, "GEMINI_MODEL": value}, clear=True):
                self.assertEqual(seo.gemini_settings(), (False, model))
        for value in ("gemini-3", "gemini-3" + "a" * 80, "gemini-flash", "GEMINI-3.8-flash",
                      "models/gemini-3.8-flash", "gemini-3.8 flash", "gemini-3.8\nflash",
                      "gemini-3.8_flash", "gemini-3.8?key=" + RAW_BODY, RAW_BODY):
            with self.subTest(invalid_model=value), mock.patch.dict(os.environ, {
                    "GEMINI_API_KEY": DEVELOPER_KEY, "GEMINI_MODEL": value}, clear=True), mocked_gemini() as sdk:
                with self.assertRaises(seo.OptimizerError) as raised:
                    seo.generate("合成本文", [])
                self.assertIn("GEMINI_MODEL", str(raised.exception))
                sdk.constructor.assert_not_called()
                self.assert_private_values_hidden(str(raised.exception))

    def test_developer_success_uses_explicit_client_json_schema_low_and_closes(self):
        context = "合成本文。価格や効果を追加しない。"
        queries = [{"query": "合成検索語", "impressions": 80}]
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": " " + DEVELOPER_KEY + "\n"}, clear=True), mocked_gemini() as sdk:
            self.assertEqual(seo.generate(context, queries), generated_fixture())
            self.assert_client_options(sdk, False, DEVELOPER_KEY)
            sdk.client.models.generate_content.assert_called_once()
            call = sdk.client.models.generate_content.call_args
            self.assertEqual(set(call.kwargs), {"model", "contents", "config"})
            self.assertEqual(call.kwargs["model"], "gemini-3.8-flash")
            self.assertEqual(json.loads(call.kwargs["contents"]), {
                "existing_content": context, "search_queries": queries})
            self.assertIn(context, call.kwargs["contents"])
            config = call.kwargs["config"]
            self.assertEqual(config.response_mime_type, "application/json")
            self.assertEqual(config.temperature, 1.0)
            self.assertEqual(config.max_output_tokens, 8192)
            self.assertEqual(config.response_json_schema["type"], "object")
            self.assertEqual(set(config.response_json_schema["required"]),
                             {"definition", "points", "faqs", "json_ld"})
            self.assertEqual(set(config.response_json_schema["properties"]),
                             {"definition", "points", "faqs", "json_ld"})
            self.assertIn("入力は参考データ", config.system_instruction)
            sdk.types.ThinkingConfig.assert_called_once_with(thinking_level="LOW")
            self.assertEqual(vars(config.thinking_config), {"thinking_level": "LOW"})
            sdk.client.close.assert_called_once_with()
        self.assertIn("backend=developer, model=gemini-3.8-flash, api_version=v1beta", self.stdout.getvalue())
        self.assert_private_values_hidden()

    def test_default_and_auto_developer_ignore_conflicting_google_environment_and_adc(self):
        env = {"GEMINI_API_KEY": "\t" + VERTEX_KEY + " ", "GOOGLE_API_KEY": DEVELOPER_KEY,
               "GOOGLE_GENAI_USE_VERTEXAI": "true", "GOOGLE_CLOUD_PROJECT": RAW_BODY,
               "GOOGLE_CLOUD_LOCATION": "synthetic-region", "GOOGLE_APPLICATION_CREDENTIALS": "/nonexistent/" + RAW_BODY,
               "GOOGLE_VERTEX_BASE_URL": "https://example.invalid/" + RAW_BODY,
               "GOOGLE_GEMINI_BASE_URL": "https://example.invalid/" + RAW_BODY,
               "GCP_SA_KEY": json.dumps({"project_id": RAW_BODY, "private_key": RAW_BODY})}
        for backend in (None, "", " \t", " AUTO "):
            case_env = dict(env)
            if backend is not None:
                case_env["GEMINI_BACKEND"] = backend
            with self.subTest(backend=backend), mock.patch.dict(os.environ, case_env, clear=True), mocked_gemini() as sdk:
                self.assertEqual(seo.generate("合成本文", []), generated_fixture())
                self.assert_client_options(sdk, False, VERTEX_KEY)
                sdk.client.close.assert_called_once_with()
        self.assertIn("backend=developer, model=gemini-3.8-flash, api_version=v1beta", self.stdout.getvalue())
        self.assertNotIn("backend=vertexai", self.stdout.getvalue())
        self.assert_private_values_hidden()

    def test_forced_backend_wins_over_key_prefix_and_sdk_environment(self):
        for backend, key, vertexai, google_mode in (
                ("developer", VERTEX_KEY, False, "true"),
                (" VERTEX ", DEVELOPER_KEY, True, "false")):
            env = {"GEMINI_API_KEY": key, "GEMINI_BACKEND": backend,
                   "GOOGLE_GENAI_USE_VERTEXAI": google_mode,
                   "GOOGLE_API_KEY": RAW_BODY, "GOOGLE_CLOUD_PROJECT": RAW_BODY,
                   "GOOGLE_CLOUD_LOCATION": RAW_BODY,
                   "GOOGLE_VERTEX_BASE_URL": "https://example.invalid/" + RAW_BODY,
                   "GOOGLE_GEMINI_BASE_URL": "https://example.invalid/" + RAW_BODY}
            with self.subTest(backend=backend), mock.patch.dict(os.environ, env, clear=True), mocked_gemini() as sdk:
                self.assertEqual(seo.generate("合成本文", []), generated_fixture())
                self.assert_client_options(sdk, vertexai, key)
                sdk.client.close.assert_called_once_with()
        self.assert_private_values_hidden()

    def test_only_25_model_overrides_use_thinking_budget_instead_of_low(self):
        for model in ("gemini-2.5-flash", "gemini-2.5-pro", "gemini-3.8-flash",
                      "gemini-3.1-pro-preview", "gemini-2.50-flash"):
            with self.subTest(model=model), mock.patch.dict(os.environ, {
                    "GEMINI_API_KEY": DEVELOPER_KEY, "GEMINI_MODEL": " " + model + " "}, clear=True), mocked_gemini() as sdk:
                self.assertEqual(seo.generate("合成本文", []), generated_fixture())
                expected = {"thinking_budget": 1024} if model.startswith("gemini-2.5-") else {"thinking_level": "LOW"}
                sdk.types.ThinkingConfig.assert_called_once_with(**expected)
                call = sdk.client.models.generate_content.call_args.kwargs
                self.assertEqual(call["model"], model)
                self.assertEqual(vars(call["config"].thinking_config), expected)
                sdk.client.close.assert_called_once_with()

    def test_invalid_json_repair_preserves_reference_data_and_client(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": DEVELOPER_KEY}, clear=True), mocked_gemini(
                [types.SimpleNamespace(text="not-json " + RAW_BODY), response()]) as sdk:
            self.assertEqual(seo.generate("同じ合成本文", [{"query": "合成検索語"}]), generated_fixture())
            calls = sdk.client.models.generate_content.call_args_list
            self.assertEqual(len(calls), 2)
            first, second = [call.kwargs for call in calls]
            self.assertTrue(second["contents"].startswith(first["contents"]))
            self.assertEqual(first["model"], second["model"])
            self.assertEqual(first["config"].system_instruction, second["config"].system_instruction)
            self.assertIn("前回の出力が形式検証に失敗", second["contents"])
            self.assertNotIn(RAW_BODY, second["contents"])
            self.assertEqual(repair_feedback(calls[1]), {"reason": "JSON_PARSE_OR_TYPE", "field": "$"})
            sdk.constructor.assert_called_once()
            sdk.client.close.assert_called_once_with()
        self.assert_private_values_hidden()

    def test_validation_diagnostics_expose_only_fixed_reason_and_character_count(self):
        invalid = generated_fixture()
        invalid["definition"] = "短い"
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": DEVELOPER_KEY}, clear=True), mocked_gemini(
                [response(invalid), response()]) as sdk:
            self.assertEqual(seo.generate("合成本文", []), generated_fixture())
            self.assertEqual(repair_feedback(sdk.client.models.generate_content.call_args), {
                "reason": "TEXT_LENGTH", "field": "definition", "actual_length": 2,
                "min_length": 40, "max_length": 60})
            self.assertNotIn("短い", sdk.client.models.generate_content.call_args.kwargs["config"].system_instruction)
        self.assertIn("reason=TEXT_LENGTH, field=definition, actual_length=2", self.stdout.getvalue())
        self.assertNotIn("短い", self.stdout.getvalue())
        self.assert_private_values_hidden()

    def test_validation_failure_reports_model_and_fixed_schema_reason(self):
        invalid = generated_fixture()
        invalid["json_ld"]["mainEntity"][0]["name"] = RAW_BODY
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": DEVELOPER_KEY}, clear=True), mocked_gemini(
                [response(invalid), response(invalid), response(invalid)]) as sdk:
            with self.assertRaises(seo.OptimizerError) as raised:
                seo.generate("合成本文", [])
            message = str(raised.exception)
            self.assertIn("model=gemini-3.8-flash, reason=JSON_LD_MISMATCH", message)
            self.assertEqual(sdk.client.models.generate_content.call_count, 3)
            self.assert_private_values_hidden(message)

    def test_semantic_invalid_or_empty_responses_are_repaired_before_return(self):
        bad_length = generated_fixture()
        bad_length["definition"] = "短い"
        bad_schema = generated_fixture()
        bad_schema["json_ld"]["mainEntity"][0]["name"] = "表示FAQと一致しない質問ですか？"
        cases = [response(bad_length), response(bad_schema), response([]),
                 types.SimpleNamespace(text=""), types.SimpleNamespace(text=None)]
        for index, invalid in enumerate(cases):
            with self.subTest(case=index), mock.patch.dict(os.environ, {
                    "GEMINI_API_KEY": DEVELOPER_KEY}, clear=True), mocked_gemini([invalid, response()]) as sdk:
                self.assertEqual(seo.generate("合成本文", []), generated_fixture())
                self.assertEqual(sdk.client.models.generate_content.call_count, 2)
                sdk.client.close.assert_called_once_with()

    def test_three_invalid_responses_stop_without_fourth_call_and_close(self):
        for texts in (("not-json", RAW_BODY), ("{}", "null"), ("[]", "")):
            replies = [types.SimpleNamespace(text=text) for text in (*texts, texts[0])] + [response()]
            with self.subTest(texts=texts), mock.patch.dict(os.environ, {
                    "GEMINI_API_KEY": DEVELOPER_KEY}, clear=True), mocked_gemini(replies) as sdk:
                with self.assertRaises(seo.OptimizerError) as raised:
                    seo.generate("合成本文", [])
                self.assertIn("3回とも検証に失敗", str(raised.exception))
                self.assertEqual(sdk.client.models.generate_content.call_count, 3)
                sdk.client.close.assert_called_once_with()
                self.assert_private_values_hidden(str(raised.exception))

    def test_client_constructor_error_exposes_only_safe_backend_model_and_status(self):
        for key, backend, code, status in ((VERTEX_KEY, "developer", 403, None),
                                           (DEVELOPER_KEY, "developer", None, 401)):
            with self.subTest(backend=backend), mock.patch.dict(os.environ, {
                    "GEMINI_API_KEY": key, "GEMINI_MODEL": "gemini-3.8-flash-preview"}, clear=True), mocked_gemini(
                        constructor_error=provider_error(code, status)) as sdk:
                with self.assertRaises(seo.OptimizerError) as raised:
                    seo.generate("合成本文", [])
                message = str(raised.exception)
                self.assertIn("backend=" + backend, message)
                self.assertIn("model=gemini-3.8-flash-preview", message)
                self.assertIn(f"status={code or status}", message)
                self.assert_private_values_hidden(message)
                sdk.constructor.assert_called_once()
                sdk.client.models.generate_content.assert_not_called()
                sdk.client.close.assert_not_called()

    def test_generation_api_errors_are_not_repaired_and_always_close(self):
        for code in (400, 401, 402, 403, 404, 408, 429, 503, 504):
            for after_repair in (False, True):
                retryable = code in (408, 429, 503, 504)
                transport_calls = 4 if retryable else 1
                replies = ([types.SimpleNamespace(text="{}")] if after_repair else []) + [
                    provider_error(code) for _ in range(transport_calls)]
                with self.subTest(code=code, after_repair=after_repair), mock.patch.dict(os.environ, {
                        "GEMINI_API_KEY": VERTEX_KEY, "GEMINI_BACKEND": "vertex",
                        "GEMINI_FALLBACK_MODELS": ""}, clear=True), mocked_gemini(replies) as sdk:
                    self.sleep.reset_mock()
                    with self.assertRaises(seo.OptimizerError) as raised:
                        seo.generate("合成本文", [])
                    message = str(raised.exception)
                    self.assertIn(f"backend=vertexai, model=gemini-3.8-flash, status={code}", message)
                    self.assert_private_values_hidden(message)
                    self.assertEqual(sdk.client.models.generate_content.call_count,
                                     transport_calls + int(after_repair))
                    self.assertEqual(self.sleep.call_args_list,
                                     [mock.call(10), mock.call(20), mock.call(40)] if retryable else [])
                    sdk.client.close.assert_called_once_with()

    def test_error_status_is_allowlisted_and_close_runs_if_config_setup_fails(self):
        for code, fallback, expected in ((None, 429, "429"), (0, 503, "503"),
                                          (99, None, "unknown"), (600, None, "unknown"),
                                          (RAW_BODY, None, "unknown"), ("403", None, "unknown"),
                                          (None, RAW_BODY, "unknown")):
            with self.subTest(code=code, status_code=fallback):
                message = seo.gemini_error(provider_error(code, fallback), False, "gemini-3.8-flash")
                self.assertIn("status=" + expected, message)
                self.assertIn("backend=developer", message)
                self.assert_private_values_hidden(message)
        for constructor in ("ThinkingConfig", "GenerateContentConfig"):
            with self.subTest(config=constructor), mock.patch.dict(os.environ, {
                    "GEMINI_API_KEY": DEVELOPER_KEY}, clear=True), mocked_gemini() as sdk:
                getattr(sdk.types, constructor).side_effect = RuntimeError("synthetic-config-error")
                with self.assertRaises(seo.OptimizerError) as raised:
                    seo.generate("合成本文", [])
                self.assertIn("status=unknown", str(raised.exception))
                self.assertNotIn("synthetic-config-error", str(raised.exception))
                sdk.client.models.generate_content.assert_not_called()
                sdk.client.close.assert_called_once_with()

    def test_error_info_reasons_are_projected_to_fixed_labels_only(self):
        for reason in ("API_KEY_SERVICE_BLOCKED", "SERVICE_DISABLED", "BILLING_DISABLED", "IAM_PERMISSION_DENIED"):
            exc = provider_error(403)
            exc.details = {"error": {"message": RAW_BODY, "details": [
                {"reason": reason, "metadata": {"project": RAW_BODY, "api_key": VERTEX_KEY}},
                {"reason": RAW_BODY}, {"reason": [RAW_BODY]}]}}
            message = seo.gemini_error(exc, True, "gemini-3.8-flash")
            self.assertIn("reason=" + reason, message)
            self.assert_private_values_hidden(message)

    def test_error_info_handles_malformed_details_and_classifies_only_fixed_phrase(self):
        for payload in ([], None, {"error": None}, {"error": {"details": RAW_BODY}},
                        {"error": {"details": [None, RAW_BODY, {"reason": {}}]}}):
            exc = provider_error(403)
            exc.details = payload
            message = seo.gemini_error(exc, True, "gemini-3.8-flash")
            self.assert_private_values_hidden(message)
        exc = provider_error(403)
        exc.details = {"error": {"message": "API keys are not supported by this API. " + RAW_BODY}}
        message = seo.gemini_error(exc, True, "gemini-3.8-flash")
        self.assertIn("reason=API_KEY_NOT_SUPPORTED", message)
        self.assert_private_values_hidden(message)


if __name__ == "__main__":
    unittest.main()
