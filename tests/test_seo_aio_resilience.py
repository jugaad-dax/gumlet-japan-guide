"""Offline Gemini retry/fallback contract tests; never call an API or sleep.

Run with PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests
-p 'test_seo_aio_*.py' -v. SDK modules and optional httpx timeout types are
provided at import boundaries when those third-party packages are unavailable.
"""
from __future__ import annotations

from contextlib import contextmanager
import os
import re
import sys
import types
from unittest import mock

from test_seo_aio_gemini import (
    DEVELOPER_KEY, RAW_BODY, VERTEX_KEY, GeminiOfflineTestCase,
    mocked_gemini, provider_error, response,
)
from test_seo_aio_optimizer import generated_fixture, seo


PRIMARY = "gemini-3.8-flash"
FALLBACK_ONE = "gemini-3.5-flash-lite"
FALLBACK_TWO = "gemini-3.1-flash-lite"
STABLE_FLASH_ID = r"gemini-[0-9]+(?:\.[0-9]+)?-flash(?:-lite)?"


@contextmanager
def httpx_timeout_types():
    """Use real httpx when installed, otherwise stub its public type hierarchy."""
    try:
        import httpx
    except ImportError:
        httpx = types.ModuleType("httpx")
        httpx.TimeoutException = type("TimeoutException", (Exception,), {})
        for name in ("ReadTimeout", "ConnectTimeout", "WriteTimeout", "PoolTimeout"):
            setattr(httpx, name, type(name, (httpx.TimeoutException,), {}))
        with mock.patch.dict(sys.modules, {"httpx": httpx}):
            yield httpx
    else:
        yield httpx


class ResilienceOfflineTestCase(GeminiOfflineTestCase):
    def setUp(self):
        super().setUp()
        os.environ.update({
            "GEMINI_API_KEY": DEVELOPER_KEY,
            "GEMINI_FALLBACK_MODELS": f"{FALLBACK_ONE},{FALLBACK_TWO}",
        })

    def tearDown(self):
        self.assert_private_values_hidden()
        super().tearDown()

    def assert_models(self, sdk, expected):
        calls = sdk.client.models.generate_content.call_args_list
        self.assertEqual([call.kwargs["model"] for call in calls], expected)
        # Retry/fallback must retain the exact same untrusted source data.
        self.assertEqual(len({call.kwargs["contents"] for call in calls}), 1)
        sdk.constructor.assert_called_once()
        sdk.client.close.assert_called_once_with()

    def assert_backoff(self, seconds):
        self.assertEqual(self.sleep.call_args_list, [mock.call(value) for value in seconds])

    def assert_safe_failure(self, sdk, status=None):
        with self.assertRaises(seo.OptimizerError) as raised:
            seo.generate("同じ合成本文", [{"query": "合成検索語"}])
        message = str(raised.exception)
        self.assertTrue(message)
        if status is not None:
            self.assertIn(f"status={status}", message)
        self.assert_private_values_hidden(message)
        sdk.client.close.assert_called_once_with()
        return message

    def assert_success_logged(self, model):
        lines = self.stdout.getvalue().splitlines()
        self.assertTrue(any(f"model={model}" in line and
                            ("success" in line.lower() or "succeed" in line.lower() or "成功" in line)
                            for line in lines), "Successful model needs an explicit safe success log")


class GeminiCandidateTests(ResilienceOfflineTestCase):
    def test_default_model_and_stable_developer_fallback_tuple_are_preserved(self):
        self.assertEqual(seo.MODEL, PRIMARY)
        self.assertIsInstance(seo.FALLBACK_MODELS, tuple)
        self.assertGreaterEqual(len(seo.FALLBACK_MODELS), 1)
        self.assertLessEqual(len(seo.FALLBACK_MODELS), 2)
        self.assertEqual(seo.FALLBACK_MODELS[0], FALLBACK_ONE)
        for model in seo.FALLBACK_MODELS:
            self.assertIsNotNone(re.fullmatch(STABLE_FLASH_ID, model))
        os.environ.pop("GEMINI_FALLBACK_MODELS")
        self.assertEqual(seo.gemini_model_candidates(False, PRIMARY),
                         list(dict.fromkeys((PRIMARY, *seo.FALLBACK_MODELS))))
        self.assertEqual(seo.gemini_model_candidates(True, PRIMARY), [PRIMARY])

    def test_explicit_blank_disables_fallback_for_both_backends(self):
        for value in ("", " \t\n"):
            for vertexai in (False, True):
                with self.subTest(value=value, vertexai=vertexai), mock.patch.dict(
                        os.environ, {"GEMINI_FALLBACK_MODELS": value}):
                    self.assertEqual(seo.gemini_model_candidates(vertexai, PRIMARY), [PRIMARY])

    def test_explicit_stable_flash_overrides_work_on_either_backend_in_order(self):
        for vertexai in (False, True):
            for models in (("gemini-4-flash",), (FALLBACK_ONE, FALLBACK_TWO)):
                with self.subTest(vertexai=vertexai, models=models), mock.patch.dict(
                        os.environ, {"GEMINI_FALLBACK_MODELS": " , ".join(models)}):
                    self.assertEqual(seo.gemini_model_candidates(vertexai, PRIMARY), [PRIMARY, *models])

    def test_primary_and_fallback_duplicates_are_removed_stably(self):
        for value, expected in (
                (f"{PRIMARY},{FALLBACK_ONE}", [PRIMARY, FALLBACK_ONE]),
                (f"{FALLBACK_ONE},{PRIMARY}", [PRIMARY, FALLBACK_ONE]),
                (f"{FALLBACK_ONE},{FALLBACK_ONE}", [PRIMARY, FALLBACK_ONE]),
                (f"{PRIMARY},{PRIMARY}", [PRIMARY])):
            for vertexai in (False, True):
                with self.subTest(value=value, vertexai=vertexai), mock.patch.dict(
                        os.environ, {"GEMINI_FALLBACK_MODELS": value}):
                    self.assertEqual(seo.gemini_model_candidates(vertexai, PRIMARY), expected)

    def test_invalid_fallback_environment_is_safe_and_never_constructs_client(self):
        invalid = (
            RAW_BODY, "gemini-3.5-pro", "gemini-3.5-flash-preview", "models/gemini-3.5-flash",
            "GEMINI-3.5-flash", "gemini-3.5.1-flash", "gemini--3-flash", "gemini-3_flash",
            "gemini-3.5 flash", "gemini-3.5\n-flash", "gemini-3.5-flash-lite?key=" + DEVELOPER_KEY,
            f"{FALLBACK_ONE},", f",{FALLBACK_ONE}", f"{FALLBACK_ONE}, ,{FALLBACK_TWO}",
            f"{FALLBACK_ONE},{FALLBACK_TWO},gemini-4-flash",
        )
        for value in invalid:
            with self.subTest(invalid=value), mock.patch.dict(os.environ, {
                    "GEMINI_FALLBACK_MODELS": value}), mocked_gemini() as sdk:
                with self.assertRaises(seo.OptimizerError) as raised:
                    seo.generate("合成本文", [])
                message = str(raised.exception)
                self.assertIn("GEMINI_FALLBACK_MODELS", message)
                self.assertNotIn(value, message + self.stdout.getvalue() + self.stderr.getvalue())
                self.assert_private_values_hidden(message)
                sdk.constructor.assert_not_called()
                sdk.client.models.generate_content.assert_not_called()
                sdk.client.close.assert_not_called()
                self.sleep.assert_not_called()


class GeminiTransportHelperTests(ResilienceOfflineTestCase):
    def test_status_returns_only_valid_integer_http_codes_and_unknown(self):
        cases = (
            (provider_error(503, 429), 503),
            (provider_error(None, 429), 429),
            (provider_error(0, 504), 504),
            (provider_error(True, 403), 403),
            (provider_error("503", 429), 429),
            (provider_error(100), 100), (provider_error(599), 599),
            (provider_error(99), "unknown"), (provider_error(600), "unknown"),
            (provider_error(True), "unknown"), (provider_error(False), "unknown"),
            (provider_error("503"), "unknown"), (provider_error(RAW_BODY), "unknown"),
        )
        for error, expected in cases:
            with self.subTest(code=error.code, status_code=error.status_code):
                result = seo.gemini_status(error)
                self.assertEqual(result, expected)
                self.assertIs(type(result), str if expected == "unknown" else int)
        error = provider_error(RAW_BODY, "503")
        error.response = types.SimpleNamespace(status_code=408)
        self.assertEqual(seo.gemini_status(error), 408)

    def test_timeout_detection_uses_types_not_secret_bearing_message(self):
        with httpx_timeout_types() as httpx:
            for kind in (TimeoutError, httpx.TimeoutException, httpx.ReadTimeout,
                         httpx.ConnectTimeout, httpx.WriteTimeout, httpx.PoolTimeout):
                with self.subTest(timeout=kind.__name__):
                    self.assertIs(seo.gemini_is_timeout(kind(RAW_BODY)), True)
            for error in (RuntimeError("ReadTimeout TimeoutError " + RAW_BODY),
                          provider_error(408), provider_error(504), ValueError(RAW_BODY)):
                self.assertIs(seo.gemini_is_timeout(error), False)

    def test_overload_reason_logs_only_fixed_allowlisted_labels(self):
        for label in ("MODEL_HIGH_DEMAND", "MODEL_OVERLOADED"):
            error = provider_error(503)
            error.details = {"error": {"message": label + ": " + RAW_BODY,
                                       "details": [{"reason": label, "metadata": {"key": VERTEX_KEY}},
                                                   {"reason": RAW_BODY}]}}
            message = seo.gemini_error(error, False, PRIMARY)
            self.assertIn("reason=" + label, message)
            self.assert_private_values_hidden(message)


class GeminiRetryFallbackTests(ResilienceOfflineTestCase):
    def test_503_retries_three_times_then_next_model_succeeds(self):
        with mocked_gemini([provider_error(503) for _ in range(4)] + [response()]) as sdk:
            self.assertEqual(seo.generate("同じ合成本文", [{"query": "合成検索語"}]), generated_fixture())
            self.assert_models(sdk, [PRIMARY] * 4 + [FALLBACK_ONE])
            self.assert_backoff([10, 20, 40])
            self.assert_client_options(sdk, False, DEVELOPER_KEY)
            self.assert_success_logged(FALLBACK_ONE)
            instructions = [call.kwargs["config"].system_instruction
                            for call in sdk.client.models.generate_content.call_args_list]
            self.assertEqual(len(set(instructions)), 1)

    def test_404_uses_next_model_directly_without_retry_or_sleep(self):
        with mocked_gemini([provider_error(404), response()]) as sdk:
            self.assertEqual(seo.generate("同じ合成本文", []), generated_fixture())
            self.assert_models(sdk, [PRIMARY, FALLBACK_ONE])
            self.assert_backoff([])
            self.assert_success_logged(FALLBACK_ONE)

    def test_retryable_http_status_can_recover_on_same_model(self):
        for code in (408, 429, 503, 504):
            for failures in (1, 3):
                with self.subTest(code=code, failures=failures), mocked_gemini(
                        [provider_error(code) for _ in range(failures)] + [response()]) as sdk:
                    self.sleep.reset_mock()
                    self.assertEqual(seo.generate("同じ合成本文", []), generated_fixture())
                    self.assert_models(sdk, [PRIMARY] * (failures + 1))
                    self.assert_backoff([10, 20, 40][:failures])

    def test_429_and_http_timeout_exhaustion_never_fall_back(self):
        for code in (429, 408, 504):
            with self.subTest(code=code), mocked_gemini(
                    [provider_error(code) for _ in range(4)] + [response()]) as sdk:
                self.sleep.reset_mock()
                self.assert_safe_failure(sdk, code)
                self.assert_models(sdk, [PRIMARY] * 4)
                self.assert_backoff([10, 20, 40])

    def test_httpx_and_builtin_timeout_exhaustion_never_fall_back(self):
        with httpx_timeout_types() as httpx:
            for kind in (httpx.ReadTimeout, TimeoutError, httpx.TimeoutException,
                         httpx.ConnectTimeout, httpx.WriteTimeout, httpx.PoolTimeout):
                with self.subTest(timeout=kind.__name__), mocked_gemini(
                        [kind(RAW_BODY + DEVELOPER_KEY) for _ in range(4)] + [response()]) as sdk:
                    self.sleep.reset_mock()
                    self.assert_safe_failure(sdk)
                    self.assert_models(sdk, [PRIMARY] * 4)
                    self.assert_backoff([10, 20, 40])

    def test_httpx_and_builtin_timeout_can_recover_without_semantic_repair(self):
        with httpx_timeout_types() as httpx:
            for kind in (httpx.ReadTimeout, TimeoutError):
                with self.subTest(timeout=kind.__name__), mocked_gemini(
                        [kind(RAW_BODY), response()]) as sdk:
                    self.sleep.reset_mock()
                    self.assertEqual(seo.generate("同じ合成本文", []), generated_fixture())
                    self.assert_models(sdk, [PRIMARY, PRIMARY])
                    self.assert_backoff([10])
                    instructions = [call.kwargs["config"].system_instruction
                                    for call in sdk.client.models.generate_content.call_args_list]
                    self.assertEqual(instructions[0], instructions[1])

    def test_auth_request_billing_and_unknown_errors_fail_immediately(self):
        for code in (400, 401, 402, 403, None):
            with self.subTest(code=code), mocked_gemini([provider_error(code), response()]) as sdk:
                self.sleep.reset_mock()
                self.assert_safe_failure(sdk, code if code else "unknown")
                self.assert_models(sdk, [PRIMARY])
                self.assert_backoff([])

    def test_two_fallbacks_exhaust_404_without_retry_or_false_success(self):
        with mocked_gemini([provider_error(404) for _ in range(3)] + [response()]) as sdk:
            self.assert_safe_failure(sdk, 404)
            self.assert_models(sdk, [PRIMARY, FALLBACK_ONE, FALLBACK_TWO])
            self.assert_backoff([])

    def test_default_second_fallback_succeeds_after_both_earlier_models_are_missing(self):
        os.environ.pop("GEMINI_FALLBACK_MODELS")
        self.assertEqual(seo.FALLBACK_MODELS, (FALLBACK_ONE, FALLBACK_TWO))
        with mocked_gemini([provider_error(404), provider_error(404), response()]) as sdk:
            self.assertEqual(seo.generate("同じ合成本文", []), generated_fixture())
            self.assert_models(sdk, [PRIMARY, *seo.FALLBACK_MODELS])
            self.assert_backoff([])
            self.assert_success_logged(FALLBACK_TWO)

    def test_two_fallbacks_exhaust_503_with_bounded_per_model_backoff(self):
        with mocked_gemini([provider_error(503) for _ in range(12)] + [response()]) as sdk:
            self.assert_safe_failure(sdk, 503)
            self.assert_models(sdk, [PRIMARY] * 4 + [FALLBACK_ONE] * 4 + [FALLBACK_TWO] * 4)
            self.assert_backoff([10, 20, 40] * 3)

    def test_fallback_retry_budget_is_fresh_but_never_switches_backend(self):
        os.environ.update({"GEMINI_BACKEND": "vertex", "GOOGLE_GENAI_USE_VERTEXAI": "false"})
        with mocked_gemini([provider_error(503) for _ in range(6)] + [response()]) as sdk:
            self.assertEqual(seo.generate("同じ合成本文", []), generated_fixture())
            self.assert_models(sdk, [PRIMARY] * 4 + [FALLBACK_ONE] * 3)
            self.assert_backoff([10, 20, 40, 10, 20])
            self.assert_client_options(sdk, True, DEVELOPER_KEY)
            self.assert_success_logged(FALLBACK_ONE)
            self.assertNotIn("backend=developer", self.stdout.getvalue())

    def test_each_generate_owns_independent_client_and_vertex_has_no_default_fallback(self):
        os.environ.pop("GEMINI_FALLBACK_MODELS")
        os.environ.update({"GEMINI_API_KEY": VERTEX_KEY, "GOOGLE_GENAI_USE_VERTEXAI": "true"})
        with mocked_gemini([provider_error(404), response()]) as developer:
            self.assertEqual(seo.generate("同じ合成本文", []), generated_fixture())
            self.assert_models(developer, [PRIMARY, seo.FALLBACK_MODELS[0]])
            self.assert_client_options(developer, False, VERTEX_KEY)
        os.environ.update({"GEMINI_BACKEND": "vertex", "GEMINI_API_KEY": DEVELOPER_KEY,
                           "GOOGLE_GENAI_USE_VERTEXAI": "false"})
        with mocked_gemini([provider_error(404), response()]) as vertex:
            self.assert_safe_failure(vertex, 404)
            self.assert_models(vertex, [PRIMARY])
            self.assert_client_options(vertex, True, DEVELOPER_KEY)
        self.assertIsNot(developer.client, vertex.client)
        self.assert_backoff([])

    def test_explicit_empty_fallback_fails_after_primary_503_budget(self):
        os.environ["GEMINI_FALLBACK_MODELS"] = ""
        with mocked_gemini([provider_error(503) for _ in range(4)] + [response()]) as sdk:
            self.assert_safe_failure(sdk, 503)
            self.assert_models(sdk, [PRIMARY] * 4)
            self.assert_backoff([10, 20, 40])


class GeminiSharedBudgetTests(ResilienceOfflineTestCase):
    def test_semantic_repair_and_transport_retry_share_one_model_budget(self):
        replies = [provider_error(503), provider_error(503),
                   types.SimpleNamespace(text="not-json " + RAW_BODY),
                   provider_error(503), provider_error(503), response()]
        with mocked_gemini(replies) as sdk:
            self.assertEqual(seo.generate("同じ合成本文", []), generated_fixture())
            self.assert_models(sdk, [PRIMARY] * 5 + [FALLBACK_ONE])
            self.assert_backoff([10, 20, 40])
            instructions = [call.kwargs["config"].system_instruction
                            for call in sdk.client.models.generate_content.call_args_list]
            self.assertEqual(instructions[0], instructions[1])
            self.assertEqual(instructions[1], instructions[2])
            self.assertNotEqual(instructions[2], instructions[3])
            self.assertEqual(instructions[3], instructions[4])
            self.assertNotIn(RAW_BODY, "\n".join(instructions))

    def test_shared_budget_counts_mixed_transport_statuses_across_repair(self):
        replies = [provider_error(503), types.SimpleNamespace(text="{}"),
                   provider_error(429), provider_error(429), provider_error(429), response()]
        with mocked_gemini(replies) as sdk:
            self.assert_safe_failure(sdk, 429)
            self.assert_models(sdk, [PRIMARY] * 5)
            self.assert_backoff([10, 20, 40])

    def test_each_fallback_gets_one_independent_semantic_repair(self):
        invalid = types.SimpleNamespace(text="malformed " + RAW_BODY)
        with mocked_gemini([invalid, provider_error(404), invalid, response()]) as sdk:
            self.assertEqual(seo.generate("同じ合成本文", []), generated_fixture())
            self.assert_models(sdk, [PRIMARY, PRIMARY, FALLBACK_ONE, FALLBACK_ONE])
            self.assert_backoff([])
            instructions = [call.kwargs["config"].system_instruction
                            for call in sdk.client.models.generate_content.call_args_list]
            self.assertNotEqual(instructions[0], instructions[1])
            self.assertNotEqual(instructions[2], instructions[3])
            self.assertEqual(instructions[0], instructions[2])

    def test_repair_on_fallback_can_use_its_full_retry_budget(self):
        replies = [provider_error(404), types.SimpleNamespace(text="{}"),
                   provider_error(503), provider_error(503), provider_error(503), response()]
        with mocked_gemini(replies) as sdk:
            self.assertEqual(seo.generate("同じ合成本文", []), generated_fixture())
            self.assert_models(sdk, [PRIMARY] + [FALLBACK_ONE] * 5)
            self.assert_backoff([10, 20, 40])

    def test_two_malformed_json_outputs_still_stop_after_two_semantic_attempts(self):
        with mocked_gemini([types.SimpleNamespace(text=RAW_BODY),
                            types.SimpleNamespace(text="[]"), response()]) as sdk:
            self.assert_safe_failure(sdk)
            self.assert_models(sdk, [PRIMARY, PRIMARY])
            self.assert_backoff([])

    def test_http_option_constructor_errors_are_safe_and_do_not_construct_client(self):
        for name in ("HttpOptions", "HttpRetryOptions"):
            with self.subTest(constructor=name), mocked_gemini() as sdk:
                getattr(sdk.types, name).side_effect = RuntimeError(RAW_BODY + DEVELOPER_KEY)
                with self.assertRaises(seo.OptimizerError) as raised:
                    seo.generate("同じ合成本文", [])
                self.assert_private_values_hidden(str(raised.exception))
                sdk.constructor.assert_not_called()
                sdk.client.models.generate_content.assert_not_called()
                sdk.client.close.assert_not_called()
                self.assert_backoff([])


class GeminiDeadlineAndCleanupTests(ResilienceOfflineTestCase):
    def assert_deadline_failure(self):
        with self.assertRaises(seo.OptimizerError) as raised:
            seo.generate("同じ合成本文", [])
        message = str(raised.exception)
        self.assertIn("15分", message)
        self.assert_private_values_hidden(message)

    def test_deadline_is_checked_before_the_first_api_call(self):
        with mocked_gemini() as sdk:
            def construct(**kwargs):
                self.monotonic.return_value = 900.0
                return sdk.client
            sdk.constructor.side_effect = construct
            self.assert_deadline_failure()
            sdk.client.models.generate_content.assert_not_called()
            sdk.client.close.assert_called_once_with()
            self.assert_backoff([])

    def test_deadline_checked_before_sleep_without_waiting_or_falling_back(self):
        for code in (429, 503):
            with self.subTest(code=code), mocked_gemini() as sdk:
                self.monotonic.return_value = 0.0
                self.sleep.reset_mock()
                def late_error(**kwargs):
                    self.monotonic.return_value = 895.0
                    raise provider_error(code)
                sdk.client.models.generate_content.side_effect = late_error
                self.assert_deadline_failure()
                self.assert_models(sdk, [PRIMARY])
                self.assert_backoff([])

    def test_deadline_is_checked_again_before_api_call_after_mocked_sleep(self):
        with mocked_gemini([provider_error(503), response()]) as sdk:
            self.sleep.side_effect = lambda delay: setattr(self.monotonic, "return_value", 900.0)
            self.assert_deadline_failure()
            self.assert_models(sdk, [PRIMARY])
            self.assert_backoff([10])

    def test_deadline_is_shared_with_semantic_repair_and_fallback(self):
        for stage in ("repair", "fallback"):
            with self.subTest(stage=stage), mocked_gemini() as sdk:
                self.monotonic.return_value = 0.0
                def finish_after_deadline(**kwargs):
                    self.monotonic.return_value = 900.0
                    if stage == "fallback":
                        raise provider_error(404)
                    return types.SimpleNamespace(text="not-json " + RAW_BODY)
                sdk.client.models.generate_content.side_effect = finish_after_deadline
                self.assert_deadline_failure()
                self.assert_models(sdk, [PRIMARY])
                self.assert_backoff([])

    def test_request_started_before_deadline_may_finish_after_it(self):
        # The 90-second in-flight request is allowed to finish; it is not canceled.
        with mocked_gemini() as sdk:
            def finish_late(**kwargs):
                self.monotonic.return_value = 905.0
                return response()
            sdk.client.models.generate_content.side_effect = finish_late
            self.assertEqual(seo.generate("同じ合成本文", []), generated_fixture())
            self.assert_models(sdk, [PRIMARY])
            self.assert_backoff([])
            self.assert_client_options(sdk, False, DEVELOPER_KEY)

    def test_close_errors_are_safe_optimizer_errors_not_raw_provider_bodies(self):
        for outcome in (response(), provider_error(401)):
            with self.subTest(success=not isinstance(outcome, Exception)), mocked_gemini([outcome]) as sdk:
                sdk.client.close.side_effect = RuntimeError(RAW_BODY + DEVELOPER_KEY)
                self.assert_safe_failure(sdk, "unknown")
                self.assert_models(sdk, [PRIMARY])
                self.assert_backoff([])
