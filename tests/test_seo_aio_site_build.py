"""Offline integration checks against the real site's 13 routes.

The text below is a test fixture, not a proposal generated from analytics.
Only temporary copies are edited. No credentials or network calls.
"""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from scripts import seo_aio_optimizer as optimizer
from test_seo_aio_optimizer import assert_html_update, html_update_cases

ROOT = Path(__file__).resolve().parents[1]


class SiteCompatibility(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is required for existing site checks")
    def test_each_page_addition_keeps_existing_site_checks_passing(self):
        faqs = [{"question": f"テスト専用の追加確認事項その{i}は何ですか？",
                 "answer": "この文章はオフライン検証専用の固定テストデータであり、公開用の改善案ではありません。"} for i in range(1, 4)]
        data = {"definition": "既存の動画配信ガイドの本文を維持し、追加の要点と質問を安全に表示するための検証用文章です。",
                "points": ["既存本文はそのまま維持します。", "専用マーカー内だけを更新します。", "動画と紹介リンクを変更しません。"],
                "faqs": faqs, "json_ld": optimizer.faq_schema(faqs)}
        optimizer.validate_generation(data)
        sitemap = (ROOT / "sitemap.xml").read_text()
        import xml.etree.ElementTree as ET
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        urls = [e.text for e in ET.fromstring(sitemap).findall("s:url/s:loc", ns)]
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "repo"
            shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".git", "dist", "node_modules", "__pycache__"))
            for url in urls:
                with self.subTest(url=url):
                    path = optimizer.normalize_path(url)
                    source = optimizer.source_file(copy, path)
                    original = optimizer.read_source(source)
                    for state, initial in html_update_cases(original, data):
                        with self.subTest(state=state):
                            if state != "repository_state":
                                for marker in (optimizer.START, optimizer.END, optimizer.SCHEMA_START, optimizer.SCHEMA_END):
                                    self.assertEqual(initial.count(marker), int(state == "with_generated"))
                            updated = optimizer.update_source(initial, data)
                            if state == "with_generated":
                                self.assertNotEqual(updated, initial)
                                self.assertNotEqual(optimizer.BLOCK.search(updated)[0], optimizer.BLOCK.search(initial)[0])
                                self.assertNotEqual(optimizer.SCHEMA_BLOCK.search(updated)[0], optimizer.SCHEMA_BLOCK.search(initial)[0])
                            assert_html_update(self, initial, updated, data)
                            self.assertEqual(optimizer.update_source(updated, data), updated)
                            try:
                                optimizer.write_source(source, updated)
                                (copy / "sitemap.xml").write_text(optimizer.update_sitemap(sitemap, path, optimizer.today_jst().isoformat()))
                                for check in ("scripts/check.mjs", "scripts/check-cro.mjs"):
                                    result = subprocess.run(["node", check], cwd=copy, capture_output=True, text=True)
                                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                            finally:
                                optimizer.write_source(source, original)
                                (copy / "sitemap.xml").write_text(sitemap)


if __name__ == "__main__":
    unittest.main()
