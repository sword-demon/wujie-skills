"""Offline tests for notify.py. No network."""

from __future__ import annotations

import importlib.util
import io
import json
import smtplib
import sys
import unittest
from email.message import EmailMessage
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
from urllib.error import HTTPError, URLError

SCRIPT = Path(__file__).with_name('notify.py')
SPEC = importlib.util.spec_from_file_location('notify_under_test', SCRIPT)
assert SPEC and SPEC.loader
notify = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = notify
SPEC.loader.exec_module(notify)


class FakeResponse:
    def __init__(self, status: int, body: str):
        self.status = status
        self._body = body.encode('utf-8')

    def read(self, _limit: int = -1) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class FakeOpener:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.requests = []
        self.timeout = None

    def open(self, req, timeout=None):
        self.requests.append(req)
        self.timeout = timeout
        if self.error is not None:
            raise self.error
        return self.response


class FakeSMTP:
    instances: list['FakeSMTP'] = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.context = context
        self.tls_context = None
        self.logged = None
        self.sent = None
        self.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def starttls(self, context=None):
        self.tls_context = context

    def login(self, username, auth_code):
        self.logged = (username, auth_code)

    def send_message(self, message):
        self.sent = message


def write_env(directory: Path, text: str) -> Path:
    path = directory / '.env'
    path.write_text(text, encoding='utf-8')
    return path


class ParseEnvTests(unittest.TestCase):
    def test_comments_export_and_quotes(self):
        with TemporaryDirectory() as raw:
            path = write_env(
                Path(raw),
                '# comment\n'
                'export FEISHU_WEBHOOK_URL="https://example.com/hook"\n'
                "QQ_EMAIL_TO='a@qq.com, b@qq.com'\n"
                'NOTE="line\\nbreak"\n',
            )
            values = notify.parse_env_file(path)
        self.assertEqual(values['FEISHU_WEBHOOK_URL'], 'https://example.com/hook')
        self.assertEqual(values['QQ_EMAIL_TO'], 'a@qq.com, b@qq.com')
        self.assertEqual(values['NOTE'], 'line\nbreak')

    def test_bad_line(self):
        with TemporaryDirectory() as raw:
            path = write_env(Path(raw), 'NOT A LINE\n')
            with self.assertRaises(notify.ConfigError):
                notify.parse_env_file(path)


class SettingsTests(unittest.TestCase):
    def test_process_env_wins_and_walks_upward(self):
        with TemporaryDirectory() as raw:
            root = Path(raw)
            write_env(root, 'FEISHU_WEBHOOK_URL=https://file.example/hook\nNAME=from-file\n')
            child = root / 'nested'
            child.mkdir()
            settings = notify.load_settings(
                environ={'FEISHU_WEBHOOK_URL': 'https://proc.example/hook'},
                cwd=child,
            )
        self.assertEqual(settings.env['FEISHU_WEBHOOK_URL'], 'https://proc.example/hook')
        self.assertEqual(settings.env['NAME'], 'from-file')
        self.assertEqual(settings.env_path, (root / '.env').resolve())

    def test_placeholder_is_missing(self):
        env = {'FEISHU_WEBHOOK_URL': 'REPLACE_WITH_FEISHU_WEBHOOK_URL'}
        cfg = notify.inspect_feishu(env)
        self.assertFalse(cfg.present)
        self.assertFalse(cfg.ready)

    def test_explicit_missing_file(self):
        with self.assertRaises(notify.ConfigError):
            notify.load_settings(env_file='does-not-exist.env', environ={})


class FeishuConfigTests(unittest.TestCase):
    def test_https_and_localhost_http(self):
        ok = notify.inspect_feishu({'FEISHU_WEBHOOK_URL': 'https://open.feishu.cn/open-apis/bot/v2/hook/abc'})
        self.assertTrue(ok.ready)
        self.assertEqual(ok.target, 'https://open.feishu.cn/***')
        local = notify.inspect_feishu({'FEISHU_WEBHOOK_URL': 'http://127.0.0.1:9/hook'})
        self.assertTrue(local.ready)

    def test_rejects_userinfo_and_http_public(self):
        userinfo = notify.inspect_feishu({'FEISHU_WEBHOOK_URL': 'https://user:secret@open.feishu.cn/hook'})
        public = notify.inspect_feishu({'FEISHU_WEBHOOK_URL': 'http://open.feishu.cn/hook'})
        self.assertTrue(userinfo.invalid)
        self.assertTrue(public.invalid)


class QqConfigTests(unittest.TestCase):
    def base(self, **extra):
        env = {
            'QQ_EMAIL_USERNAME': 'User@qq.com',
            'QQ_EMAIL_AUTH_CODE': 'auth-secret',
        }
        env.update(extra)
        return notify.inspect_qq(env)

    def test_defaults_ssl_and_self_recipient(self):
        cfg = self.base()
        self.assertTrue(cfg.ready)
        self.assertEqual(cfg.values['port'], 465)
        self.assertEqual(cfg.values['security'], 'ssl')
        self.assertEqual(cfg.values['recipients'], ['User@qq.com'])
        self.assertIn('u***@qq.com', cfg.target.lower())

    def test_starttls_587_and_deduped_recipients(self):
        cfg = self.base(QQ_EMAIL_SMTP_PORT='587', QQ_EMAIL_TO='A@qq.com, a@qq.com, b@qq.com')
        self.assertEqual(cfg.values['security'], 'starttls')
        self.assertEqual(cfg.values['recipients'], ['A@qq.com', 'b@qq.com'])

    def test_partial_config_is_present_but_not_ready(self):
        cfg = notify.inspect_qq({'QQ_EMAIL_SMTP_HOST': 'smtp.qq.com'})
        self.assertTrue(cfg.present)
        self.assertIn('QQ_EMAIL_USERNAME', cfg.missing)
        self.assertIn('QQ_EMAIL_AUTH_CODE', cfg.missing)


class ChannelSelectionTests(unittest.TestCase):
    def test_all_skips_unconfigured_and_rejects_partial(self):
        feishu = notify.inspect_feishu({'FEISHU_WEBHOOK_URL': 'https://open.feishu.cn/hook'})
        empty = notify.inspect_qq({})
        selected = notify.select_channels('all', feishu, empty)
        self.assertEqual([item.channel for item in selected], ['feishu'])
        partial = notify.inspect_qq({'QQ_EMAIL_USERNAME': 'a@qq.com'})
        with self.assertRaises(notify.ConfigError):
            notify.select_channels('all', feishu, partial)

    def test_none_configured(self):
        with self.assertRaises(notify.ConfigError):
            notify.select_channels('all', notify.inspect_feishu({}), notify.inspect_qq({}))


class PayloadTests(unittest.TestCase):
    def test_card_shape_and_truncation(self):
        card = notify.build_feishu_card('  标题   有空格  ', 'x' * 4005, '2026-01-01 00:00:00 +0800')
        self.assertEqual(card['msg_type'], 'interactive')
        inner = card['card']
        self.assertTrue(inner['config']['wide_screen_mode'])
        self.assertEqual(inner['header']['template'], 'blue')
        self.assertEqual(inner['header']['title']['content'], '标题 有空格')
        body = inner['elements'][0]['text']['content']
        self.assertLessEqual(len(body), notify.FEISHU_BODY_MAX)
        self.assertTrue(body.endswith('…（正文过长，已截断）'))
        self.assertEqual(inner['elements'][1]['tag'], 'hr')
        self.assertIn('notify skill', inner['elements'][2]['elements'][0]['content'])

    def test_subject_limit(self):
        subject = notify.email_subject('题' * 500)
        self.assertLessEqual(len(subject), notify.EMAIL_SUBJECT_MAX)
        self.assertTrue(subject.startswith(notify.EMAIL_SUBJECT_PREFIX))

    def test_email_is_plain_text(self):
        cfg = notify.inspect_qq({
            'QQ_EMAIL_USERNAME': 'a@qq.com',
            'QQ_EMAIL_AUTH_CODE': 'secret',
            'QQ_EMAIL_TO': 'b@qq.com',
        })
        message = notify.build_email(cfg, '你好', '正文', '2026-01-01 00:00:00 +0800')
        self.assertIsInstance(message, EmailMessage)
        self.assertEqual(message.get_content_type(), 'text/plain')
        text = message.get_content()
        self.assertIn('正文', text)
        self.assertIn('来源：notify skill', text)


class HttpTests(unittest.TestCase):
    def post(self, response=None, error=None):
        opener = FakeOpener(response, error)
        with mock.patch.object(notify, 'build_opener', return_value=opener):
            notify.post_feishu('https://open.feishu.cn/hook/secret', {'msg_type': 'interactive'})
        self.assertEqual(opener.requests[0].get_method(), 'POST')
        self.assertEqual(opener.timeout, notify.HTTP_TIMEOUT)
        body = json.loads(opener.requests[0].data.decode('utf-8'))
        self.assertEqual(body['msg_type'], 'interactive')

    def test_success_shapes(self):
        for body in ('{"code":0}', '{"StatusCode":0}', '{"code":"0"}', '{}', ''):
            self.post(FakeResponse(200, body))

    def test_business_error_non_json_and_transport(self):
        with self.assertRaises(notify.SendError):
            self.post(FakeResponse(200, '{"code":19001,"msg":"bad hook"}'))
        with self.assertRaises(notify.SendError):
            self.post(FakeResponse(200, 'not-json'))
        http_error = HTTPError(
            'https://open.feishu.cn/hook', 400, 'Bad', hdrs=None, fp=io.BytesIO(b'{"msg":"nope"}')
        )
        with self.assertRaises(notify.SendError) as caught:
            self.post(error=http_error)
        self.assertIn('HTTP 400', str(caught.exception))
        with self.assertRaises(notify.SendError):
            self.post(error=URLError('down'))


class SmtpTests(unittest.TestCase):
    def setUp(self):
        FakeSMTP.instances = []

    def deliver(self, security: str, port: int):
        cfg = notify.inspect_qq({
            'QQ_EMAIL_USERNAME': 'a@qq.com',
            'QQ_EMAIL_AUTH_CODE': 'auth-secret',
            'QQ_EMAIL_SMTP_PORT': str(port),
            'QQ_EMAIL_SMTP_SECURITY': security,
        })
        email_msg = notify.build_email(cfg, '标题', '正文', '2026-01-01 00:00:00 +0800')

        class Plain(FakeSMTP):
            kind = 'smtp'

        class Secure(FakeSMTP):
            kind = 'smtp_ssl'

        with mock.patch.object(smtplib, 'SMTP', Plain), mock.patch.object(smtplib, 'SMTP_SSL', Secure):
            notify.deliver_email(cfg.values, email_msg)
        self.assertEqual(len(FakeSMTP.instances), 1)
        client = FakeSMTP.instances[0]
        self.assertEqual(client.kind, 'smtp' if security == 'starttls' else 'smtp_ssl')
        self.assertEqual(client.logged, ('a@qq.com', 'auth-secret'))
        self.assertIs(client.sent, email_msg)
        if security == 'starttls':
            self.assertIsNotNone(client.tls_context)
        else:
            self.assertIsNone(client.tls_context)

    def test_ssl_and_starttls(self):
        self.deliver('ssl', 465)
        FakeSMTP.instances = []
        self.deliver('starttls', 587)

    def test_auth_error_mentions_auth_code_not_secret(self):
        cfg = notify.inspect_qq({
            'QQ_EMAIL_USERNAME': 'a@qq.com',
            'QQ_EMAIL_AUTH_CODE': 'auth-secret',
        })
        email_msg = notify.build_email(cfg, '标题', '正文', 'ts')

        class Denied(FakeSMTP):
            def login(self, username, auth_code):
                raise smtplib.SMTPAuthenticationError(535, b'auth failed')

        with mock.patch.object(smtplib, 'SMTP_SSL', Denied):
            with self.assertRaises(notify.SendError) as caught:
                notify.deliver_email(cfg.values, email_msg)
        text = str(caught.exception)
        self.assertIn('授权码', text)
        self.assertNotIn('auth-secret', text)


class CommandTests(unittest.TestCase):
    def env_file(self, directory: Path) -> Path:
        return write_env(
            directory,
            'FEISHU_WEBHOOK_URL=https://open.feishu.cn/open-apis/bot/v2/hook/super-secret\n'
            'QQ_EMAIL_USERNAME=alice@qq.com\n'
            'QQ_EMAIL_AUTH_CODE=super-secret-code\n',
        )

    def test_check_masks_secrets(self):
        with TemporaryDirectory() as raw:
            path = self.env_file(Path(raw))
            stdout = io.StringIO()
            with mock.patch('sys.stdout', stdout):
                code = notify.main(['check', '--env-file', str(path)])
        text = stdout.getvalue()
        self.assertEqual(code, 0)
        self.assertIn('https://open.feishu.cn/***', text)
        self.assertIn('a***@qq.com', text)
        self.assertNotIn('super-secret', text)
        self.assertNotIn('super-secret-code', text)

    def test_dry_run_does_not_touch_network(self):
        with TemporaryDirectory() as raw:
            path = self.env_file(Path(raw))

            def explode(*_args, **_kwargs):
                raise AssertionError('network should not be used')

            with mock.patch.object(notify, 'post_feishu', explode), mock.patch.object(
                notify, 'deliver_email', explode
            ):
                code = notify.main([
                    'send', '--title', '测试', '--message', '你好',
                    '--dry-run', '--env-file', str(path),
                ])
        self.assertEqual(code, 0)

    def test_partial_failure_returns_one(self):
        with TemporaryDirectory() as raw:
            path = self.env_file(Path(raw))
            with mock.patch.object(notify, 'send_feishu', side_effect=notify.SendError('飞书失败')), \
                    mock.patch.object(notify, 'send_qq_email', return_value=None):
                code = notify.main([
                    'send', '--title', '测试', '--message', '你好', '--env-file', str(path),
                ])
        self.assertEqual(code, 1)

    def test_example_file_is_unconfigured(self):
        example = Path(__file__).resolve().parents[3] / '.env.example'
        stdout = io.StringIO()
        with mock.patch('sys.stdout', stdout):
            code = notify.main(['check', '--env-file', str(example)])
        text = stdout.getvalue()
        self.assertEqual(code, 0)
        self.assertIn('未配置', text)
        self.assertNotIn('REPLACE_WITH', text)


if __name__ == '__main__':
    unittest.main()
