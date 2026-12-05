"""Preserve the two-stage promotion disclosure in all real HTML marker states.

Offline only: no APIs, credentials, tracked-file writes, or browser operations.
"""
from pathlib import Path
import unittest

from bs4 import BeautifulSoup
from test_seo_aio_optimizer import (
    ACTUAL_ROUTES, REPO_ROOT, assert_html_update, generated_fixture,
    html_update_cases, seo,
)

SHORT = "※当サイトはプロモーションを含みます"
LONG = (
    "当サイトはGumlet公式パートナーとして正規の紹介リンク（アフィリエイト広告）を含んでおり、"
    "本ページ経由の紹介20%OFF特典をご案内しています。対象・期間・適用は購入画面でご確認ください。"
)


class PromotionPreservationTests(unittest.TestCase):
    def assert_disclosures(self, source):
        soup = BeautifulSoup(source, "html.parser")
        compact = soup.select(".promotion-disclosure-compact")
        detailed = soup.select(".promotion-disclosure-footer")
        self.assertEqual(len(compact), 1)
        self.assertEqual(len(detailed), 1)
        self.assertEqual(source.count(SHORT), 1)
        self.assertEqual(source.count(LONG), 1)
        self.assertEqual(compact[0].get_text(strip=True), SHORT)
        self.assertEqual(detailed[0].find("span").get_text(), LONG)
        self.assertIs(soup.select_one("header.site-header").find_next_sibling(), compact[0])
        self.assertIs(detailed[0].find_next_sibling(), soup.select_one("footer.site-footer"))
        self.assertLess(source.index(SHORT), source.index("<main"))
        self.assertGreater(source.index(LONG), source.index("</main>"))
        self.assertLess(source.index(LONG), source.index("<footer"))
        self.assertNotIn(LONG, compact[0].get_text())

    def test_latest_real_pages_have_compact_top_and_exact_footer_disclosure(self):
        self.assertEqual(len(ACTUAL_ROUTES), 13)
        for path in ACTUAL_ROUTES.values():
            with self.subTest(file=path):
                self.assert_disclosures((REPO_ROOT / path).read_text(encoding="utf-8"))

    def test_generation_preserves_disclosures_and_all_existing_assets_in_every_marker_state(self):
        data = seo.validate_generation(generated_fixture())
        for path in ACTUAL_ROUTES.values():
            original = (REPO_ROOT / path).read_text(encoding="utf-8")
            for mode, source in html_update_cases(original, data):
                with self.subTest(file=path, marker_state=mode):
                    updated = seo.update_source(source, data)
                    assert_html_update(self, source, updated, data)
                    self.assert_disclosures(updated)
                    # Exact elements are retained, including their classes/spacing.
                    before = BeautifulSoup(source, "html.parser")
                    after = BeautifulSoup(updated, "html.parser")
                    for selector in (".promotion-disclosure-compact", ".promotion-disclosure-footer"):
                        self.assertEqual(str(before.select_one(selector)), str(after.select_one(selector)))


if __name__ == "__main__":
    unittest.main()
