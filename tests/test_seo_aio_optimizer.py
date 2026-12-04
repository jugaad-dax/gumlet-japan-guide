"""Offline regression tests for the additive GSC/GA4/Gemini optimizer.

Run from the repository root with:
    python3 -m unittest discover -s tests -p 'test_seo_aio_optimizer.py' -v

All analytics and generated content below are synthetic. Run-level tests operate
on TemporaryDirectory copies of the complete repository, never on live pages.
Google SDK imports and clients are stubbed, so credentials/Google dependencies
and network access are not required. BeautifulSoup is the runtime dependency
also used by the optimizer itself.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager, redirect_stdout
from copy import deepcopy
from datetime import date, timedelta
import html
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import socket
import sys
import tempfile
import types
import unittest
from unittest import mock
import xml.etree.ElementTree as ET


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "seo_aio_optimizer.py"
_SPEC = importlib.util.spec_from_file_location("seo_aio_optimizer_under_test", SCRIPT_PATH)
seo = importlib.util.module_from_spec(_SPEC)
# Do not create/change production __pycache__ just by running this test file.
_old_dont_write_bytecode = sys.dont_write_bytecode
try:
    sys.dont_write_bytecode = True
    _SPEC.loader.exec_module(seo)
finally:
    sys.dont_write_bytecode = _old_dont_write_bytecode


ACTUAL_ROUTES = {
    "/": "index.html",
    "/vimeo-alternative": "vimeo-alternative/index.html",
    "/pricing": "pricing/index.html",
    "/guide": "guide/index.html",
    "/guide/embed": "guide/embed/index.html",
    "/guide/paid-plan": "guide/paid-plan/index.html",
    "/guide/vimeo-migration": "guide/vimeo-migration/index.html",
    "/articles/vimeo-bandwidth-overage-guide": "articles/vimeo-bandwidth-overage-guide.html",
    "/articles/vimeo-domain-restriction-security": "articles/vimeo-domain-restriction-security.html",
    "/articles/vimeo-to-gumlet-migration-guide": "articles/vimeo-to-gumlet-migration-guide.html",
    "/articles/wordpress-video-speed-optimization": "articles/wordpress-video-speed-optimization.html",
    "/articles/gumlet-vs-cloudflare-stream-aws-comparison": "articles/gumlet-vs-cloudflare-stream-aws-comparison.html",
    "/articles/online-course-video-drm-protection": "articles/online-course-video-drm-protection.html",
}


def generated_fixture():
    """Synthetic, valid 40--60-character definition and exactly three FAQs."""
    faqs = [
        {"question": "自動テスト専用の確認項目一は何ですか？", "answer": "これは自動テスト専用の回答です。本文の説明と設定条件を確認してください。"},
        {"question": "自動テスト専用の確認項目二は何ですか？", "answer": "これは自動テスト専用の回答です。公開条件は既存の案内に沿って確認してください。"},
        {"question": "自動テスト専用の確認項目三は何ですか？", "answer": "これは自動テスト専用の回答です。不明な情報は公式の案内で確認してください。"},
    ]
    return {
        "definition": "動画配信では埋め込み方法と公開条件を先に確認し、既存ページの説明に沿って設定項目を整理します。",
        "points": ["既存ページの説明を確認する", "公開条件と埋め込み設定を確認する", "不明な仕様は公式の案内で確認する"],
        "faqs": faqs,
        # Deliberately construct independently of seo.faq_schema.
        "json_ld": {
            "@context": "https://schema.org", "@type": "FAQPage",
            "mainEntity": [
                {"@type": "Question", "name": faq["question"],
                 "acceptedAnswer": {"@type": "Answer", "text": faq["answer"]}}
                for faq in faqs
            ],
        },
    }


def html_fixture(canonical="https://site-speedup.com/test/"):
    return (
        '<!doctype html>\n<html lang="ja"><head>\n'
        f'<link rel="canonical" href="{canonical}">\n'
        '<script type="application/ld+json">{"@context":"https://schema.org","@type":"Article","name":"既存"}</script>\n'
        '<style>.existing { color: red; }</style>\n</head>\n<body><main>\n'
        '<h1>既存の動画ガイド</h1><p>既存本文を変更しません。</p>\n'
        '<a href="https://example.invalid/?affiliate=keep&amp;x=1" rel="sponsored">既存の紹介リンク</a>\n'
        '<iframe src="https://example.invalid/player/123" allow="autoplay; fullscreen"></iframe>\n'
        '</main>\n<footer>既存フッター</footer></body></html>\n'
    )


def gsc_row(path="/test", impressions=100, clicks=1, position=8, query=None):
    keys = [path] if query is None else [path, query]
    return {"keys": keys, "impressions": impressions, "clicks": clicks, "position": position}


def metric_page(**updates):
    page = {"path": "/test", "impressions": 100.0, "clicks": 2.0,
            "position": 8.0, "ctr": 0.02, "pv": 0.0,
            "engagement_seconds": 0.0, "sessions": 0.0, "average_engagement": None}
    page.update(updates)
    return page


def snapshot(root):
    """Snapshot every copied repository file as bytes, not only tracked pages."""
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in root.rglob("*") if p.is_file() and not p.is_symlink()}


def outside_markers_bytes(value):
    # Independent removal verifies the production helper does not hide changes.
    for start, end in ((seo.START, seo.END), (seo.SCHEMA_START, seo.SCHEMA_END)):
        expression = re.escape(start.encode()) + rb"[\s\S]*?" + re.escape(end.encode())
        value = re.sub(expression, b"", value)
    return value


def html_update_cases(original, data):
    """Exercise insertion, replacement of different content, and live markers."""
    clean = seo.strip_generated(original)
    previous = deepcopy(data)
    previous["points"][0] = "前回の自動生成内容を新しい要点に置き換える"
    previous["faqs"][0]["question"] = "前回の自動テスト専用の確認事項は何ですか？"
    previous["json_ld"]["mainEntity"][0]["name"] = previous["faqs"][0]["question"]
    marked = seo.update_source(clean, seo.validate_generation(previous))
    # Keep the repository's actual generated text/marker positions covered too.
    return (("without_generated", clean), ("with_generated", marked),
            ("repository_state", original))


def assert_html_update(test, original, updated, data):
    """Assert byte protection independently, plus rendered/schema consistency."""
    from bs4 import BeautifulSoup

    clean = seo.strip_generated(original)
    original_outside = outside_markers_bytes(original.encode("utf-8"))
    test.assertEqual(original_outside, clean.encode("utf-8"))
    test.assertEqual(outside_markers_bytes(updated.encode("utf-8")), original_outside)
    test.assertEqual(seo.strip_generated(updated).encode("utf-8"),
                     seo.strip_generated(original).encode("utf-8"))
    for marker in (seo.START, seo.END, seo.SCHEMA_START, seo.SCHEMA_END):
        test.assertEqual(updated.count(marker), 1)
    test.assertEqual(len(seo.BLOCK.findall(updated)), 1)
    test.assertEqual(len(seo.SCHEMA_BLOCK.findall(updated)), 1)
    test.assertEqual(seo.update_source(updated, data), updated)

    old_scripts = list(seo.LD.finditer(clean))
    for script in old_scripts:
        test.assertIn(script[0], updated)
    scripts = list(seo.LD.finditer(updated))
    test.assertEqual(len(scripts), len(old_scripts) + 1)
    for script in scripts:
        json.loads(script[1])
    for pattern in (r"<a\b[^>]*>[\s\S]*?</a\s*>",
                    r"<iframe\b[\s\S]*?</iframe\s*>"):
        fragments = re.findall(pattern, clean, flags=re.I)
        test.assertEqual(re.findall(pattern, updated, flags=re.I), fragments)

    schema_scripts = list(seo.LD.finditer(seo.SCHEMA_BLOCK.search(updated)[0]))
    test.assertEqual(len(schema_scripts), 1)
    generated_ld = json.loads(schema_scripts[0][1])
    test.assertEqual({key: value for key, value in generated_ld.items() if key != "@id"},
                     data["json_ld"])
    test.assertEqual(len(generated_ld["mainEntity"]), 3)

    soup = BeautifulSoup(updated, "html.parser")
    for tag in ("html", "head", "body", "main"):
        # Count raw tags too: parser repair must not hide duplicate structure.
        test.assertEqual(len(re.findall(rf"<{tag}\b[^>]*>", updated, flags=re.I)), 1)
        test.assertEqual(len(re.findall(rf"</{tag}\s*>", updated, flags=re.I)), 1)
        test.assertEqual(len(soup.find_all(tag)), 1)
    test.assertIs(soup.head.parent, soup.html)
    test.assertIs(soup.body.parent, soup.html)
    test.assertIs(soup.main.find_parent("body"), soup.body)
    titles = soup.select("h2.seo-aio-auto-title")
    test.assertEqual(len(titles), 1)
    section = titles[0].find_parent("section")
    test.assertIsNotNone(section)
    test.assertIs(section.find_parent("main"), soup.main)
    block = BeautifulSoup(seo.BLOCK.search(updated)[0], "html.parser")
    test.assertEqual(len(block.find_all("section")), 1)
    test.assertEqual(str(section), str(block.section))
    test.assertEqual(section.select_one(".container > p").get_text(), data["definition"])
    test.assertEqual([item.get_text() for item in section.select("ul.check-list > li")],
                     data["points"])
    visible_faqs = [{"question": item.summary.get_text(), "answer": item.p.get_text()}
                    for item in section.select(".faq-list > details")]
    test.assertEqual(visible_faqs, data["faqs"])
    test.assertEqual(visible_faqs, [
        {"question": item["name"], "answer": item["acceptedAnswer"]["text"]}
        for item in generated_ld["mainEntity"]])


class OfflineTestCase(unittest.TestCase):
    def setUp(self):
        # A mistaken unmocked SDK/request must fail rather than contact a host.
        self._network = mock.patch.object(socket.socket, "connect", side_effect=AssertionError("Network forbidden in unit tests"))
        self._network.start()
        self.addCleanup(self._network.stop)


class DateAndPathTests(OfflineTestCase):
    def test_date_window_includes_28_days_and_ends_three_days_before_today(self):
        for today in (date(2026, 12, 1), date(2024, 3, 1), date(2026, 1, 2)):
            with self.subTest(today=today):
                start, end = map(date.fromisoformat, seo.date_window(today))
                self.assertEqual(end, today - timedelta(days=3))
                self.assertEqual((end - start).days + 1, 28)
        self.assertEqual(seo.date_window(date(2026, 12, 1)), ("2026-11-01", "2026-11-28"))

    def test_normalize_root_queries_fragments_and_trailing_slash(self):
        cases = {"": "/", "/": "/", "/?q=1#fragment": "/",
                 "https://site-speedup.com": "/", "https://site-speedup.com/?utm=x": "/",
                 "/guide/embed/?utm=x#video": "/guide/embed",
                 "https://site-speedup.com/guide/embed/?utm=x": "/guide/embed",
                 "/Some-Page/": "/Some-Page", "/記事/": "/記事"}
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(seo.normalize_path(value), expected)

    def test_normalize_rejects_foreign_hosts(self):
        for value in ("https://evil.invalid/test", "//evil.invalid/test",
                      "https://site-speedup.com.evil.invalid/test", "https://site-speedup.com@evil.invalid/test"):
            with self.subTest(value=value), self.assertRaises(seo.OptimizerError):
                seo.normalize_path(value)

    def test_normalize_rejects_unsafe_paths_and_encoded_traversal(self):
        for value in ("relative/path", "/../secret", "/a/./b", "/a/../../b", "/%2e%2e/secret",
                      "/a/%2E/b", "/a%2f..%2fb", "/a\\..\\b", "/a/%00/b", "/a/%0a/b"):
            with self.subTest(value=value), self.assertRaises(seo.OptimizerError):
                seo.normalize_path(value)


class GscConfigurationTests(OfflineTestCase):
    def test_accepts_registered_property_identifier_shapes_without_changing_them(self):
        for value in ("sc-domain:site-speedup.com", "https://site-speedup.com/", "http://site-speedup.com/",
                      "https://site-speedup.com/guide/"):
            with self.subTest(value=value):
                self.assertEqual(seo.gsc_property("  " + value + "\n"), value)

    def test_rejects_malformed_or_foreign_properties_without_echoing_them(self):
        for value in ("site-speedup.com", "https://site-speedup.com", "sc-domain:https://site-speedup.com/",
                      "https://foreign.invalid/private-token", "https://site-speedup.com/?key=private-token",
                      "https://user:private-token@site-speedup.com/", "https://site-speedup.com/ private-token"):
            with self.subTest(value=value), self.assertRaises(seo.OptimizerError) as raised:
                seo.gsc_property(value)
            self.assertNotIn("private-token", str(raised.exception))
            self.assertIn("GSC_SITE_URL", str(raised.exception))

    def test_error_diagnostic_only_emits_allowlisted_status_reason_and_field(self):
        exc = RuntimeError("private-token")
        exc.resp = types.SimpleNamespace(status=400)
        exc.content = json.dumps({"error": {"message": "Invalid siteUrl private-token",
                                             "errors": [{"reason": "invalidParameter"}, {"reason": "private-token"}]}}).encode()
        message = seo.gsc_error(exc)
        self.assertIn("status=400", message)
        self.assertIn("invalidParameter", message)
        self.assertIn("field=siteUrl", message)
        self.assertNotIn("private-token", message)

    def test_malformed_and_oversized_error_bodies_never_leak(self):
        for content in (b"private-token", b"private-token" * 10000, b"[]", b'{"error":null}',
                        b'{"error":{"errors":[{"reason":[]}]}}'):
            exc = RuntimeError("private-token")
            exc.resp = types.SimpleNamespace(status="private-token")
            exc.content = content
            message = seo.gsc_error(exc)
            self.assertIn("status=unknown", message)
            self.assertNotIn("private-token", message)

    def test_collect_wraps_api_failure_without_reprinting_raw_details(self):
        service = mock.Mock()
        exc = RuntimeError("private-token")
        exc.resp = types.SimpleNamespace(status=403)
        service.searchanalytics.return_value.query.return_value.execute.side_effect = exc
        with self.assertRaises(seo.OptimizerError) as raised:
            seo.collect_gsc(service, "https://site-speedup.com/", "2026-11-01", "2026-11-28", ["page"])
        self.assertIn("status=403", str(raised.exception))
        self.assertNotIn("private-token", str(raised.exception))


class SourceFileTests(OfflineTestCase):
    def setUp(self):
        super().setUp()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "repo"
        self.root.mkdir()

    def put(self, relative, content="<html></html>"):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_maps_root_directory_index_and_clean_html(self):
        cases = [("/", "index.html"), ("/guide/embed/?q=1", "guide/embed/index.html"),
                 ("/articles/example", "articles/example.html"), ("/explicit.html", "explicit.html")]
        for route, relative in cases:
            with self.subTest(route=route):
                expected = self.put(relative)
                self.assertEqual(seo.source_file(self.root, route), expected)

    def test_ambiguous_html_routes_fail_closed(self):
        self.put("test/index.html")
        self.put("test.html")
        with self.assertRaises(seo.OptimizerError):
            seo.source_file(self.root, "/test")

    def test_missing_route_does_not_guess_filename(self):
        self.put("unrelated.html")
        self.assertIsNone(seo.source_file(self.root, "/missing"))

    def test_forbidden_build_tooling_paths_are_not_editable(self):
        for folder in (".git", ".github", "dist", "node_modules", "scripts", "tests", "docs", "components"):
            with self.subTest(folder=folder):
                self.put(f"{folder}/private.html")
                self.assertIsNone(seo.source_file(self.root, f"/{folder}/private"))

    def test_traversal_is_rejected_and_double_encoding_not_mapped(self):
        for route in ("/../outside", "/%2e%2e/outside", "/foo/%2e%2e/outside"):
            with self.subTest(route=route), self.assertRaises(seo.OptimizerError):
                seo.source_file(self.root, route)
        self.assertIsNone(seo.source_file(self.root, "/%252e%252e/outside"))
        self.assertIsNone(seo.source_file(self.root, "/foo%5c..%5coutside"))

    def test_final_symlink_and_symlink_escape_are_not_editable(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "index.html").write_text("external", encoding="utf-8")
        (self.root / "linked.html").symlink_to(outside / "index.html")
        (self.root / "outside-dir").symlink_to(outside, target_is_directory=True)
        self.assertIsNone(seo.source_file(self.root, "/linked"))
        self.assertIsNone(seo.source_file(self.root, "/outside-dir"))
        inside = self.put("inside.html")
        (self.root / "alias.html").symlink_to(inside)
        self.assertIsNone(seo.source_file(self.root, "/alias"))

    def test_canonical_mismatch_is_not_editable(self):
        self.put("test.html", '<link rel="canonical" href="https://site-speedup.com/other/">')
        self.assertIsNone(seo.source_file(self.root, "/test"))

    def test_canonical_query_and_trailing_slash_match(self):
        expected = self.put("test.html", '<link rel="canonical" href="https://site-speedup.com/test/?x=1&amp;y=2">')
        self.assertEqual(seo.source_file(self.root, "/test"), expected)

    def test_markdown_requires_explicit_matching_permalink(self):
        self.put("content/guessed.md", "---\ntitle: test\n---\nbody")
        self.assertIsNone(seo.source_file(self.root, "/guessed"))
        expected = self.put("src/content/different-name.md", "---\npermalink: /published/\n---\nbody")
        self.assertEqual(seo.source_file(self.root, "/published"), expected)

    def test_duplicate_markdown_permalinks_fail_closed(self):
        for name in ("one", "two"):
            self.put(f"content/{name}.md", "---\npermalink: /duplicate/\n---\nbody")
        with self.assertRaises(seo.OptimizerError):
            seo.source_file(self.root, "/duplicate")


class MetricsAndSelectionTests(OfflineTestCase):
    def test_join_normalizes_urls_and_weights_position_and_ctr(self):
        gsc = [gsc_row("https://site-speedup.com/test/?utm=a", 100, 1, 4),
               gsc_row("/test", 300, 9, 12), gsc_row("/zero", 0, 0, 99),
               gsc_row("https://foreign.invalid/test", 99999, 99999, 1)]
        ga = [{"path": "/test/?x=1", "pv": 10, "engagement_seconds": 180, "sessions": 3},
              {"path": "/test", "pv": 30, "engagement_seconds": 120, "sessions": 7},
              {"path": "/ga-only", "pv": 999, "engagement_seconds": 999, "sessions": 99},
              {"path": "https://foreign.invalid/test", "pv": 999, "engagement_seconds": 999, "sessions": 99}]
        joined = {row["path"]: row for row in seo.join_metrics(gsc, ga)}
        self.assertEqual(set(joined), {"/test", "/zero"})
        page = joined["/test"]
        self.assertEqual(page["impressions"], 400)
        self.assertEqual(page["clicks"], 10)
        self.assertAlmostEqual(page["position"], 10)
        self.assertAlmostEqual(page["ctr"], 0.025)
        self.assertEqual(page["pv"], 40)
        self.assertEqual(page["sessions"], 10)
        self.assertEqual(page["engagement_seconds"], 300)
        self.assertAlmostEqual(page["average_engagement"], 30)
        self.assertNotIn("position_total", page)
        self.assertEqual(joined["/zero"]["position"], 0)
        self.assertEqual(joined["/zero"]["ctr"], 0)

    def test_missing_ga_and_zero_sessions_are_unknown_not_zero_engagement(self):
        for ga in ([], [{"path": "/test", "pv": 20, "engagement_seconds": 500, "sessions": 0}]):
            with self.subTest(ga=ga):
                page = seo.join_metrics([gsc_row()], ga)[0]
                self.assertIsNone(page["average_engagement"])
                baseline = metric_page(ctr=0.01)
                self.assertEqual(seo.opportunity_score(page), seo.opportunity_score(baseline))

    def test_ga_average_uses_sessions_not_pageviews(self):
        page = seo.join_metrics([gsc_row()], [
            {"path": "/test", "pv": 1000, "engagement_seconds": 200, "sessions": 4}])[0]
        self.assertEqual(page["average_engagement"], 50)

    def test_impression_threshold_49_vs_50(self):
        self.assertEqual(seo.opportunity_score(metric_page(impressions=49)), 0)
        self.assertGreater(seo.opportunity_score(metric_page(impressions=50)), 0)

    def test_rank_bonus_has_inclusive_4_to_15_boundaries(self):
        base = seo.opportunity_score(metric_page(position=3.999))
        for position in (4, 8, 15):
            with self.subTest(position=position):
                self.assertAlmostEqual(seo.opportunity_score(metric_page(position=position)), round(math.log1p(100) * 3, 6))
        self.assertEqual(base, seo.opportunity_score(metric_page(position=15.001)))
        self.assertGreater(seo.opportunity_score(metric_page(position=4)), base)

    def test_ctr_bonus_is_only_below_point_zero_two(self):
        at = seo.opportunity_score(metric_page(ctr=0.02))
        self.assertGreater(seo.opportunity_score(metric_page(ctr=0.019999)), at)
        self.assertEqual(seo.opportunity_score(metric_page(ctr=0.020001)), at)
        self.assertEqual(seo.opportunity_score(metric_page(ctr=1)), at)
        self.assertAlmostEqual(seo.opportunity_score(metric_page(ctr=0)), round(math.log1p(100) * 5, 6))

    def test_engagement_bonus_requires_pv_at_least_10_and_average_below_45(self):
        baseline = seo.opportunity_score(metric_page())
        self.assertEqual(seo.opportunity_score(metric_page(pv=9, average_engagement=0)), baseline)
        self.assertGreater(seo.opportunity_score(metric_page(pv=10, average_engagement=44.99)), baseline)
        for avg in (45, 45.01, 100):
            with self.subTest(avg=avg):
                self.assertEqual(seo.opportunity_score(metric_page(pv=10, average_engagement=avg)), baseline)
        self.assertEqual(seo.opportunity_score(metric_page(pv=100, average_engagement=None)), baseline)
        self.assertAlmostEqual(seo.opportunity_score(metric_page(pv=10, average_engagement=0)), round(math.log1p(100) * 4.5, 6))

    def test_select_page_filters_threshold_and_unmapped_routes_and_tiebreaks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("a", "b", "low"):
                (root / f"{name}.html").write_text("<html></html>", encoding="utf-8")
            pages = [metric_page(path="/low", impressions=49, ctr=0),
                     metric_page(path="/missing", impressions=100000, ctr=0),
                     metric_page(path="/b"), metric_page(path="/a")]
            selected = seo.select_page(root, pages)
            self.assertEqual(selected["path"], "/a")
            self.assertEqual(selected["source"], root / "a.html")
            self.assertIn("score", selected)
            self.assertIsNone(seo.select_page(root, [metric_page(path="/low", impressions=49)]))

    def test_top_five_queries_are_ordered_by_impressions_not_clicks(self):
        rows = [gsc_row("/test", 1000 - n * 100, n, 4 + n, query=f"query-{n}") for n in range(7)]
        rows.append(gsc_row("/test/", 50, 45, 14, query="query-0"))
        rows.append(gsc_row("/other", 999999, 999999, 1, query="foreign-page"))
        rows.append(gsc_row("https://foreign.invalid/test", 999999, 999999, 1, query="foreign-host"))
        rows.reverse()
        top = seo.top_queries(rows, "/test")
        self.assertEqual([q["query"] for q in top], [f"query-{n}" for n in range(5)])
        self.assertEqual(top[0]["impressions"], 1050)
        self.assertEqual(top[0]["clicks"], 45)
        self.assertAlmostEqual(top[0]["ctr"], 45 / 1050)
        self.assertAlmostEqual(top[0]["position"], (1000 * 4 + 50 * 14) / 1050)

    def test_query_tie_breaks_deterministically_by_name(self):
        rows = [gsc_row(query="z"), gsc_row(query="a")]
        self.assertEqual([q["query"] for q in seo.top_queries(rows, "/test")], ["a", "z"])


class GenerationValidationTests(OfflineTestCase):
    def test_valid_fixture_definition_and_three_faq_schema(self):
        data = generated_fixture()
        self.assertTrue(40 <= len(data["definition"]) <= 60)
        self.assertEqual(len(data["faqs"]), 3)
        self.assertEqual(data["json_ld"], seo.faq_schema(data["faqs"]))
        self.assertEqual(seo.validate_generation(data), data)
        self.assertEqual(json.loads(json.dumps(data, ensure_ascii=False)), data)

    def test_definition_length_boundaries(self):
        for length in (39, 40, 60, 61):
            with self.subTest(length=length):
                data = generated_fixture()
                data["definition"] = "定" * length
                if length in (40, 60):
                    self.assertEqual(seo.validate_generation(data), data)
                else:
                    with self.assertRaises(seo.OptimizerError):
                        seo.validate_generation(data)

    def test_requires_exact_keys_and_three_to_five_points_and_faqs(self):
        malformed = []
        data = generated_fixture(); data["unexpected"] = "x"; malformed.append(data)
        data = generated_fixture(); del data["json_ld"]; malformed.append(data)
        for field in ("points", "faqs"):
            for count in (0, 2, 6):
                data = generated_fixture()
                data[field] = data[field][:count] if count < 3 else data[field] * 2
                malformed.append(data)
        for index, data in enumerate(malformed):
            with self.subTest(index=index), self.assertRaises(seo.OptimizerError):
                seo.validate_generation(data)

    def test_rejects_raw_html_urls_code_controls_and_surrounding_whitespace(self):
        for value in ("<script>alert(1)</script>", "https://example.invalid/", "www.example.invalid",
                      "```javascript", "bad\x00control", " leading space", "trailing space "):
            with self.subTest(value=value):
                data = generated_fixture()
                data["points"][0] = value
                with self.assertRaises(seo.OptimizerError):
                    seo.validate_generation(data)

    def test_rejects_html_entity_escaped_xss(self):
        # Encoded markup must not bypass the plain-text contract.
        for value in ("&lt;script&gt;alert(1)&lt;/script&gt;", "&#60;img src=x onerror=alert(1)&#62;",
                      "&#x3c;svg onload=alert(1)&#x3e;"):
            with self.subTest(value=value):
                data = generated_fixture()
                data["points"][0] = value
                with self.assertRaises(seo.OptimizerError):
                    seo.validate_generation(data)

    def test_schema_must_match_visible_faq_exactly(self):
        for change in ("question", "answer", "type", "context", "extra"):
            with self.subTest(change=change):
                data = generated_fixture()
                if change == "question": data["json_ld"]["mainEntity"][0]["name"] = "一致しない質問ですか？"
                elif change == "answer": data["json_ld"]["mainEntity"][0]["acceptedAnswer"]["text"] = "一致しない回答です。"
                elif change == "type": data["json_ld"]["@type"] = "Article"
                elif change == "context": data["json_ld"]["@context"] = "http://schema.org"
                else: data["json_ld"]["unexpected"] = True
                with self.assertRaises(seo.OptimizerError):
                    seo.validate_generation(data)

    def test_duplicate_generated_questions_are_rejected(self):
        data = generated_fixture()
        data["faqs"][1] = deepcopy(data["faqs"][0])
        data["json_ld"] = seo.faq_schema(data["faqs"])
        with self.assertRaises(seo.OptimizerError):
            seo.validate_generation(data)


class SourceUpdateTests(OfflineTestCase):
    def test_insert_replace_and_idempotency_preserve_outside_bytes(self):
        original = html_fixture()
        data = seo.validate_generation(generated_fixture())
        first = seo.update_source(original, data)
        second = seo.update_source(first, data)
        self.assertEqual(first, second)
        changed_data = deepcopy(data)
        changed_data["points"][0] = "変更後も既存ページの説明を確認する"
        replaced = seo.update_source(first, changed_data)
        self.assertNotEqual(replaced, first)
        for updated in (first, second, replaced):
            self.assertEqual(outside_markers_bytes(updated.encode()), original.encode())
            self.assertEqual(seo.strip_generated(updated), original)
            for marker in (seo.START, seo.END, seo.SCHEMA_START, seo.SCHEMA_END):
                self.assertEqual(updated.count(marker), 1)
        self.assertIn("変更後も既存ページ", replaced)
        self.assertNotIn("<li>既存ページの説明を確認する</li>", replaced)

    def test_markdown_insertion_and_replacement_preserve_outside_bytes(self):
        source = "---\npermalink: /test/\n---\n# 本文\n既存リンク [紹介](https://example.invalid/)\n"
        first = seo.update_source(source, generated_fixture(), ".md")
        self.assertEqual(outside_markers_bytes(first.encode()), source.encode())
        self.assertEqual(seo.update_source(first, generated_fixture(), ".md"), first)

    def test_mismatched_reversed_and_duplicate_markers_fail_closed(self):
        cases = [seo.START, seo.END, seo.SCHEMA_START, seo.SCHEMA_END,
                 seo.END + seo.START, seo.SCHEMA_END + seo.SCHEMA_START,
                 (seo.START + "old" + seo.END) * 2,
                 (seo.SCHEMA_START + "old" + seo.SCHEMA_END) * 2]
        for marker_text in cases:
            with self.subTest(marker_text=marker_text):
                source = html_fixture().replace("</main>", marker_text + "</main>")
                with self.assertRaises(seo.OptimizerError):
                    seo.update_source(source, generated_fixture())

    def test_missing_head_or_main_terminator_fails(self):
        for tag in ("</head>", "</main>"):
            with self.subTest(tag=tag), self.assertRaises(seo.OptimizerError):
                seo.update_source(html_fixture().replace(tag, ""), generated_fixture())

    def test_duplicate_existing_faq_rejected_in_direct_graph_and_array_schemas(self):
        data = generated_fixture()
        faq = {"@type": "FAQPage", "mainEntity": [deepcopy(data["json_ld"]["mainEntity"][0])]}
        for schema in (faq, {"@context": "https://schema.org", "@graph": [faq]}, [faq],
                       {"@type": ["WebPage", "FAQPage"], "mainEntity": faq["mainEntity"]}):
            with self.subTest(schema=schema):
                script = '<script type="application/ld+json">' + json.dumps(schema, ensure_ascii=False) + '</script>'
                source = html_fixture().replace("</head>", script + "</head>")
                with self.assertRaises(seo.OptimizerError):
                    seo.update_source(source, data)

    def test_rendering_escapes_quotes_ampersands_and_no_new_links_or_iframes(self):
        data = generated_fixture()
        data["points"][0] = '記号の "引用" と & の扱いを確認する'
        block = seo.render_block(seo.validate_generation(data))
        self.assertIn("&quot;引用&quot;", block)
        self.assertIn("&amp;", block)
        self.assertNotRegex(block, r"<(?:script|iframe|a)\b")

    def test_context_excludes_generated_scripts_styles_iframes_and_navigation(self):
        source = html_fixture().replace("</main>", "<nav>非本文ナビ</nav><footer>非本文フッター</footer></main>")
        updated = seo.update_source(source, generated_fixture())
        context = seo.context_text(updated)
        self.assertIn("既存の動画ガイド", context)
        for hidden in ("自動テスト専用", "非本文ナビ", "非本文フッター", "color: red", "application/ld+json", "autoplay"):
            self.assertNotIn(hidden, context)
        with self.assertRaises(seo.OptimizerError):
            seo.context_text("<main>" + "長" * 100001 + "</main>")


class ActualThirteenPageTests(OfflineTestCase):
    def test_all_13_real_routes_map_to_expected_source(self):
        self.assertEqual(len(ACTUAL_ROUTES), 13)
        sitemap = ET.fromstring((REPO_ROOT / "sitemap.xml").read_text(encoding="utf-8"))
        locations = sitemap.findall("{*}url/{*}loc")
        self.assertEqual({seo.normalize_path(loc.text) for loc in locations}, set(ACTUAL_ROUTES))
        for route, relative in ACTUAL_ROUTES.items():
            with self.subTest(route=route):
                self.assertEqual(seo.source_file(REPO_ROOT, route), REPO_ROOT / relative)

    def test_all_13_pages_preserve_every_original_byte_schema_link_and_iframe(self):
        data = seo.validate_generation(generated_fixture())
        seen_iframes = 0
        seen_links = 0
        for route, relative in ACTUAL_ROUTES.items():
            with self.subTest(route=route):
                original = (REPO_ROOT / relative).read_bytes().decode("utf-8")
                clean = seo.strip_generated(original)
                old_links = re.findall(r"<a\b[^>]*>[\s\S]*?</a\s*>", clean, flags=re.I)
                old_iframes = re.findall(r"<iframe\b[\s\S]*?</iframe\s*>", clean, flags=re.I)
                seen_links += len(old_links)
                seen_iframes += len(old_iframes)
                for state, source in html_update_cases(original, data):
                    with self.subTest(state=state):
                        if state != "repository_state":
                            for marker in (seo.START, seo.END, seo.SCHEMA_START, seo.SCHEMA_END):
                                self.assertEqual(source.count(marker), int(state == "with_generated"))
                        updated = seo.update_source(source, data)
                        if state == "with_generated":
                            self.assertNotEqual(updated, source)
                            self.assertNotEqual(seo.BLOCK.search(updated)[0], seo.BLOCK.search(source)[0])
                            self.assertNotEqual(seo.SCHEMA_BLOCK.search(updated)[0], seo.SCHEMA_BLOCK.search(source)[0])
                        assert_html_update(self, source, updated, data)
        self.assertGreater(seen_links, 100)
        self.assertGreater(seen_iframes, 0)


class SitemapTests(OfflineTestCase):
    def test_updates_only_target_lastmod_preserving_all_other_bytes(self):
        source = (REPO_ROOT / "sitemap.xml").read_text(encoding="utf-8")
        for route in ACTUAL_ROUTES:
            with self.subTest(route=route):
                before_blocks = re.findall(r"<url\b[^>]*>[\s\S]*?</url>", source)
                updated = seo.update_sitemap(source, route, "2026-12-01")
                after_blocks = re.findall(r"<url\b[^>]*>[\s\S]*?</url>", updated)
                self.assertEqual(len(before_blocks), len(after_blocks))
                changed = 0
                for before, after in zip(before_blocks, after_blocks):
                    loc = re.search(r"<loc>([^<]+)</loc>", before)[1]
                    if seo.normalize_path(html.unescape(loc)) == route:
                        self.assertEqual(after, re.sub(r"<lastmod>[^<]*</lastmod>", "<lastmod>2026-12-01</lastmod>", before))
                        changed += 1
                    else:
                        self.assertEqual(after.encode(), before.encode())
                self.assertEqual(changed, 1)
                # Independent reconstruction also checks whitespace/XML outside url blocks.
                expected = source
                for before, after in zip(before_blocks, after_blocks):
                    if before != after:
                        expected = expected.replace(before, after, 1)
                self.assertEqual(updated.encode(), expected.encode())
                ET.fromstring(updated)

    def test_adds_missing_lastmod_only_in_target(self):
        source = '<urlset>\n<url><loc>https://site-speedup.com/test/</loc><priority>1</priority></url>\n<url><loc>https://site-speedup.com/other/</loc></url>\n</urlset>'
        expected = source.replace("/test/</loc>", "/test/</loc><lastmod>2026-12-01</lastmod>")
        self.assertEqual(seo.update_sitemap(source, "/test", "2026-12-01"), expected)

    def test_missing_or_duplicate_target_fails(self):
        target = '<url><loc>https://site-speedup.com/test/</loc><lastmod>old</lastmod></url>'
        for source in ("<urlset></urlset>", "<urlset>" + target * 2 + "</urlset>",
                       '<urlset><url><loc>https://foreign.invalid/test/</loc></url></urlset>'):
            with self.subTest(source=source), self.assertRaises(seo.OptimizerError):
                seo.update_sitemap(source, "/test", "2026-12-01")

    def test_invalid_xml_fails_before_change(self):
        with self.assertRaises(ET.ParseError):
            seo.update_sitemap("<urlset><url>", "/test", "2026-12-01")


@contextmanager
def mocked_services(gsc=None, ga4=None, queries=None, generated=None):
    """Stub SDK modules at import boundaries; no installed Google SDK needed."""
    def package(name):
        module = types.ModuleType(name)
        module.__path__ = []
        return module

    google = package("google")
    oauth = package("google.oauth2")
    service_account = package("google.oauth2.service_account")
    service_account.Credentials = mock.Mock(name="Credentials")
    oauth.service_account = service_account
    google.oauth2 = oauth
    analytics = package("google.analytics")
    data = package("google.analytics.data_v1beta")
    data.BetaAnalyticsDataClient = mock.Mock(name="BetaAnalyticsDataClient")
    analytics.data_v1beta = data
    google.analytics = analytics
    api = package("googleapiclient")
    discovery = package("googleapiclient.discovery")
    discovery.build = mock.Mock(name="build")
    api.discovery = discovery
    httplib2 = package("httplib2")
    httplib2.Http = mock.Mock(name="Http")
    auth_http = package("google_auth_httplib2")
    auth_http.AuthorizedHttp = mock.Mock(name="AuthorizedHttp")
    modules = {m.__name__: m for m in (google, oauth, service_account, analytics, data, api, discovery, httplib2, auth_http)}
    environment = {"GCP_SA_KEY": "{}", "GSC_SITE_URL": "https://site-speedup.com/",
                   "GA4_PROPERTY_ID": "properties/12345", "GEMINI_API_KEY": "synthetic-test-key"}
    rows = [gsc_row("https://site-speedup.com/guide/embed/", 200, 1, 8)] if gsc is None else gsc
    ga_rows = [{"path": "/guide/embed/", "pv": 20, "engagement_seconds": 100, "sessions": 5}] if ga4 is None else ga4
    query_rows = [gsc_row("https://site-speedup.com/guide/embed/", 150, 1, 8, "合成テスト検索語")] if queries is None else queries
    with ExitStack() as stack:
        stack.enter_context(mock.patch.dict(sys.modules, modules))
        stack.enter_context(mock.patch.dict(os.environ, environment, clear=True))
        gsc_mock = stack.enter_context(mock.patch.object(seo, "collect_gsc", side_effect=[rows, query_rows]))
        ga_mock = stack.enter_context(mock.patch.object(seo, "collect_ga4", return_value=ga_rows))
        generate_mock = stack.enter_context(mock.patch.object(seo, "generate", return_value=generated_fixture() if generated is None else generated))
        stack.enter_context(mock.patch.object(seo, "today_jst", return_value=date(2026, 12, 1)))
        buffer = stack.enter_context(redirect_stdout(io.StringIO()))
        yield types.SimpleNamespace(gsc=gsc_mock, ga4=ga_mock, generate=generate_mock, output=buffer,
                                    build=discovery.build, credentials=service_account.Credentials,
                                    analytics=data.BetaAnalyticsDataClient)


class RunIntegrationTests(OfflineTestCase):
    def setUp(self):
        super().setUp()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "repo"
        # Includes assets, scripts, tests, and .git: content writes are audited
        # against the complete temporary tree, not against the live repository.
        shutil.copytree(REPO_ROOT, self.root, symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
        self.report = self.base / "outside-report"

    def test_dry_run_leaves_entire_repo_identical_and_creates_no_report_dir(self):
        before = snapshot(self.root)
        with mocked_services() as services:
            seo.run(self.root, True, self.report)
            self.assertEqual(services.gsc.call_count, 2)
            self.assertEqual(services.ga4.call_count, 1)
            services.generate.assert_called_once()
            self.assertIn("DRY RUN", services.output.getvalue())
            self.assertEqual(services.gsc.call_args_list[0].args[2:5], ("2026-11-01", "2026-11-28", ["page"]))
            self.assertEqual(services.gsc.call_args_list[1].args[4], ["page", "query"])
            self.assertEqual(services.ga4.call_args.args[1:4], ("12345", "2026-11-01", "2026-11-28"))
        self.assertEqual(snapshot(self.root), before)
        self.assertFalse(self.report.exists())

    def test_non_dry_writes_only_selected_target_and_sitemap_reports_outside_root(self):
        before = snapshot(self.root)
        with mocked_services():
            seo.run(self.root, False, self.report)
        after = snapshot(self.root)
        changed = {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}
        self.assertEqual(changed, {"guide/embed/index.html", "sitemap.xml"})
        self.assertEqual(set(p.name for p in self.report.iterdir()), {"report.json", "pr-body.md"})
        self.assertFalse(self.report.resolve().is_relative_to(self.root.resolve()))
        report = json.loads((self.report / "report.json").read_text(encoding="utf-8"))
        self.assertTrue(report["changed"])
        self.assertEqual(report["target_file"], "guide/embed/index.html")
        self.assertEqual(report["sitemap_file"], "sitemap.xml")
        self.assertEqual(report["date"], "2026-12-01")
        assert_html_update(self, before["guide/embed/index.html"].decode("utf-8"),
                           after["guide/embed/index.html"].decode("utf-8"), generated_fixture())
        self.assertEqual(after["sitemap.xml"].decode(), seo.update_sitemap(before["sitemap.xml"].decode(), "/guide/embed", "2026-12-01"))
        body = (self.report / "pr-body.md").read_text(encoding="utf-8")
        self.assertIn("合成テスト検索語", body)
        self.assertIn("2026-11-01〜2026-11-28", body)
        self.assertIn("レビュー必須", body)
        # Same date + same generated proposal is a complete idempotent no-op.
        with mocked_services():
            seo.run(self.root, False, self.base / "second-report")
        self.assertEqual(snapshot(self.root), after)
        self.assertFalse((self.base / "second-report").exists())

    def test_report_inside_repository_fails_before_any_writes(self):
        before = snapshot(self.root)
        with mocked_services(), self.assertRaises(seo.OptimizerError):
            seo.run(self.root, False, self.root / "new-reports")
        self.assertEqual(snapshot(self.root), before)
        self.assertFalse((self.root / "new-reports").exists())

    def test_no_eligible_page_skips_generation_and_all_writes(self):
        before = snapshot(self.root)
        with mocked_services(gsc=[gsc_row("/guide/embed", 49)]) as services:
            seo.run(self.root, False, self.report)
            services.generate.assert_not_called()
            self.assertEqual(services.gsc.call_count, 1)
        self.assertEqual(snapshot(self.root), before)
        self.assertFalse(self.report.exists())

    def test_no_query_data_skips_generation_and_all_writes(self):
        before = snapshot(self.root)
        with mocked_services(queries=[]) as services:
            seo.run(self.root, False, self.report)
            services.generate.assert_not_called()
        self.assertEqual(snapshot(self.root), before)
        self.assertFalse(self.report.exists())

    def test_sitemap_missing_target_fails_without_partial_source_or_report(self):
        sitemap = self.root / "sitemap.xml"
        sitemap.write_text('<urlset><url><loc>https://site-speedup.com/other/</loc></url></urlset>', encoding="utf-8")
        before = snapshot(self.root)
        with mocked_services(), self.assertRaises(seo.OptimizerError):
            seo.run(self.root, False, self.report)
        self.assertEqual(snapshot(self.root), before)
        self.assertFalse(self.report.exists())

    def test_generation_failure_leaves_everything_untouched(self):
        before = snapshot(self.root)
        with mocked_services() as services:
            services.generate.side_effect = seo.OptimizerError("synthetic rejected output")
            with self.assertRaises(seo.OptimizerError):
                seo.run(self.root, False, self.report)
        self.assertEqual(snapshot(self.root), before)
        self.assertFalse(self.report.exists())

    def test_broken_source_markers_fail_without_writing(self):
        target = self.root / "guide/embed/index.html"
        target.write_text(target.read_text(encoding="utf-8").replace("</main>", seo.START + "</main>"), encoding="utf-8")
        before = snapshot(self.root)
        with mocked_services() as services:
            with self.assertRaises(seo.OptimizerError):
                seo.run(self.root, False, self.report)
            services.generate.assert_not_called()
        self.assertEqual(snapshot(self.root), before)
        self.assertFalse(self.report.exists())

    def test_duplicate_existing_faq_fails_without_writing(self):
        target = self.root / "guide/embed/index.html"
        schema = generated_fixture()["json_ld"]
        extra = '<script type="application/ld+json">' + json.dumps(schema, ensure_ascii=False) + '</script>'
        target.write_text(target.read_text(encoding="utf-8").replace("</head>", extra + "</head>"), encoding="utf-8")
        before = snapshot(self.root)
        with mocked_services(), self.assertRaises(seo.OptimizerError):
            seo.run(self.root, False, self.report)
        self.assertEqual(snapshot(self.root), before)
        self.assertFalse(self.report.exists())

    def test_missing_secret_and_invalid_property_fail_before_client_creation(self):
        for key, replacement in (("GEMINI_API_KEY", ""), ("GA4_PROPERTY_ID", "G-INVALID"),
                                 ("GSC_SITE_URL", "sc-domain:https://site-speedup.com/")):
            with self.subTest(key=key), mocked_services() as services:
                with mock.patch.dict(os.environ, {key: replacement}), self.assertRaises(seo.OptimizerError):
                    seo.run(self.root, False, self.report)
                services.build.assert_not_called()
                services.generate.assert_not_called()
                self.assertFalse(self.report.exists())


if __name__ == "__main__":
    unittest.main()
