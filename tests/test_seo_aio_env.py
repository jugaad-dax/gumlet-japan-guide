"""Environment preflight tests with synthetic values and no network access."""
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import sys
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
with mock.patch.object(sys, 'path', [str(SCRIPTS), *sys.path]):
    spec = importlib.util.spec_from_file_location('seo_aio_env_under_test', SCRIPTS/'check_seo_aio_env.py')
    envcheck = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(envcheck)

PRIVATE = 'synthetic-private-value-never-emit'
SERVICE_ACCOUNT = {'type':'service_account', 'project_id':'synthetic-project',
                   'client_email':'synthetic@example.invalid', 'token_uri':'https://oauth2.googleapis.com/token',
                   'private_key': PRIVATE}


class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, {
            'GCP_SA_KEY':json.dumps(SERVICE_ACCOUNT), 'GSC_SITE_URL':'sc-domain:site-speedup.com',
            'GA4_PROPERTY_ID':'123456', 'GEMINI_API_KEY':PRIVATE}, clear=True))
        self.enterContext(mock.patch.object(socket, 'create_connection', side_effect=AssertionError('No network')))
        self.enterContext(mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('No network')))
        self.credentials = self.enterContext(mock.patch(
            'google.oauth2.service_account.Credentials.from_service_account_info', return_value=object()))

    def test_all_required_values_and_default_models_pass(self):
        envcheck.validate_environment()
        self.credentials.assert_called_once_with(SERVICE_ACCOUNT)

    def test_all_missing_or_whitespace_names_reported_without_values(self):
        for name in ('GCP_SA_KEY','GSC_SITE_URL','GA4_PROPERTY_ID','GEMINI_API_KEY'):
            os.environ[name] = ' \n\t'
        with self.assertRaises(envcheck.OptimizerError) as caught:
            envcheck.validate_environment()
        for name in ('GCP_SA_KEY','GSC_SITE_URL','GA4_PROPERTY_ID','GEMINI_API_KEY'):
            self.assertIn(name,str(caught.exception))
        self.assertNotIn(PRIVATE,str(caught.exception))
        self.credentials.assert_not_called()

    def test_invalid_service_account_shapes_are_suppressed(self):
        for value in ('not-json '+PRIVATE, 'null', '[]', '{}', json.dumps({'type':'authorized_user'}),
                      json.dumps({**SERVICE_ACCOUNT,'private_key':''})):
            with self.subTest(value=value):
                os.environ['GCP_SA_KEY']=value
                with self.assertRaisesRegex(envcheck.OptimizerError,'サービスアカウントJSON') as caught:
                    envcheck.validate_environment()
                self.assertNotIn(PRIVATE,str(caught.exception))

    def test_private_key_parse_error_never_leaks_provider_exception(self):
        self.credentials.side_effect=ValueError(PRIVATE)
        with self.assertRaisesRegex(envcheck.OptimizerError,'値は非表示') as caught:
            envcheck.validate_environment()
        self.assertNotIn(PRIVATE,str(caught.exception))

    def test_ga_property_id_not_measurement_id(self):
        for value in ('', 'G-12345', '１２３４', PRIVATE):
            with self.subTest(value=value):
                os.environ['GA4_PROPERTY_ID']=value
                with self.assertRaises(envcheck.OptimizerError) as caught:
                    envcheck.validate_environment()
                self.assertNotIn(PRIVATE,str(caught.exception))
        os.environ['GA4_PROPERTY_ID']=' properties/123456 '
        envcheck.validate_environment()

    def test_invalid_gsc_property_is_rejected(self):
        os.environ['GSC_SITE_URL']='https://example.invalid/?key='+PRIVATE
        with self.assertRaises(envcheck.OptimizerError) as caught:
            envcheck.validate_environment()
        self.assertNotIn(PRIVATE,str(caught.exception))

    def test_invalid_backend_model_or_lite_fallback_fail_preflight(self):
        for name,value in (('GEMINI_BACKEND',PRIVATE), ('GEMINI_MODEL','bad?key='+PRIVATE),
                           ('GEMINI_FALLBACK_MODELS','gemini-3.5-flash-lite')):
            with self.subTest(name=name), mock.patch.dict(os.environ,{name:value}):
                with self.assertRaises(envcheck.OptimizerError) as caught:
                    envcheck.validate_environment()
                self.assertNotIn(PRIVATE,str(caught.exception))

    def test_probe_requires_only_nonempty_gemini_key(self):
        with mock.patch.dict(os.environ,{'GEMINI_API_KEY':PRIVATE},clear=True):
            envcheck.validate_environment('probe')
        self.credentials.assert_not_called()
        with mock.patch.dict(os.environ,{'GEMINI_API_KEY':' \n'},clear=True):
            with self.assertRaisesRegex(envcheck.OptimizerError,'GEMINI_API_KEY'):
                envcheck.validate_environment('probe')

    def test_cli_errors_are_safe_and_exit_nonzero(self):
        with mock.patch.dict(os.environ,{},clear=True), mock.patch.object(sys,'argv',['preflight']), \
                redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(envcheck.main(),1)
        self.assertIn('::error::',err.getvalue())
        self.assertNotIn(PRIVATE,out.getvalue()+err.getvalue())

    def test_cli_success_prints_no_values(self):
        with mock.patch.object(sys,'argv',['preflight']), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(envcheck.main(),0)
        self.assertIn('PASS',out.getvalue())
        self.assertNotIn(PRIVATE,out.getvalue())


if __name__ == '__main__':
    unittest.main()
