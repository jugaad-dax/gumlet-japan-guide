"""Offline execution of the actual workflow shells; no credentials/network/push.

The fakes record every command and model PR/ref/index state. The staging tests
use synthetic HTML and HEAD bytes, and execute the production validation heredoc.
No YAML parser or new dependency is required.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from zoneinfo import ZoneInfo

from test_seo_aio_optimizer import generated_fixture, html_fixture, seo


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/seo-aio-auto-improve.yml"
BASE, HEAD, TREE, OTHER = "a" * 40, "b" * 40, "c" * 40, "d" * 40
REBASED_HEAD = "e" * 40
PR_URL = "https://github.com/example/site/pull/42"
GATE = "Stop if an auto-seo PR or today's branch already exists"
STAGE = "Validate report and exact diff, then stage only the allowlist"
CREATE = "Create a daily PR and optionally merge the verified HEAD without bypassing protections"
PREFLIGHT = "Check required API environment without exposing values"
ANALYZE = "Analyze and propose one page"


def step_block(name):
    text = WORKFLOW.read_text(encoding="utf-8")
    start = text.index("      - name: " + name + "\n")
    end = text.find("\n      - name:", start + 1)
    if end == -1:
        end = text.find("\n  purge:", start)
    return text[start:end]


def shell(name):
    block = step_block(name)
    body = block.split("        run: |\n", 1)[1]
    return textwrap.dedent(body).rstrip() + "\n"


# The deterministic driver stands in for external CLIs. Only Python heredocs
# execute for real; recursive unittest and npm build commands are exact-match
# stubs. Unexpected commands fail loudly, so live git/gh/npm cannot slip through.
FAKE = r'''#!/usr/bin/env python3
import json, os, pathlib, sys
state_path = pathlib.Path(os.environ['FAKE_STATE'])
s = json.loads(state_path.read_text())
kind, args = pathlib.Path(sys.argv[0]).name, sys.argv[1:]
if kind == 'python' and args == ['-']:
    os.execv(sys.executable, [sys.executable, *args])
s['calls'].append([kind, *args])
def done(output='', code=0, error=''):
    state_path.write_text(json.dumps(s))
    sys.stdout.write(output)
    sys.stderr.write(error)
    raise SystemExit(code)
def error(message):
    done(code=97, error='Unexpected fake command: ' + repr([kind, *args]) + ': ' + message)
if kind == 'sleep':
    done()
if kind == 'python':
    probe_commands = (["scripts/check_seo_aio_env.py"],
                      ["scripts/seo_aio_optimizer.py", "--dry-run", os.environ.get('DRY_RUN', ''),
                       "--report-dir", str(pathlib.Path(os.environ['RUNNER_TEMP']) / 'seo-aio')])
    if s.get('env_probe') and args in probe_commands:
        # Report presence and equality only, never credentials or configured text.
        fallback = os.environ.get('GEMINI_FALLBACK_MODELS')
        s['env_probe_result'] = {
            'present_keys': sorted(key for key in ('GCP_SA_KEY', 'GSC_SITE_URL', 'GA4_PROPERTY_ID',
                                   'GEMINI_API_KEY', 'GEMINI_BACKEND', 'GEMINI_MODEL') if key in os.environ),
            'fallback_present': fallback is not None,
            'fallback_empty': fallback == '',
            'fallback_matches': fallback == s.get('expected_fallback'),
        }
        done('Environment probe completed; values suppressed.\n')
    if args == ['-m', 'unittest', 'discover', '-s', 'tests', '-p', 'test_seo_aio*.py']:
        done(code=s.get('tests_code', 0), error='Rebased tests failed\n' if s.get('tests_code') else '')
    error('only the exact isolated unittest command may be stubbed')
if kind == 'npm':
    if args == ['run', 'build']:
        done(code=s.get('build_code', 0), error='Rebased build failed\n' if s.get('build_code') else '')
    error('only npm run build may be stubbed')
if kind == 'git':
    while args[:1] == ['-c']:
        if len(args) < 2 or args[1] not in (
                'user.name=github-actions[bot]',
                'user.email=41898282+github-actions[bot]@users.noreply.github.com'):
            error('unsupported git configuration override')
        args = args[2:]
    if args == ['rev-parse', 'HEAD']:
        done((s['local_head'] if s.get('committed') else s['base']) + '\n')
    if args == ['rev-parse', 'HEAD^']:
        done((s.get('rebase_base', s['base']) if s.get('pulled') else s['base']) + '\n')
    if args == ['rev-parse', 'origin/main']:
        done(s.get('rebase_base', s['base']) + '\n')
    if args == ['rev-parse', 'HEAD^{tree}']:
        done(s.get('commit_tree', s['tree']) + '\n')
    if args == ['write-tree']:
        done(s['tree'] + '\n')
    if args[:2] == ['switch', '-c']:
        s['switched'] = True
        done()
    if args[:1] == ['commit']:
        s['committed'] = True
        done()
    if args == ['pull', '--rebase', 'origin', 'main']:
        if s.get('pull_code'):
            done(code=s['pull_code'], error='Rebase conflict\n')
        s['pulled'] = True
        s['local_head'] = s.get('rebase_head', s['local_head'])
        done()
    if args == ['rebase', '--abort']:
        s['aborted'] = True
        done(code=s.get('abort_code', 0))
    if args[:2] == ['rev-list', '--count'] and args[2:] == [s.get('rebase_base', s['base']) + '..HEAD']:
        done(str(s.get('commit_count', 1)) + '\n')
    if args[:1] == ['push']:
        s['pushed'] = True
        s['pushed_head'] = s['local_head']
        done(code=s.get('push_code', 0), error='create-only lease rejected\n' if s.get('push_code') else '')
    if args[:1] == ['status']:
        done(s.get('dirty', ''))
    if args[:1] == ['show']:
        ref = args[1]
        if ref.startswith('HEAD:'):
            done(s['old_files'][ref[5:]])
        if ref.startswith(':'):
            done(pathlib.Path(ref[1:]).read_text())
    if args[:2] == ['ls-files', '--error-unmatch']:
        done(args[-1] + '\n')
    if args[:1] == ['ls-files'] and '--others' in args:
        done(s.get('untracked', ''))
    if args[:1] == ['add']:
        s['cached'] = list(s.get('changed', []))
        if s.get('inject_staged'):
            s['cached'].append('styles.css')
        if s.get('mutate_stage'):
            p = pathlib.Path(s['mutate_stage'])
            p.write_text(p.read_text() + 'unexpected')
        done()
    if args[:1] == ['diff']:
        if args == ['diff', '--cached', '--quiet']:
            done(code=s.get('cached_diff_code', 0 if s.get('staged_empty') else 1))
        if args == ['diff', '--quiet', s.get('rebase_base', s['base']), 'HEAD']:
            done(code=s.get('rebased_diff_code', 0 if s.get('already_in_main') else 1))
        if args[:4] == ['diff', '--binary', '--no-ext-diff', '--no-textconv']:
            expected_base = s.get('rebase_base', s['base']) if s.get('pulled') else s['base']
            if args[4:] != [expected_base, 'HEAD']:
                error('binary diff must compare the correct base to HEAD')
            done('validated generated-only patch\n' + ('changed\n' if s.get('pulled') and s.get('mutate_patch') else ''))
        if '--summary' in args:
            done(s.get('summary', ''))
        if '--check' in args:
            done()
        if '--name-only' in args:
            names = s.get('cached', []) if '--cached' in args else ([] if s.get('cached') else s.get('changed', []))
            if s.get('unstaged_after_add') and '--cached' not in args and s.get('cached'):
                names = ['styles.css']
            separator = '\0' if '-z' in args else '\n'
            done(separator.join(names) + (separator if names else ''))
    error('unsupported git operation')
if kind == 'gh':
    if args[:2] == ['auth', 'setup-git']:
        done()
    if args[:2] == ['pr', 'create']:
        s['created'] = True
        s['draft'] = '--draft' in args
        done(s['url'] + '\n', code=s.get('create_code', 0), error='PR creation forbidden\n' if s.get('create_code') else '')
    if args[:2] == ['pr', 'view']:
        if s.get('view_code'):
            done(code=s['view_code'], error='PR API forbidden\n')
        head = s.get('pushed_head', s['head']) if s.get('pushed') else s['head']
        if s.get('view_head_drift') and (not s.get('drift_after_failure') or s['attempts']):
            head = s['other']
        base = 'other' if s.get('pr_base_drift') else 'main'
        state = s.get('pr_state', 'OPEN')
        if s.get('close_after_failure') and s['attempts']:
            state = 'CLOSED'
        draft = 'true' if s.get('view_draft') else 'false'
        done('\t'.join([state, head, base, draft]) + '\n')
    if args[:2] == ['pr', 'merge']:
        s['attempts'] += 1
        outcome = s.get('outcomes', ['success'])
        outcome = outcome[min(s['attempts'] - 1, len(outcome) - 1)]
        if outcome in ('success', 'delete-fail'):
            s['pr_state'] = 'MERGED'
            s['branch_deleted'] = outcome == 'success'
        if outcome == 'success':
            done('Merged\n')
        if outcome == 'delete-fail':
            done(code=1, error='Merged, but branch deletion permission denied\n')
        if outcome == 'noop':
            done('Not merged yet\n')
        done(code=1, error='Permission denied or merge conflict / required checks pending\n')
    if args[:1] == ['api']:
        endpoint = next((a for a in args if a.startswith('repos/')), '')
        if '/pulls?' in endpoint:
            s['open_queries'] += 1
            if s.get('existing_pr') or s.get('late_pr_at') == s['open_queries']:
                done('9\n')
            if s.get('created'):
                done('42\n')
            done()
        if endpoint.endswith('/heads/main'):
            s['main_queries'] += 1
            threshold = s.get('base_drift_at', 999)
            main = s.get('rebase_base', s['base']) if s.get('pulled') else s['base']
            done((s['other'] if s['main_queries'] >= threshold else main) + '\n')
        if '/git/ref/heads/auto-seo/' in endpoint:
            if s.get('ref_forbidden'):
                done(code=1, error='HTTP 403 forbidden\n')
            if s.get('branch_exists'):
                done(s['head'] + '\n')
            if not s.get('pushed') or s.get('branch_deleted'):
                done(code=1, error='HTTP 404 Not Found\n')
            head = s.get('pushed_head', s['head'])
            if s.get('remote_head_drift') and (not s.get('drift_after_failure') or s['attempts']):
                head = s['other']
            done(head + '\n')
        error('unsupported API endpoint')
error('unsupported executable')
'''


class WorkflowHarness(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="seo-aio-workflow-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "repo"
        self.root.mkdir()
        self.runner = Path(self.temp.name) / "runner"
        (self.runner / "seo-aio").mkdir(parents=True)
        self.bin = Path(self.temp.name) / "bin"
        self.bin.mkdir()
        for name in ("gh", "git", "sleep", "python", "npm"):
            path = self.bin / name
            path.write_text(FAKE.replace("#!/usr/bin/env python3", "#!" + sys.executable, 1))
            path.chmod(0o755)
        self.state_path = Path(self.temp.name) / "fake-state.json"
        self.state = dict(base=BASE, head=HEAD, tree=TREE, other=OTHER, local_head=HEAD,
                          calls=[], attempts=0, open_queries=0, main_queries=0, url=PR_URL)
        self.output = Path(self.temp.name) / "output"
        self.output.touch()
        self.day = datetime.now(ZoneInfo("Asia/Tokyo")).date()
        self.env = {**os.environ, "PATH": str(self.bin) + os.pathsep + os.environ["PATH"],
                    "FAKE_STATE": str(self.state_path), "RUNNER_TEMP": str(self.runner),
                    "GITHUB_OUTPUT": str(self.output), "GITHUB_REPOSITORY": "example/site",
                    "BASE_SHA": BASE, "VALIDATED_TREE": TREE, "BRANCH": "auto-seo/" + self.day.strftime("%Y%m%d"),
                    "DRY_RUN": "false", "PYTHONDONTWRITEBYTECODE": "1"}
        self.env.pop("AUTO_MERGE_ENABLED", None)
        (self.runner / "seo-aio/pr-body.md").write_text(
            "**レビュー必須**: 表現を確認。自動マージは行いません。\n", encoding="utf-8")

    def run_shell(self, name, **changes):
        self.state.update(changes)
        self.state_path.write_text(json.dumps(self.state))
        result = subprocess.run(["bash", "-c", shell(name)], cwd=self.root, env=self.env,
                                text=True, capture_output=True, timeout=15)
        self.state = json.loads(self.state_path.read_text())
        self.assertNotIn("Unexpected fake command", result.stderr, result.stderr)
        return result

    def calls(self, kind, command=None):
        selected = []
        for call in self.state["calls"]:
            if call[0] != kind:
                continue
            args = call[1:]
            if kind == "git":
                while args[:1] == ["-c"]:
                    args = args[2:]
            if command is None or args[:len(command)] == command:
                selected.append(call)
        return selected

    def assert_no_publish(self):
        self.assertFalse(self.calls("git", ["push"]))
        self.assertFalse(self.calls("gh", ["pr", "create"]))
        self.assertFalse(self.calls("gh", ["pr", "merge"]))

    def stage_fixture(self, marked=False, same_sitemap_day=False):
        (self.root / "scripts").mkdir()
        shutil.copy2(ROOT / "scripts/seo_aio_optimizer.py", self.root / "scripts/seo_aio_optimizer.py")
        target = "guide/embed/index.html"
        page = self.root / target
        page.parent.mkdir(parents=True)
        old = html_fixture("https://site-speedup.com/guide/embed/")
        if marked:
            previous = deepcopy(generated_fixture())
            previous["points"][0] = "前回の生成内容を安全に置換する"
            old = seo.update_source(old, previous)
        new = seo.update_source(old, generated_fixture())
        page.write_bytes(new.encode())
        date = self.day.isoformat()
        old_map = '<urlset><url><loc>https://site-speedup.com/guide/embed/</loc><lastmod>' + (date if same_sitemap_day else '2020-01-01') + '</lastmod></url><url><loc>https://site-speedup.com/other/</loc><lastmod>2020-01-01</lastmod></url></urlset>\n'
        new_map = seo.update_sitemap(old_map, "/guide/embed", date)
        (self.root / "sitemap.xml").write_bytes(new_map.encode())
        report = dict(changed=True, target_file=target, sitemap_file="sitemap.xml",
                      url="https://site-speedup.com/guide/embed", score=1.0, date=date)
        (self.runner / "seo-aio/report.json").write_text(json.dumps(report))
        self.env.update(OUTPUT_TARGET=target, OUTPUT_SITEMAP="sitemap.xml")
        self.state.update(old_files={target: old, "sitemap.xml": old_map},
                          changed=[target] + (["sitemap.xml"] if new_map != old_map else []))
        return page, report


class WorkflowContractTests(unittest.TestCase):
    def test_preflight_and_analysis_have_identical_required_env_mappings(self):
        def mappings(name):
            return step_block(name).split("        env:\n", 1)[1].split("        run: |\n", 1)[0]
        expected = {
            **{key: '${{ secrets.' + key + ' }}' for key in
               ('GCP_SA_KEY', 'GSC_SITE_URL', 'GA4_PROPERTY_ID', 'GEMINI_API_KEY')},
            'GEMINI_BACKEND': "${{ vars.GEMINI_BACKEND || 'developer' }}",
            'GEMINI_MODEL': '${{ vars.GEMINI_MODEL }}',
            'CONFIGURED_GEMINI_FALLBACK_MODELS': '${{ vars.GEMINI_FALLBACK_MODELS }}',
        }
        self.assertEqual(mappings(PREFLIGHT), mappings(ANALYZE))
        actual = dict(line.strip().split(': ', 1) for line in mappings(PREFLIGHT).splitlines())
        self.assertEqual(actual, expected)
        text = WORKFLOW.read_text()
        self.assertLess(text.index(PREFLIGHT), text.index(ANALYZE))
        self.assertLess(text.index(PREFLIGHT), text.index('Run isolated mock unit tests'))
        self.assertIn('python scripts/check_seo_aio_env.py', shell(PREFLIGHT))

    def test_safe_variable_expression_and_permissions_concurrency(self):
        text = WORKFLOW.read_text()
        self.assertIn("AUTO_MERGE_ENABLED: ${{ vars.AUTO_MERGE_ENABLED == 'true' && 'true' || 'false' }}", text)
        self.assertIn("permissions: {}", text)
        self.assertIn("    permissions:\n      contents: write\n      pull-requests: write", text)
        self.assertIn("concurrency:\n  group: seo-aio-optimize\n  cancel-in-progress: false", text)
        self.assertIn("(github.event_name == 'schedule' || github.event_name == 'workflow_dispatch')", text)
        self.assertIn("default: true", text)
        self.assertIn("    timeout-minutes: 20", text.split("\n  purge:", 1)[0])
        self.assertIn("          fetch-depth: 0", step_block("Check out main, never a PR head"))

    def test_tests_and_build_precede_staging_and_pr(self):
        text = WORKFLOW.read_text().split("\n  purge:", 1)[0]
        first = text.index("Run isolated mock unit tests")
        generate = text.index("Analyze and propose one page")
        second = text.index("Re-run all isolated mock unit tests after generation")
        build = text.index("Validate static build, including proposed changes")
        self.assertLess(first, generate)
        self.assertLess(generate, second)
        self.assertLess(second, build)
        self.assertLess(build, text.index(STAGE))
        self.assertLess(text.index(STAGE), text.index(CREATE))
        self.assertEqual(text.count("python -m unittest discover -s tests -p 'test_seo_aio*.py'"), 3)
        self.assertIn("run: npm run build", text)
        for name in (STAGE, CREATE):
            self.assertIn("env.DRY_RUN == 'false' && steps.optimizer.outputs.changed == 'true'", step_block(name))
        check = (ROOT / "scripts/check.mjs").read_text()
        self.assertIn('await import("./check-calculator.mjs");', check)
        self.assertIn('await import("./check-cro.mjs");', check)

    def test_merge_command_has_no_bypass_or_unbounded_auto_queue(self):
        lines = shell(CREATE)
        command = lines[lines.index('if gh pr merge'):lines.index('; then', lines.index('if gh pr merge'))]
        self.assertIn('--squash --delete-branch --match-head-commit "$head_sha"', command)
        self.assertIn('--repo "$GITHUB_REPOSITORY"', command)
        for flag in ("--admin", "--auto", "--rebase", "--merge"):
            self.assertNotIn(flag, command)
        self.assertIn('for attempt in 1 2 3;', lines)
        self.assertIn('sleep 5', lines)
        self.assertIn('--force-with-lease="refs/heads/$BRANCH:"', lines)

    def test_purge_job_is_unchanged_from_main(self):
        old = subprocess.check_output(["git", "show", "HEAD:.github/workflows/seo-aio-auto-improve.yml"], cwd=ROOT).decode()
        self.assertEqual(old.split("\n  purge:", 1)[1], WORKFLOW.read_text().split("\n  purge:", 1)[1])


class EnvironmentMappingTests(WorkflowHarness):
    def test_fallback_modes_match_for_preflight_and_analysis_without_logging_values(self):
        secret_keys = ('GCP_SA_KEY', 'GSC_SITE_URL', 'GA4_PROPERTY_ID', 'GEMINI_API_KEY')
        self.env.update({key: 'never-log-test-secret-' + key for key in secret_keys})
        self.env.update(GEMINI_BACKEND='developer', GEMINI_MODEL='gemini-2.5-flash')
        regular = 'gemini-2.5-flash,gemini-2.0-flash'
        for name in (PREFLIGHT, ANALYZE):
            for value, expected in ((None, None), ('', None), (' \t\n ', None),
                                    ('none', ''), (regular, regular)):
                with self.subTest(step=name, configured=value):
                    self.state.pop('env_probe_result', None)
                    self.state['calls'] = []
                    # Even an inherited fallback must be cleared for defaults.
                    self.env['GEMINI_FALLBACK_MODELS'] = 'inherited-value-must-not-survive'
                    if value is None:
                        self.env.pop('CONFIGURED_GEMINI_FALLBACK_MODELS', None)
                    else:
                        self.env['CONFIGURED_GEMINI_FALLBACK_MODELS'] = value
                    result = self.run_shell(name, env_probe=True, expected_fallback=expected)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertEqual(len(self.calls('python')), 1)
                    self.assertEqual(self.state['env_probe_result'], {
                        'present_keys': sorted((*secret_keys, 'GEMINI_BACKEND', 'GEMINI_MODEL')),
                        'fallback_present': expected is not None,
                        'fallback_empty': expected == '',
                        'fallback_matches': True,
                    })
                    for key in secret_keys:
                        self.assertNotIn(self.env[key], result.stdout + result.stderr)
                    self.assertNotIn(regular, result.stdout + result.stderr)
                    self.assert_no_publish()


class PublishBoundaryTests(WorkflowHarness):
    def test_no_staged_changes_creates_no_commit_branch_push_or_pr(self):
        result = self.run_shell(CREATE, staged_empty=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("No staged changes", result.stdout)
        self.assertFalse(self.calls("git", ["switch"]))
        self.assertFalse(self.calls("git", ["commit"]))
        self.assertFalse(self.calls("git", ["pull"]))
        self.assert_no_publish()

    def test_cached_diff_error_is_not_mistaken_for_a_change(self):
        result = self.run_shell(CREATE, cached_diff_code=128)
        self.assertEqual(result.returncode, 128)
        self.assertFalse(self.calls("git", ["switch"]))
        self.assertFalse(self.calls("git", ["commit"]))
        self.assert_no_publish()

    def test_unchanged_base_pulls_after_auth_and_before_create_only_push(self):
        result = self.run_shell(CREATE)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.state["calls"]
        commit, pull, push = (self.calls("git", [command])[0] for command in ("commit", "pull", "push"))
        self.assertEqual(pull[-4:], ["pull", "--rebase", "origin", "main"])
        self.assertIn("user.name=github-actions[bot]", pull)
        self.assertIn("user.email=41898282+github-actions[bot]@users.noreply.github.com", pull)
        self.assertLess(calls.index(commit), calls.index(self.calls("gh", ["auth", "setup-git"])[0]))
        self.assertLess(calls.index(self.calls("gh", ["auth", "setup-git"])[0]), calls.index(pull))
        self.assertLess(calls.index(pull), calls.index(push))
        self.assertIn('--force-with-lease=refs/heads/' + self.env["BRANCH"] + ':', push)
        self.assertEqual(len(self.calls("git", ["diff", "--binary"])), 2)
        self.assertFalse(self.calls("python"))
        self.assertFalse(self.calls("npm"))

    def test_rebase_conflict_aborts_without_push_or_pr(self):
        for abort_code in (0, 1):
            with self.subTest(abort_code=abort_code):
                self.state.update(calls=[], committed=False, pulled=False, open_queries=0)
                result = self.run_shell(CREATE, pull_code=1, abort_code=abort_code)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(self.calls("git", ["rebase", "--abort"]))
                self.assertIn("Cannot rebase", result.stdout)
                self.assert_no_publish()

    def test_proposal_already_in_main_has_no_remote_branch_or_pr(self):
        result = self.run_shell(CREATE, rebase_base=OTHER, rebase_head=OTHER, already_in_main=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("already contains this proposal", result.stdout)
        self.assertTrue(self.calls("git", ["pull"]))
        self.assert_no_publish()
        self.assertFalse(self.calls("python"))
        self.assertFalse(self.calls("npm"))

    def test_rebased_diff_error_fails_closed_without_publish(self):
        result = self.run_shell(CREATE, rebased_diff_code=128)
        self.assertEqual(result.returncode, 128)
        self.assert_no_publish()

    def test_rebase_mutated_patch_is_rejected_before_revalidation_or_push(self):
        result = self.run_shell(CREATE, rebase_base=OTHER, rebase_head=REBASED_HEAD, mutate_patch=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Rebase changed the validated proposal", result.stdout)
        self.assertFalse(self.calls("python"))
        self.assertFalse(self.calls("npm"))
        self.assert_no_publish()

    def test_rebased_history_requires_exactly_one_proposal_commit(self):
        for count in (0, 2):
            with self.subTest(count=count):
                self.state.update(calls=[], committed=False, pulled=False, open_queries=0)
                result = self.run_shell(CREATE, commit_count=count)
                self.assertNotEqual(result.returncode, 0)
                self.assert_no_publish()

    def test_new_base_revalidates_then_merges_only_updated_head_and_base(self):
        self.env["AUTO_MERGE_ENABLED"] = "true"
        result = self.run_shell(CREATE, rebase_base=OTHER, rebase_head=REBASED_HEAD)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        tests = self.calls("python")[0]
        self.assertEqual(tests, ["python", "-m", "unittest", "discover", "-s", "tests", "-p", "test_seo_aio*.py"])
        self.assertEqual(self.calls("npm"), [["npm", "run", "build"]])
        calls = self.state["calls"]
        self.assertLess(calls.index(self.calls("git", ["pull"])[0]), calls.index(tests))
        self.assertLess(calls.index(tests), calls.index(self.calls("npm")[0]))
        self.assertLess(calls.index(self.calls("npm")[0]), calls.index(self.calls("git", ["push"])[0]))
        merge = self.calls("gh", ["pr", "merge"])[0]
        self.assertEqual(merge[merge.index("--match-head-commit") + 1], REBASED_HEAD)
        self.assertIn("base=" + OTHER, result.stdout)
        self.assertEqual(self.state["pushed_head"], REBASED_HEAD)

    def test_new_base_test_failure_stops_before_build_and_publish(self):
        result = self.run_shell(CREATE, rebase_base=OTHER, rebase_head=REBASED_HEAD, tests_code=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.calls("python")), 1)
        self.assertFalse(self.calls("npm"))
        self.assert_no_publish()

    def test_new_base_build_failure_stops_before_publish(self):
        result = self.run_shell(CREATE, rebase_base=OTHER, rebase_head=REBASED_HEAD, build_code=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.calls("python")), 1)
        self.assertEqual(self.calls("npm"), [["npm", "run", "build"]])
        self.assert_no_publish()

    def test_off_modes_are_draft_without_sleep_or_merge(self):
        for value in (None, "", "false", "FALSE", "True", "1", " true "):
            with self.subTest(value=value):
                if value is None:
                    self.env.pop("AUTO_MERGE_ENABLED", None)
                else:
                    self.env["AUTO_MERGE_ENABLED"] = value
                self.state.update(calls=[], attempts=0, committed=False, pushed=False, created=False, open_queries=0, main_queries=0)
                result = self.run_shell(CREATE)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue(self.calls("gh", ["pr", "create"]))
                self.assertTrue(self.state["draft"])
                self.assertFalse(self.calls("gh", ["pr", "merge"]))
                self.assertFalse(self.calls("sleep"))
                self.assertIn("AUTO_MERGE_ENABLED=false", (self.runner / "seo-aio/pr-body.md").read_text())

    def test_true_normal_pr_with_protected_merge(self):
        self.env["AUTO_MERGE_ENABLED"] = "true"
        result = self.run_shell(CREATE)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.state["draft"])
        self.assertEqual(self.state["attempts"], 1)
        self.assertEqual(self.calls("sleep"), [["sleep", "5"]])
        merge = self.calls("gh", ["pr", "merge"])[0]
        self.assertEqual(merge[merge.index("--match-head-commit") + 1], HEAD)
        self.assertIn("--delete-branch", merge)
        body = (self.runner / "seo-aio/pr-body.md").read_text()
        self.assertIn("AUTO_MERGE_ENABLED=true", body)
        self.assertNotIn("自動マージは行いません", body)
        self.assertNotIn("**レビュー必須**", body)
        self.assertEqual(self.state["main_queries"], 2)

    def test_retry_success_on_third_attempt_and_waits(self):
        self.env["AUTO_MERGE_ENABLED"] = "true"
        result = self.run_shell(CREATE, outcomes=["failure", "failure", "success"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.state["attempts"], 3)
        self.assertEqual(len(self.calls("sleep")), 3)
        self.assertEqual(self.state["main_queries"], 4)
        self.assertIn(PR_URL, result.stdout)
        self.assertIn("Permission denied", result.stdout)

    def test_permissions_conflicts_fail_after_three_and_preserve_pr(self):
        self.env["AUTO_MERGE_ENABLED"] = "true"
        result = self.run_shell(CREATE, outcomes=["failure"])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.state["attempts"], 3)
        self.assertTrue(self.state["created"])
        self.assertFalse(self.state.get("branch_deleted", False))
        self.assertIn(PR_URL, result.stdout)
        self.assertIn("Permission denied", result.stdout)
        self.assertIn("failure is not suppressed", result.stdout)

    def test_success_exit_without_merged_state_is_not_claimed_as_success(self):
        self.env["AUTO_MERGE_ENABLED"] = "true"
        result = self.run_shell(CREATE, outcomes=["noop"])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.state["attempts"], 3)
        self.assertNotIn("Merged verified PR:", result.stdout)

    def test_merge_success_branch_delete_failure_never_remerges(self):
        self.env["AUTO_MERGE_ENABLED"] = "true"
        result = self.run_shell(CREATE, outcomes=["delete-fail"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.state["attempts"], 1)
        self.assertIn("branch deletion permission denied", result.stdout)
        self.assertIn("branch auto-seo/", result.stdout)
        self.assertIn("no additional merge", result.stdout)

    def test_base_drift_before_creation_preserves_pr_without_merging(self):
        self.env["AUTO_MERGE_ENABLED"] = "true"
        result = self.run_shell(CREATE, base_drift_at=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.state["created"])
        self.assertEqual(self.state["attempts"], 0)
        self.assertIn(PR_URL, result.stdout)

    def test_base_drift_before_attempt_and_between_retries(self):
        self.env["AUTO_MERGE_ENABLED"] = "true"
        for threshold, attempts in ((2, 0), (3, 1)):
            with self.subTest(threshold=threshold):
                self.state.update(calls=[], committed=False, pushed=False, created=False, attempts=0, main_queries=0, open_queries=0)
                result = self.run_shell(CREATE, base_drift_at=threshold, outcomes=["failure"])
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.state["attempts"], attempts)
                self.assertIn(PR_URL, result.stdout)
                self.assertIn("drifted", result.stdout)

    def test_remote_head_drift_before_creation_keeps_pr(self):
        self.env["AUTO_MERGE_ENABLED"] = "true"
        result = self.run_shell(CREATE, remote_head_drift=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.state["created"])
        self.assertEqual(self.state["attempts"], 0)

    def test_pr_head_replaced_between_retries_no_second_merge(self):
        self.env["AUTO_MERGE_ENABLED"] = "true"
        result = self.run_shell(CREATE, outcomes=["failure"], view_head_drift=True, drift_after_failure=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.state["attempts"], 1)
        self.assertIn("PR HEAD or base branch changed", result.stdout)

    def test_closed_pr_stops_without_merge(self):
        self.env["AUTO_MERGE_ENABLED"] = "true"
        result = self.run_shell(CREATE, pr_state="CLOSED")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.state["attempts"], 0)

    def test_pr_closed_after_attempt_stops_without_retry(self):
        self.env["AUTO_MERGE_ENABLED"] = "true"
        result = self.run_shell(CREATE, outcomes=["failure"], close_after_failure=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.state["attempts"], 1)

    def test_already_merged_pr_is_never_merged_again(self):
        self.env["AUTO_MERGE_ENABLED"] = "true"
        result = self.run_shell(CREATE, pr_state="MERGED")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.state["attempts"], 0)
        self.assertIn("Merged verified PR:", result.stdout)

    def test_pr_api_failure_is_visible_with_url_and_no_retry(self):
        self.env["AUTO_MERGE_ENABLED"] = "true"
        result = self.run_shell(CREATE, view_code=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(PR_URL, result.stdout)
        self.assertIn("PR API forbidden", result.stderr)
        self.assertEqual(self.state["attempts"], 0)

    def test_dry_run_even_on_mode_has_no_commands_or_report_change(self):
        self.env.update(DRY_RUN="true", AUTO_MERGE_ENABLED="true")
        body = (self.runner / "seo-aio/pr-body.md").read_bytes()
        result = self.run_shell(CREATE)
        self.assertEqual(result.returncode, 0)
        self.assert_no_publish()
        self.assertEqual(self.state["calls"], [])
        self.assertEqual((self.runner / "seo-aio/pr-body.md").read_bytes(), body)

    def test_existing_pr_or_daily_branch_stops_before_push(self):
        for option in ("existing_pr", "branch_exists"):
            with self.subTest(option=option):
                self.state.update(calls=[], existing_pr=False, branch_exists=False)
                result = self.run_shell(CREATE, **{option: True})
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assert_no_publish()

    def test_late_pr_after_push_is_not_duplicated(self):
        result = self.run_shell(CREATE, late_pr_at=2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.state["pushed"])
        self.assertFalse(self.calls("gh", ["pr", "create"]))
        self.assertFalse(self.calls("gh", ["pr", "merge"]))

    def test_final_creation_gate_detects_late_pr(self):
        result = self.run_shell(CREATE, late_pr_at=3)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.state["pushed"])
        self.assertFalse(self.calls("gh", ["pr", "create"]))
        self.assertIn("final creation gate", result.stdout)

    def test_competing_pr_appears_during_creation_retained_no_merge(self):
        self.env["AUTO_MERGE_ENABLED"] = "true"
        result = self.run_shell(CREATE, late_pr_at=4)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.state["created"])
        self.assertEqual(self.state["attempts"], 0)
        self.assertIn("Another open auto-seo PR", result.stdout)
        self.assertIn(PR_URL, result.stdout)

    def test_competing_pr_appears_before_retry_stops_second_merge(self):
        self.env["AUTO_MERGE_ENABLED"] = "true"
        result = self.run_shell(CREATE, late_pr_at=6, outcomes=["failure"])
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.state["created"])
        self.assertEqual(self.state["attempts"], 1)
        self.assertIn("Another open auto-seo PR", result.stdout)

    def test_branch_ref_permission_failure_is_not_treated_as_absent(self):
        result = self.run_shell(CREATE, ref_forbidden=True)
        self.assertNotEqual(result.returncode, 0)
        self.assert_no_publish()

    def test_create_only_lease_failure_cannot_create_pr(self):
        result = self.run_shell(CREATE, push_code=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.calls("gh", ["pr", "create"]))
        self.assertIn("lease rejected", result.stderr)

    def test_changed_tree_fails_before_branch_or_pr(self):
        self.env["VALIDATED_TREE"] = OTHER
        result = self.run_shell(CREATE)
        self.assertNotEqual(result.returncode, 0)
        self.assert_no_publish()
        self.assertFalse(self.calls("git", ["switch"]))

    def test_commit_tree_change_fails_before_push(self):
        result = self.run_shell(CREATE, commit_tree=OTHER)
        self.assertNotEqual(result.returncode, 0)
        self.assert_no_publish()

    def test_pr_creation_error_is_logged_and_branch_retained(self):
        result = self.run_shell(CREATE, create_code=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.state["pushed"])
        self.assertFalse(self.calls("gh", ["pr", "merge"]))
        self.assertIn("PR creation forbidden", result.stderr)
        self.assertIn("not deleted", result.stdout)

    def test_changed_pr_base_or_draft_cannot_merge(self):
        self.env["AUTO_MERGE_ENABLED"] = "true"
        for option in ("pr_base_drift", "view_draft"):
            with self.subTest(option=option):
                self.state.update(calls=[], committed=False, pushed=False, created=False, attempts=0, open_queries=0,
                                  main_queries=0, pr_base_drift=False, view_draft=False)
                result = self.run_shell(CREATE, **{option: True})
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(self.state["created"])
                self.assertEqual(self.state["attempts"], 0)
                self.assertIn(PR_URL, result.stdout)


class GateBoundaryTests(WorkflowHarness):
    def test_dry_run_logs_default_off_and_allows_read_only_analysis_with_existing_pr(self):
        self.env["DRY_RUN"] = "true"
        result = self.run_shell(GATE, existing_pr=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("AUTO_MERGE_ENABLED=false: draft PR", result.stdout)
        self.assertIn("DRY_RUN=true", result.stdout)
        self.assertIn("run=true", self.output.read_text())
        self.assertIn("Read-only dry-run", result.stdout)
        self.assertFalse(self.calls("gh"))
        self.assert_no_publish()

    def test_dry_run_true_mode_logs_on_but_never_publishes(self):
        self.env.update(DRY_RUN="true", AUTO_MERGE_ENABLED="true")
        result = self.run_shell(GATE)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("normal PR", result.stdout)
        self.assertIn("DRY_RUN=true", result.stdout)
        self.assertIn("run=true", self.output.read_text())
        self.assert_no_publish()

    def test_daily_branch_does_not_block_read_only_dry_run(self):
        self.env["DRY_RUN"] = "true"
        result = self.run_shell(GATE, branch_exists=True)
        self.assertEqual(result.returncode, 0)
        self.assertIn("run=true", self.output.read_text())
        self.assertFalse(self.calls("gh"))
        self.assert_no_publish()

    def test_non_dry_run_still_stops_existing_pr_or_daily_branch(self):
        for option in ("existing_pr", "branch_exists"):
            with self.subTest(option=option):
                self.state.update(calls=[], existing_pr=False, branch_exists=False)
                self.output.write_text("")
                result = self.run_shell(GATE, **{option: True})
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertNotIn("run=true", self.output.read_text())
                self.assert_no_publish()

    def test_dry_run_rejects_preexisting_source_changes(self):
        self.env["DRY_RUN"] = "true"
        result = self.run_shell(GATE, dirty=" M index.html\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("run=true", self.output.read_text())
        self.assertFalse(self.calls("gh"))
        self.assert_no_publish()

    def test_gate_ref_403_fails_closed(self):
        result = self.run_shell(GATE, ref_forbidden=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("run=true", self.output.read_text())

    def test_generation_base_is_recorded_only_when_main_matches(self):
        result = self.run_shell("Record the main SHA used for generation")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("sha=" + BASE, self.output.read_text())
        self.output.write_text("")
        self.state.update(main_queries=0, calls=[])
        result = self.run_shell("Record the main SHA used for generation", base_drift_at=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.output.read_text(), "")
        self.assert_no_publish()


class StageBoundaryTests(WorkflowHarness):
    def test_valid_html_schema_id_and_exact_allowlist_stage(self):
        page, _ = self.stage_fixture()
        self.assertIn('"@id"', page.read_text())
        result = self.run_shell(STAGE)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(set(self.state["cached"]), {"guide/embed/index.html", "sitemap.xml"})
        self.assertIn("tree=" + TREE, self.output.read_text())
        self.assert_no_publish()

    def test_valid_replacement_of_existing_generated_blocks(self):
        self.stage_fixture(marked=True)
        result = self.run_shell(STAGE)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_already_current_sitemap_is_not_staged_as_changed(self):
        self.stage_fixture(same_sitemap_day=True)
        result = self.run_shell(STAGE)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.state["cached"], ["guide/embed/index.html"])

    def test_old_body_anchor_iframe_jsonld_bytes_are_protected(self):
        page, _ = self.stage_fixture()
        original = page.read_text()
        for old, new in (("既存本文を変更しません", "本文改変"), ("affiliate=keep", "affiliate=changed"),
                         ("player/123", "player/456"), ('"name":"既存"', '"name":"改変"')):
            with self.subTest(fragment=old):
                page.write_text(original.replace(old, new))
                result = self.run_shell(STAGE)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.calls("git", ["add"]))
                self.assertIn("outside generated markers", result.stderr)

    def test_generated_marker_duplicates_missing_overlap_are_rejected(self):
        page, _ = self.stage_fixture()
        original = page.read_text()
        for altered in (original + seo.START + seo.END, original.replace(seo.END, ""),
                        original.replace(seo.START, "__START__").replace(seo.END, seo.START).replace("__START__", seo.END),
                        original.replace(seo.START, seo.START + seo.SCHEMA_START)):
            with self.subTest(altered=altered[-80:]):
                self.state.update(calls=[], cached=[])
                page.write_text(altered)
                result = self.run_shell(STAGE)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.calls("git", ["add"]))

    def test_generated_content_and_schema_mismatch_rejected(self):
        page, _ = self.stage_fixture()
        old = page.read_text()
        page.write_text(old.replace(generated_fixture()["faqs"][0]["answer"], "表示だけ異なる十分に長い回答内容です。", 1))
        result = self.run_shell(STAGE)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.calls("git", ["add"]))
        self.assertIn("JSON-LD", result.stderr)

    def test_generated_extra_markup_is_not_validated_as_plain_text(self):
        page, _ = self.stage_fixture()
        page.write_text(page.read_text().replace("</section>", '<script>alert(1)</script></section>', 1))
        result = self.run_shell(STAGE)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.calls("git", ["add"]))
        self.assertIn("validated rendering", result.stderr)

    def test_unvalidated_schema_id_is_rejected(self):
        page, _ = self.stage_fixture()
        page.write_text(page.read_text().replace("#ai-seo-auto-faq", "#malicious-id"))
        result = self.run_shell(STAGE)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.calls("git", ["add"]))

    def test_unrelated_sitemap_modification_is_rejected(self):
        self.stage_fixture()
        sitemap = self.root / "sitemap.xml"
        sitemap.write_text(sitemap.read_text().replace("<lastmod>2020-01-01</lastmod>", "<lastmod>2099-12-31</lastmod>"))
        result = self.run_shell(STAGE)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.calls("git", ["add"]))
        self.assertIn("target-only lastmod", result.stderr)

    def test_unexpected_diff_and_preexisting_index_are_rejected(self):
        self.stage_fixture()
        for key, value in (("changed", ["guide/embed/index.html", "sitemap.xml", "styles.css"]),
                           ("cached", ["styles.css"]), ("untracked", "unexpected.txt\0"),
                           ("summary", "mode change 100644 => 100755")):
            with self.subTest(key=key):
                self.state.update(changed=["guide/embed/index.html", "sitemap.xml"], cached=[], untracked="", summary="", calls=[])
                result = self.run_shell(STAGE, **{key: value})
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.calls("git", ["add"]))

    def test_injected_staged_file_and_unstaged_change_fail_exact_stage(self):
        self.stage_fixture()
        for option in ("inject_staged", "unstaged_after_add"):
            with self.subTest(option=option):
                self.state.update(cached=[], calls=[], inject_staged=False, unstaged_after_add=False)
                result = self.run_shell(STAGE, **{option: True})
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("tree=", self.output.read_text())
                self.assert_no_publish()

    def test_stage_hook_cannot_swap_previously_validated_bytes(self):
        self.stage_fixture()
        result = self.run_shell(STAGE, mutate_stage="guide/embed/index.html")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Staged bytes differ from validated source", result.stderr)
        self.assertNotIn("tree=", self.output.read_text())
        self.assert_no_publish()

    def test_base_sha_change_cannot_stage(self):
        self.stage_fixture()
        self.env["BASE_SHA"] = OTHER
        result = self.run_shell(STAGE)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.calls("git", ["add"]))

    def test_dry_run_stage_does_not_even_read_report(self):
        self.env["DRY_RUN"] = "true"
        result = self.run_shell(STAGE)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.state["calls"], [])
        self.assertEqual(self.output.read_text(), "")

    def test_report_omitting_existing_sitemap_is_rejected(self):
        _, report = self.stage_fixture()
        report["sitemap_file"] = None
        self.env["OUTPUT_SITEMAP"] = ""
        (self.runner / "seo-aio/report.json").write_text(json.dumps(report))
        result = self.run_shell(STAGE)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.calls("git", ["add"]))

    def test_report_target_and_url_mismatch_is_rejected(self):
        _, report = self.stage_fixture()
        report["url"] = "https://site-speedup.com/other"
        (self.runner / "seo-aio/report.json").write_text(json.dumps(report))
        result = self.run_shell(STAGE)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.calls("git", ["add"]))


if __name__ == "__main__":
    unittest.main()
