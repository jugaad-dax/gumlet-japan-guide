"""Offline Dec 14 repair/fallback regressions; no live models or credentials.

Model names in configuration-shape tests do not assert provider availability.
"""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
from unittest import mock

from test_seo_aio_gemini import (
    DEVELOPER_KEY, RAW_BODY, VERTEX_KEY, GeminiOfflineTestCase,
    mocked_gemini, provider_error, repair_feedback, response,
)
from test_seo_aio_optimizer import (
    OfflineTestCase, generated_fixture, html_fixture, mocked_services, seo, snapshot,
)


class RepairMetadataTests(OfflineTestCase):
    def feedback(self, data):
        with self.assertRaises(seo.OptimizerError) as raised:
            seo.validate_generation(data)
        return seo.validation_feedback(raised.exception)

    def test_exact_bounds_and_actual_lengths_for_every_text_field(self):
        for field, minimum, maximum in (("definition", 40, 60), ("points[1]", 5, 200),
                                        ("faqs[1].question", 5, 150), ("faqs[1].answer", 10, 600)):
            for length in (minimum - 1, minimum, maximum, maximum + 1):
                with self.subTest(field=field, length=length):
                    data = generated_fixture()
                    text = "文" * length
                    if field == "definition":
                        data["definition"] = text
                    elif field.startswith("points"):
                        data["points"][1] = text
                    else:
                        data["faqs"][1][field.rsplit(".", 1)[1]] = text
                        data["json_ld"] = seo.faq_schema(data["faqs"])
                    if minimum <= length <= maximum:
                        self.assertEqual(seo.validate_generation(data), data)
                    else:
                        self.assertEqual(self.feedback(data), {
                            "reason": "TEXT_LENGTH", "field": field, "actual_length": length,
                            "min_length": minimum, "max_length": maximum})

    def test_missing_required_and_extra_keys_are_precise_but_never_raw(self):
        data = generated_fixture()
        del data["definition"]
        del data["json_ld"]
        data[RAW_BODY] = DEVELOPER_KEY
        data["answer"] = "wrong level"
        self.assertEqual(self.feedback(data), {
            "reason": "JSON_KEYS", "field": "$", "missing_keys": ["definition", "json_ld"],
            "extra_keys": ["UNRECOGNIZED_KEY", "answer"], "missing_key_count": 2, "extra_key_count": 2})

    def test_nested_faq_keys_and_collection_bounds_name_the_failed_field(self):
        for field, reason in (("points", "POINT_COUNT"), ("faqs", "FAQ_COUNT")):
            data = generated_fixture()
            data[field] = data[field][:2]
            self.assertEqual(self.feedback(data), {
                "reason": reason, "field": field, "actual_count": 2, "min_count": 3, "max_count": 5})
        data = generated_fixture()
        del data["faqs"][2]["answer"]
        data["faqs"][2][VERTEX_KEY] = RAW_BODY
        self.assertEqual(self.feedback(data), {
            "reason": "FAQ_SHAPE", "field": "faqs[2]", "missing_keys": ["answer"],
            "extra_keys": ["UNRECOGNIZED_KEY"], "missing_key_count": 1, "extra_key_count": 1})

    def test_schema_reports_exact_nested_path_and_missing_key(self):
        data = generated_fixture()
        del data["json_ld"]["mainEntity"][1]["acceptedAnswer"]["text"]
        self.assertEqual(self.feedback(data), {
            "reason": "JSON_LD_MISMATCH", "field": "json_ld.mainEntity[1].acceptedAnswer",
            "missing_keys": ["text"], "extra_keys": [], "missing_key_count": 1, "extra_key_count": 0})
        data = generated_fixture()
        data["json_ld"]["mainEntity"][2]["acceptedAnswer"]["text"] = RAW_BODY
        self.assertEqual(self.feedback(data), {
            "reason": "JSON_LD_MISMATCH", "field": "json_ld.mainEntity[2].acceptedAnswer.text"})

    def test_nonstring_and_whitespace_preserve_length_metadata_and_fail_validation(self):
        for value, length in ((None, -1), (12345, -1), (" xxxxx ", 7)):
            data = generated_fixture()
            data["points"][0] = value
            self.assertEqual(self.feedback(data), {
                "reason": "TEXT_LENGTH", "field": "points[0]", "actual_length": length,
                "min_length": 5, "max_length": 200})

    def test_feedback_filters_forged_error_fields_and_metadata(self):
        error = seo.OptimizerError(RAW_BODY)
        error.validation_field = "faqs[0]." + DEVELOPER_KEY
        error.validation_metadata = {
            "actual_length": RAW_BODY, "min_length": True, "max_length": {"key": VERTEX_KEY},
            "extra_keys": [DEVELOPER_KEY, "answer", {"unsafe": RAW_BODY}],
            RAW_BODY: VERTEX_KEY}
        self.assertEqual(seo.validation_feedback(error), {
            "reason": "JSON_PARSE_OR_TYPE", "field": "$", "extra_keys": ["UNRECOGNIZED_KEY", "answer"]})
        self.assertEqual(seo.validation_feedback(ValueError(RAW_BODY)), {
            "reason": "JSON_PARSE_OR_TYPE", "field": "$"})


class BoundedRepairGenerationTests(GeminiOfflineTestCase):
    def setUp(self):
        super().setUp()
        os.environ.update({"GEMINI_API_KEY": DEVELOPER_KEY})

    def tearDown(self):
        self.assert_private_values_hidden()
        super().tearDown()

    def test_scope_then_definition_length_is_validated_and_corrected_on_third_attempt(self):
        bad_scope = generated_fixture()
        bad_scope["points"].append("DRMは月額99ドルの追加料金です。" + RAW_BODY)
        bad_length = generated_fixture()
        bad_length["definition"] = "文" * 27
        with mocked_gemini([response(bad_scope), response(bad_length), response()]) as sdk:
            self.assertEqual(seo.generate("合成本文末尾", []), generated_fixture())
            calls = sdk.client.models.generate_content.call_args_list
            self.assertEqual(len(calls), 3)
            self.assertEqual(repair_feedback(calls[1]), {
                "reason": "MISSING_PLAN_SCOPE", "field": "points[3]"})
            self.assertEqual(repair_feedback(calls[2]), {
                "reason": "TEXT_LENGTH", "field": "definition", "actual_length": 27,
                "min_length": 40, "max_length": 60})
            self.assertEqual(len({call.kwargs["config"].system_instruction for call in calls}), 1)
            for call in calls[1:]:
                prompt = call.kwargs["contents"]
                self.assertGreater(prompt.rindex("修復指示（参考データより後の最終指示）"), prompt.index("合成本文末尾"))
                self.assertTrue(prompt.endswith("完全一致を再確認してください。"))
            # Previous candidate is available for repair only in memory, never logs.
            self.assertIn(RAW_BODY, calls[1].kwargs["contents"])
            sdk.client.close.assert_called_once_with()
        self.sleep.assert_not_called()

    def test_length_feedback_in_prompt_covers_points_question_and_answer(self):
        cases = (("points[2]", 201, 5, 200), ("faqs[2].question", 151, 5, 150),
                 ("faqs[2].answer", 601, 10, 600))
        for field, actual, minimum, maximum in cases:
            with self.subTest(field=field):
                invalid = generated_fixture()
                if field.startswith("points"):
                    invalid["points"][2] = "文" * actual
                else:
                    invalid["faqs"][2][field.rsplit(".", 1)[1]] = "文" * actual
                with mocked_gemini([response(invalid), response()]) as sdk:
                    self.assertEqual(seo.generate("合成本文", []), generated_fixture())
                    self.assertEqual(repair_feedback(sdk.client.models.generate_content.call_args), {
                        "reason": "TEXT_LENGTH", "field": field, "actual_length": actual,
                        "min_length": minimum, "max_length": maximum})

    def test_missing_extra_required_key_feedback_is_appended_after_all_reference_data(self):
        invalid = generated_fixture()
        del invalid["faqs"][0]["answer"]
        invalid["faqs"][0][RAW_BODY] = DEVELOPER_KEY
        with mocked_gemini([response(invalid), response()]) as sdk:
            seo.generate("合成本文末尾", [{"query": "合成検索語"}])
            call = sdk.client.models.generate_content.call_args
            self.assertEqual(repair_feedback(call), {
                "reason": "FAQ_SHAPE", "field": "faqs[0]", "missing_keys": ["answer"],
                "extra_keys": ["UNRECOGNIZED_KEY"], "missing_key_count": 1, "extra_key_count": 1})
            prompt = call.kwargs["contents"]
            self.assertGreater(prompt.rindex("修復指示（参考データより後の最終指示）"), prompt.rindex(RAW_BODY))
            self.assertIn("missing_keys=[\"answer\"]", self.stdout.getvalue())
            self.assertIn("extra_keys=[\"UNRECOGNIZED_KEY\"]", self.stdout.getvalue())

    def test_third_attempt_must_pass_full_validation_and_stops_without_fourth(self):
        invalid = generated_fixture()
        invalid["json_ld"]["mainEntity"][0]["acceptedAnswer"]["text"] = RAW_BODY
        with mocked_gemini([response(invalid)] * 3 + [response()]) as sdk:
            with self.assertRaisesRegex(seo.OptimizerError, "3回とも検証に失敗") as raised:
                seo.generate("合成本文", [])
            self.assertIn("reason=JSON_LD_MISMATCH", str(raised.exception))
            self.assertEqual(sdk.client.models.generate_content.call_count, 3)
            self.assertEqual(self.stdout.getvalue().count("validation_failed"), 3)
            self.assertNotIn("generation succeeded", self.stdout.getvalue())
            sdk.client.close.assert_called_once_with()

    def test_global_validation_limit_is_not_reset_by_fallback(self):
        replies = [response({}), provider_error(404), response({}), response({}), response()]
        with mocked_gemini(replies) as sdk:
            with self.assertRaisesRegex(seo.OptimizerError, "3回とも検証に失敗"):
                seo.generate("合成本文", [])
            self.assertEqual([call.kwargs["model"] for call in sdk.client.models.generate_content.call_args_list],
                             [seo.MODEL] * 2 + [seo.FALLBACK_MODELS[0]] * 2)
            self.assertEqual(self.stdout.getvalue().count("validation_failed"), 3)

    def test_503_and_504_retry_10_20_40_before_regular_fallback(self):
        for code in (503, 504):
            with self.subTest(code=code), mocked_gemini([provider_error(code)] * 4 + [response()]) as sdk:
                self.sleep.reset_mock()
                self.assertEqual(seo.generate("合成本文", []), generated_fixture())
                self.assertEqual([call.kwargs["model"] for call in sdk.client.models.generate_content.call_args_list],
                                 [seo.MODEL] * 4 + ["gemini-3.6-flash"])
                self.assertEqual(self.sleep.call_args_list, [mock.call(10), mock.call(20), mock.call(40)])

    def test_per_request_timeout_shrinks_to_remaining_budget_on_repair(self):
        with mocked_gemini() as sdk:
            def reply(**kwargs):
                self.monotonic.return_value = seo.GENERATION_BUDGET_SECONDS - 4.321
                return response({})
            sdk.client.models.generate_content.side_effect = lambda **kw: (
                reply(**kw) if sdk.client.models.generate_content.call_count == 1 else response())
            self.assertEqual(seo.generate("合成本文", []), generated_fixture())
            calls = sdk.client.models.generate_content.call_args_list
            self.assertEqual(calls[0].kwargs["config"].http_options["timeout"], 90000)
            self.assertGreaterEqual(calls[1].kwargs["config"].http_options["timeout"], 4320)
            self.assertLessEqual(calls[1].kwargs["config"].http_options["timeout"], 4321)

    def test_response_property_error_is_sanitized_not_mistaken_for_validation(self):
        class BrokenResponse:
            @property
            def text(self):
                raise ValueError(RAW_BODY + DEVELOPER_KEY)
        with mocked_gemini([BrokenResponse(), response()]) as sdk:
            with self.assertRaises(seo.OptimizerError) as raised:
                seo.generate("合成本文", [])
            self.assertIn("status=unknown", str(raised.exception))
            self.assert_private_values_hidden(str(raised.exception))
            self.assertEqual(sdk.client.models.generate_content.call_count, 1)
            self.assertNotIn("validation_failed", self.stdout.getvalue())

    def test_no_lite_defaults_and_lite_primary_or_fallback_overrides_fail_before_client(self):
        self.assertEqual(seo.FALLBACK_MODELS, ("gemini-3.6-flash",))
        for variable in ("GEMINI_MODEL", "GEMINI_FALLBACK_MODELS"):
            for value in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite"):
                with self.subTest(variable=variable, value=value), mock.patch.dict(os.environ, {
                        variable: value}), mocked_gemini() as sdk:
                    with self.assertRaises(seo.OptimizerError):
                        seo.generate("合成本文", [])
                    sdk.constructor.assert_not_called()

    def test_main_suppresses_string_status_and_exception_class_name(self):
        error = type("Private" + RAW_BODY, (Exception,), {})(DEVELOPER_KEY)
        error.status_code = VERTEX_KEY
        error.code = RAW_BODY
        with mock.patch.object(seo, "run", side_effect=error), mock.patch("sys.argv", ["optimizer"]):
            self.assertEqual(seo.main(), 1)
        self.assertIn("status=unknown", self.stderr.getvalue())


class RepairRunSafetyTests(GeminiOfflineTestCase):
    def test_all_invalid_generation_never_writes_and_valid_dry_run_never_logs_generated_text(self):
        original_generate = seo.generate
        for dry_run, all_invalid in ((False, True), (True, True), (True, False)):
            with self.subTest(dry_run=dry_run, all_invalid=all_invalid), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / "repo"
                target = root / "guide/embed/index.html"
                target.parent.mkdir(parents=True)
                target.write_text(html_fixture("https://site-speedup.com/guide/embed/"), encoding="utf-8")
                (root / "sitemap.xml").write_text(
                    '<urlset><url><loc>https://site-speedup.com/guide/embed/</loc><lastmod>2026-01-01</lastmod></url></urlset>',
                    encoding="utf-8")
                report = Path(directory) / "report"
                before = snapshot(root)
                invalid = generated_fixture()
                invalid["definition"] = "短い"
                replies = [response(invalid)] * 3 if all_invalid else [response()]
                with mocked_services() as services, mocked_gemini(replies) as sdk:
                    services.generate.side_effect = original_generate
                    if all_invalid:
                        with self.assertRaisesRegex(seo.OptimizerError, "3回とも検証に失敗"):
                            seo.run(root, dry_run, report)
                        self.assertEqual(sdk.client.models.generate_content.call_count, 3)
                    else:
                        seo.run(root, dry_run, report)
                    log = services.output.getvalue()
                    self.assertNotIn("短い", log)
                    self.assertNotIn(generated_fixture()["definition"], log)
                    self.assertNotIn("自動テスト専用の確認項目一", log)
                self.assertEqual(snapshot(root), before)
                self.assertFalse(report.exists())
