"""Offline scope guardrails; synthetic output only, never live API calls."""
import os
from unittest import mock

from test_seo_aio_optimizer import OfflineTestCase, generated_fixture, seo
from test_seo_aio_gemini import GeminiOfflineTestCase, mocked_gemini, repair_feedback, response, DEVELOPER_KEY, RAW_BODY


class PlanScopeTests(OfflineTestCase):
    def test_blanket_plan_claims_are_rejected(self):
        for text in ("全プランで月間3,000GBです。", "すべてのプランでDRMを利用できます。",
                     "全てのプランで同じ価格です。", "どのプランでも同じ機能です。",
                     "All plans include 3000 GB.", "Every plan supports DRM."):
            with self.subTest(text=text):
                data = generated_fixture()
                data["points"][0] = text
                with self.assertRaisesRegex(seo.OptimizerError, "一般化"):
                    seo.validate_generation(data)

    def test_unscoped_numeric_capacity_price_or_option_is_rejected(self):
        for text in ("月間配信枠は3,000GBです。", "月額99ドルの追加費用です。",
                     "月額＄９９の追加費用です。", "DRM保護を追加できます。",
                     "動的ウォーターマークを利用できます。", "動的透かしが利用できます。"):
            with self.subTest(text=text):
                data = generated_fixture()
                data["faqs"][0]["answer"] = text
                data["json_ld"] = seo.faq_schema(data["faqs"])
                with self.assertRaisesRegex(seo.OptimizerError, "対象プラン名"):
                    seo.validate_generation(data)

    def test_explicit_plan_scope_and_exceptions_are_accepted(self):
        data = generated_fixture()
        data["points"] = [
            "Creator・Growth・Businessの3プランには月間3,000GBの配信枠が含まれます。",
            "Freeは月間100GB、Enterpriseは個別条件です。",
            "DRMはCreator・Growth・Businessでは月額99ドルの追加アドオン、Enterpriseでは料金に含まれます。",
        ]
        self.assertEqual(seo.validate_generation(data), data)

    def test_definition_scope_is_checked_without_leaking_content(self):
        data = generated_fixture()
        data["definition"] = "動画配信ではDRMと公開条件を先に確認し、既存ページの説明に沿って設定項目を整理します。"
        with self.assertRaisesRegex(seo.OptimizerError, "対象プラン名"):
            seo.validate_generation(data)

    def test_generic_faq_question_is_not_an_asserted_plan_claim(self):
        data = generated_fixture()
        data["faqs"][0]["question"] = "DRMの対象プランはどこで確認できますか？"
        data["faqs"][0]["answer"] = "対象プランと契約条件は未確認のため、公式の料金表と契約画面で確認してください。"
        data["json_ld"] = seo.faq_schema(data["faqs"])
        self.assertEqual(seo.validate_generation(data), data)


class GenerationScopeTests(GeminiOfflineTestCase):
    def test_prompt_preserves_source_conditions_and_forbids_generalization(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": DEVELOPER_KEY}, clear=True), mocked_gemini() as sdk:
            seo.generate("合成本文", [])
            prompt = sdk.client.models.generate_content.call_args.kwargs["config"].system_instruction
            for requirement in ("公式事実に矛盾", "一般化は禁止", "対象プランの英字正式名", "FreeやEnterpriseへ拡張しない"):
                self.assertIn(requirement, prompt)
        self.assert_private_values_hidden()

    def test_scope_failure_gets_one_safe_repair(self):
        bad = generated_fixture()
        bad["points"][0] = "全プランで同じ機能を利用できます。"
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": DEVELOPER_KEY}, clear=True), mocked_gemini(
                [response(bad), response()]) as sdk:
            self.assertEqual(seo.generate("合成本文", []), generated_fixture())
            prompt = sdk.client.models.generate_content.call_args.kwargs["contents"]
            self.assertEqual(repair_feedback(sdk.client.models.generate_content.call_args)["reason"], "UNSCOPED_GENERALIZATION")
            self.assertIn("対象プラン名を明記", prompt)
            self.assertEqual(sdk.client.models.generate_content.call_count, 2)
        self.assert_private_values_hidden()

    def test_missing_scope_points_to_the_exact_answer_without_echoing_output(self):
        bad = generated_fixture()
        bad["faqs"][1]["answer"] = "DRMは月額99ドルの追加料金です。" + RAW_BODY
        bad["json_ld"] = seo.faq_schema(bad["faqs"])
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": DEVELOPER_KEY}, clear=True), mocked_gemini(
                [response(bad), response()]) as sdk:
            self.assertEqual(seo.generate("合成本文", []), generated_fixture())
            prompt = sdk.client.models.generate_content.call_args.kwargs["config"].system_instruction
            self.assertEqual(repair_feedback(sdk.client.models.generate_content.call_args)["field"], "faqs[1].answer")
            self.assertIn("field=faqs[1].answer", self.stdout.getvalue())
            self.assertNotIn(RAW_BODY, prompt)
        self.assert_private_values_hidden()

    def test_missing_scope_fails_closed_after_repair_without_raw_content(self):
        bad = generated_fixture()
        bad["points"][0] = "DRMは月額99ドルです。" + RAW_BODY
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": DEVELOPER_KEY}, clear=True), mocked_gemini(
                [response(bad), response(bad), response(bad)]) as sdk:
            with self.assertRaises(seo.OptimizerError) as raised:
                seo.generate("合成本文", [])
            self.assertIn("reason=MISSING_PLAN_SCOPE", str(raised.exception))
            self.assertEqual(sdk.client.models.generate_content.call_count, 3)
            self.assert_private_values_hidden(str(raised.exception))
