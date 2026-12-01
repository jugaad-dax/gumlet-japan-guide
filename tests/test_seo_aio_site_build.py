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
                    updated = optimizer.update_source(original, data)
                    self.assertEqual(optimizer.strip_generated(updated), original)
                    optimizer.write_source(source, updated)
                    (copy / "sitemap.xml").write_text(optimizer.update_sitemap(sitemap, path, optimizer.today_jst().isoformat()))
                    for check in ("scripts/check.mjs", "scripts/check-cro.mjs"):
                        result = subprocess.run(["node", check], cwd=copy, capture_output=True, text=True)
                        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    optimizer.write_source(source, original)
                    (copy / "sitemap.xml").write_text(sitemap)


if __name__ == "__main__":
    unittest.main()
