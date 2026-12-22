#!/usr/bin/env python3
"""Send notifications via Feishu webhook (interactive card) or QQ Mail SMTP.

Python 3.9+, standard library only.

Configuration comes from process environment variables or a local .env file
(process environment wins). Secrets are never printed, and failed deliveries
are never retried automatically.

Exit codes:
  0  success (check always returns 0 unless the environment file is unreadable)
  1  at least one delivery attempt failed
  2  invalid arguments, unreadable environment file, or invalid/incomplete config
"""
from __future__ import annotations

import argparse
import json
import os
import re
import smtplib
import ssl
import sys
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from typing import Mapping, Optional, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import SplitResult, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

HTTP_TIMEOUT = 30.0
SMTP_TIMEOUT = 30.0
ERROR_BODY_LIMIT = 64 * 1024
ERROR_DETAIL_MAX = 300
FEISHU_TITLE_MAX = 120
FEISHU_BODY_MAX = 4000
EMAIL_SUBJECT_MAX = 200
EMAIL_SUBJECT_PREFIX = '[通知] '
PLACEHOLDER_PREFIX = 'REPLACE_'

CHANNEL_LABELS = {'feishu': '飞书机器人', 'qq_email': 'QQ 邮箱'}
QQ_KEYS = (
    'QQ_EMAIL_USERNAME',
    'QQ_EMAIL_AUTH_CODE',
    'QQ_EMAIL_FROM',
    'QQ_EMAIL_TO',
    'QQ_EMAIL_SMTP_HOST',
    'QQ_EMAIL_SMTP_PORT',
    'QQ_EMAIL_SMTP_SECURITY',
)
EMAIL_RE = re.compile(r'^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$')
ENV_KEY_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
HOST_RE = re.compile(r'^[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$')


class ConfigError(Exception):
    """Invalid arguments, unreadable environment file, or bad configuration (exit 2)."""


class SendError(Exception):
    """A delivery attempt failed (exit 1). Never retried automatically."""


@dataclass
class Settings:
    env: dict[str, str]
    env_path: Optional[Path]
    env_loaded: bool


@dataclass
class ChannelConfig:
    channel: str
    present: bool
    missing: tuple[str, ...]
    invalid: tuple[str, ...]
    target: str
    values: dict[str, object]

    @property
    def ready(self) -> bool:
        return self.present and not self.missing and not self.invalid


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _unescape_double(value: str) -> str:
    escapes = {'n': '\n', 'r': '\r', 't': '\t', '"': '"', '\\': '\\'}
    return re.sub(r'\\([nrt"\\])', lambda match: escapes[match.group(1)], value)


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines. Full-line '#' comments and optional export are supported."""
    try:
        text = path.read_text(encoding='utf-8-sig')
    except (OSError, UnicodeError):
        raise ConfigError(f'无法读取环境文件（需为 UTF-8）：{path}') from None
    values: dict[str, str] = {}
    for lineno, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('export '):
            line = line[len('export '):].lstrip()
        if '=' not in line:
            raise ConfigError(f'{path.name} 第 {lineno} 行格式错误：应为 KEY=VALUE')
        key, value = line.split('=', 1)
        key = key.strip()
        if not ENV_KEY_RE.fullmatch(key):
            raise ConfigError(f'{path.name} 第 {lineno} 行格式错误：变量名无效')
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            quote = value[0]
            value = value[1:-1]
            if quote == '"':
                value = _unescape_double(value)
        values[key] = value
    return values


def find_env_file(start: Optional[Path] = None) -> Optional[Path]:
    """Find the nearest .env from start (or cwd) walking up to the filesystem root."""
    current = (start or Path.cwd()).resolve()
    for directory in (current, *current.parents):
        candidate = directory / '.env'
        if candidate.is_file():
            return candidate
    return None


def load_settings(
    env_file: Optional[str] = None,
    environ: Optional[Mapping[str, str]] = None,
    cwd: Optional[Path] = None,
) -> Settings:
    """Load .env values without overriding existing process environment variables."""
    env = dict(os.environ if environ is None else environ)
    if env_file:
        path = Path(env_file).expanduser()
        if not path.is_file():
            raise ConfigError(f'环境文件不存在：{env_file}')
        path = path.resolve()
        loaded = True
    else:
        path = find_env_file(cwd)
        loaded = path is not None
    if loaded and path is not None:
        for key, value in parse_env_file(path).items():
            env.setdefault(key, value)
    return Settings(env=env, env_path=path, env_loaded=loaded)


def clean_value(env: Mapping[str, str], key: str) -> str:
    value = (env.get(key) or '').strip()
    if not value or value.startswith(PLACEHOLDER_PREFIX):
        return ''
    return value


def validate_webhook_url(url: str) -> SplitResult:
    if any(ch.isspace() for ch in url):
        raise ConfigError('飞书 Webhook URL 不能包含空白字符')
    parts = urlsplit(url)
    if parts.username or parts.password:
        raise ConfigError('飞书 Webhook URL 不能内嵌用户名或密码')
    if not parts.hostname:
        raise ConfigError('飞书 Webhook URL 缺少主机名')
    if parts.scheme != 'https' and not (
        parts.scheme == 'http' and parts.hostname in ('localhost', '127.0.0.1', '::1')
    ):
        raise ConfigError('飞书 Webhook URL 仅允许 HTTPS（本机测试可用 HTTP）')
    if parts.fragment:
        raise ConfigError('飞书 Webhook URL 不能包含 fragment')
    return parts


def mask_webhook(url: str) -> str:
    parts = urlsplit(url)
    return f'{parts.scheme}://{parts.netloc}/***'


def mask_email(addr: str) -> str:
    local, sep, domain = addr.partition('@')
    if not sep:
        return '***'
    return (local[:1] or '*') + '***@' + domain


def dedupe(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        key = item.lower()
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def inspect_feishu(env: Mapping[str, str]) -> ChannelConfig:
    raw = clean_value(env, 'FEISHU_WEBHOOK_URL')
    if not raw:
        return ChannelConfig('feishu', False, ('FEISHU_WEBHOOK_URL',), (), '', {})
    try:
        parts = validate_webhook_url(raw)
    except ConfigError as exc:
        return ChannelConfig('feishu', True, (), (str(exc),), '', {'webhook_url': raw})
    target = f'{parts.scheme}://{parts.netloc}/***'
    return ChannelConfig('feishu', True, (), (), target, {'webhook_url': raw})


def inspect_qq(env: Mapping[str, str]) -> ChannelConfig:
    username = clean_value(env, 'QQ_EMAIL_USERNAME')
    auth_code = clean_value(env, 'QQ_EMAIL_AUTH_CODE')
    from_raw = clean_value(env, 'QQ_EMAIL_FROM')
    to_raw = clean_value(env, 'QQ_EMAIL_TO')
    host = clean_value(env, 'QQ_EMAIL_SMTP_HOST') or 'smtp.qq.com'
    port_raw = clean_value(env, 'QQ_EMAIL_SMTP_PORT') or '465'
    security_raw = clean_value(env, 'QQ_EMAIL_SMTP_SECURITY').lower()

    present = any(clean_value(env, key) for key in QQ_KEYS)
    missing: list[str] = []
    if not username:
        missing.append('QQ_EMAIL_USERNAME')
    if not auth_code:
        missing.append('QQ_EMAIL_AUTH_CODE')

    invalid: list[str] = []
    if username and not EMAIL_RE.fullmatch(username):
        invalid.append('QQ_EMAIL_USERNAME 不是有效的邮箱地址')
    if from_raw and not EMAIL_RE.fullmatch(from_raw):
        invalid.append('QQ_EMAIL_FROM 不是有效的邮箱地址')

    from_addr = from_raw or username
    recipients: list[str] = []
    if to_raw:
        bad_recipient = False
        for item in to_raw.split(','):
            addr = item.strip()
            if not addr:
                continue
            if not EMAIL_RE.fullmatch(addr):
                invalid.append('QQ_EMAIL_TO 包含无效邮箱地址')
                bad_recipient = True
                break
            recipients.append(addr)
        if not recipients and not bad_recipient:
            invalid.append('QQ_EMAIL_TO 未包含有效收件人')
        recipients = dedupe(recipients)
    elif from_addr:
        recipients = [from_addr]

    try:
        port = int(port_raw)
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        invalid.append('QQ_EMAIL_SMTP_PORT 须为 1–65535 的整数')
        port = 465

    if not HOST_RE.fullmatch(host) or '..' in host:
        invalid.append('QQ_EMAIL_SMTP_HOST 不是有效主机名')

    if security_raw:
        if security_raw not in ('ssl', 'starttls'):
            invalid.append('QQ_EMAIL_SMTP_SECURITY 仅支持 ssl 或 starttls')
            security = 'ssl'
        else:
            security = security_raw
    else:
        security = 'starttls' if port == 587 else 'ssl'

    target = f'{host}:{port}/{security}'
    if recipients:
        target += ' → ' + ', '.join(mask_email(addr) for addr in recipients)

    values: dict[str, object] = {
        'username': username,
        'auth_code': auth_code,
        'from_addr': from_addr,
        'recipients': recipients,
        'host': host,
        'port': port,
        'security': security,
    }
    return ChannelConfig('qq_email', present, tuple(missing), tuple(invalid), target, values)


def describe_problem(cfg: ChannelConfig) -> str:
    parts: list[str] = []
    if cfg.missing:
        parts.append('缺少 ' + ', '.join(cfg.missing))
    parts.extend(cfg.invalid)
    return '；'.join(parts) or '配置不可用'


def format_channel_status(cfg: ChannelConfig) -> str:
    label = CHANNEL_LABELS[cfg.channel]
    if cfg.ready:
        return f'{label}：已就绪（{cfg.target}）'
    if cfg.present:
        if cfg.missing and cfg.invalid:
            state = '配置不完整且无效'
        elif cfg.missing:
            state = '配置不完整'
        else:
            state = '配置无效'
        return f'{label}：{state}（{describe_problem(cfg)}）'
    return f'{label}：未配置（需设置 {", ".join(cfg.missing)}）'


def require_ready(cfg: ChannelConfig) -> ChannelConfig:
    label = CHANNEL_LABELS[cfg.channel]
    if cfg.ready:
        return cfg
    if not cfg.present:
        raise ConfigError(f'{label}未配置（缺少：{", ".join(cfg.missing)}）')
    raise ConfigError(f'{label}配置不完整或无效：{describe_problem(cfg)}')


def select_channels(
    requested: str, feishu: ChannelConfig, qq: ChannelConfig
) -> list[ChannelConfig]:
    if requested == 'feishu':
        return [require_ready(feishu)]
    if requested == 'qq_email':
        return [require_ready(qq)]
    if requested != 'all':
        raise ConfigError('未知渠道：' + str(requested))
    problems: list[str] = []
    ready: list[ChannelConfig] = []
    for cfg in (feishu, qq):
        if cfg.ready:
            ready.append(cfg)
        elif cfg.present:
            problems.append(f'{CHANNEL_LABELS[cfg.channel]}：{describe_problem(cfg)}')
    if problems:
        raise ConfigError('存在配置不完整或无效的渠道：' + '；'.join(problems))
    if not ready:
        raise ConfigError('未配置任何通知渠道；请参考 .env.example 填写 .env，或检查进程环境变量')
    return ready


def local_timestamp() -> str:
    return datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S %z')


def normalize_title(title: str) -> str:
    return re.sub(r'\s+', ' ', title).strip()


def truncate_text(text: str, limit: int, suffix: str = '…') -> str:
    if len(text) <= limit:
        return text
    keep = max(0, limit - len(suffix))
    return text[:keep].rstrip() + suffix


def safe_detail(text: str, limit: int = ERROR_DETAIL_MAX) -> str:
    return truncate_text(re.sub(r'\s+', ' ', text).strip(), limit)


def build_feishu_card(title: str, message: str, timestamp: str) -> dict[str, object]:
    card_title = truncate_text(normalize_title(title), FEISHU_TITLE_MAX)
    if message.strip():
        body = truncate_text(
            message, FEISHU_BODY_MAX, suffix='\n…（正文过长，已截断）'
        )
    else:
        body = '（无正文）'
    note = f'来自 notify skill · {timestamp}'
    return {
        'msg_type': 'interactive',
        'card': {
            'config': {'wide_screen_mode': True},
            'header': {
                'template': 'blue',
                'title': {'tag': 'plain_text', 'content': card_title},
            },
            'elements': [
                {'tag': 'div', 'text': {'tag': 'lark_md', 'content': body}},
                {'tag': 'hr'},
                {
                    'tag': 'note',
                    'elements': [{'tag': 'plain_text', 'content': note}],
                },
            ],
        },
    }


def email_subject(title: str) -> str:
    title_limit = EMAIL_SUBJECT_MAX - len(EMAIL_SUBJECT_PREFIX)
    return EMAIL_SUBJECT_PREFIX + truncate_text(normalize_title(title), title_limit)


def build_email(
    cfg: ChannelConfig, title: str, message: str, timestamp: str
) -> EmailMessage:
    recipients = [str(addr) for addr in cfg.values['recipients']]  # type: ignore[union-attr]
    email_msg = EmailMessage()
    email_msg['Subject'] = email_subject(title)
    email_msg['From'] = str(cfg.values['from_addr'])
    email_msg['To'] = ', '.join(recipients)
    email_msg['Date'] = formatdate(localtime=True)
    email_msg['Message-ID'] = make_msgid()
    prefix = message + '\n\n' if message else ''
    body = prefix + f'---\n时间：{timestamp}\n来源：notify skill\n'
    email_msg.set_content(body, charset='utf-8', cte='base64')
    return email_msg


def extract_feishu_error(body: str) -> str:
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        return ''
    if not isinstance(data, dict):
        return ''
    for key in ('msg', 'StatusMessage', 'message', 'error'):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return safe_detail(value)
    return ''


def post_feishu(webhook_url: str, payload: dict[str, object]) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    req = Request(
        webhook_url,
        data=data,
        headers={'Content-Type': 'application/json; charset=utf-8'},
        method='POST',
    )
    opener = build_opener(NoRedirect())
    try:
        with opener.open(req, timeout=HTTP_TIMEOUT) as response:
            status = getattr(response, 'status', None)
            if status is None:
                status = response.getcode()
            raw = response.read(ERROR_BODY_LIMIT).decode('utf-8', errors='replace')
    except HTTPError as exc:
        try:
            body = exc.read(ERROR_BODY_LIMIT).decode('utf-8', errors='replace')
        except Exception:
            body = ''
        detail = extract_feishu_error(body)
        message = f'飞书 Webhook 返回 HTTP {exc.code}'
        if detail:
            message += f'：{detail}'
        raise SendError(message) from None
    except (URLError, OSError, TimeoutError):
        raise SendError('飞书 Webhook 请求失败或超时（不会自动重试）') from None

    if status is not None and not 200 <= int(status) < 300:
        detail = extract_feishu_error(raw)
        message = f'飞书 Webhook 返回 HTTP {status}'
        if detail:
            message += f'：{detail}'
        raise SendError(message)

    try:
        result = json.loads(raw) if raw.strip() else {}
    except ValueError:
        raise SendError('飞书 Webhook 返回了非 JSON 响应') from None
    if not isinstance(result, dict):
        raise SendError('飞书 Webhook 返回格式异常')
    code = result.get('code', result.get('StatusCode', 0))
    if code not in (0, '0', None):
        detail = result.get('msg') or result.get('StatusMessage') or '未知错误'
        raise SendError(f'飞书 Webhook 返回错误 code={code}：{safe_detail(str(detail))}')


def send_feishu(
    cfg: ChannelConfig, title: str, message: str, timestamp: str
) -> None:
    if not cfg.ready:
        raise SendError('飞书机器人配置未就绪')
    payload = build_feishu_card(title, message, timestamp)
    post_feishu(str(cfg.values['webhook_url']), payload)


def deliver_email(values: Mapping[str, object], email_msg: EmailMessage) -> None:
    host = str(values['host'])
    port = int(values['port'])  # type: ignore[arg-type]
    security = str(values['security'])
    username = str(values['username'])
    auth_code = str(values['auth_code'])
    context = ssl.create_default_context()
    try:
        if security == 'starttls':
            with smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT) as client:
                client.starttls(context=context)
                client.login(username, auth_code)
                client.send_message(email_msg)
        else:
            with smtplib.SMTP_SSL(
                host, port, timeout=SMTP_TIMEOUT, context=context
            ) as client:
                client.login(username, auth_code)
                client.send_message(email_msg)
    except smtplib.SMTPAuthenticationError:
        raise SendError(
            'QQ 邮箱认证失败：请确认 QQ_EMAIL_AUTH_CODE 是 SMTP 授权码，而不是 QQ 登录密码'
        ) from None
    except smtplib.SMTPRecipientsRefused:
        raise SendError('QQ 邮箱拒绝了收件人地址；请检查 QQ_EMAIL_TO') from None
    except smtplib.SMTPSenderRefused:
        raise SendError('QQ 邮箱拒绝了发件人地址；请检查 QQ_EMAIL_FROM') from None
    except smtplib.SMTPException as exc:
        raise SendError('QQ 邮箱 SMTP 发送失败：' + type(exc).__name__) from None
    except (OSError, TimeoutError):
        raise SendError('连接 QQ 邮箱 SMTP 失败或超时（不会自动重试）') from None


def send_qq_email(
    cfg: ChannelConfig, title: str, message: str, timestamp: str
) -> None:
    if not cfg.ready:
        raise SendError('QQ 邮箱配置未就绪')
    email_msg = build_email(cfg, title, message, timestamp)
    deliver_email(cfg.values, email_msg)


def read_message(args: argparse.Namespace) -> str:
    if args.message is not None and args.message_file is not None:
        raise ConfigError('--message 与 --message-file 只能二选一')
    if args.message is not None:
        return args.message
    if args.message_file is not None:
        if args.message_file == '-':
            try:
                return sys.stdin.read()
            except (OSError, UnicodeError):
                raise ConfigError('无法从标准输入读取 UTF-8 消息') from None
        path = Path(args.message_file).expanduser()
        try:
            return path.read_text(encoding='utf-8-sig')
        except (OSError, UnicodeError):
            raise ConfigError(
                f'无法读取消息文件（需为 UTF-8）：{args.message_file}'
            ) from None
    raise ConfigError('缺少消息内容：请使用 --message 或 --message-file')


def describe_dry_run(cfg: ChannelConfig, title: str, message: str) -> str:
    label = CHANNEL_LABELS[cfg.channel]
    if cfg.channel == 'feishu':
        card_title = truncate_text(normalize_title(title), FEISHU_TITLE_MAX)
        extra = ''
        if message.strip() and len(message) > FEISHU_BODY_MAX:
            extra = f'（将截断到 {FEISHU_BODY_MAX} 字符）'
        return (
            f'[dry-run] {label}（交互式卡片）→ {cfg.target}'
            f'｜标题：{card_title}｜正文：{len(message)} 字符{extra}'
        )
    return (
        f'[dry-run] {label}（纯文本邮件）→ {cfg.target}'
        f'｜主题：{email_subject(title)}｜正文：{len(message)} 字符'
    )


def command_check(args: argparse.Namespace) -> int:
    settings = load_settings(args.env_file)
    feishu = inspect_feishu(settings.env)
    qq = inspect_qq(settings.env)
    if settings.env_loaded and settings.env_path is not None:
        print(f'环境文件：{settings.env_path}（已加载；进程环境变量优先）')
    else:
        print('环境文件：未找到（仅使用进程环境变量）')
    print(format_channel_status(feishu))
    print(format_channel_status(qq))
    print('检查完成：未连接网络，未打印任何密钥。')
    return 0


def command_send(args: argparse.Namespace) -> int:
    title = normalize_title(args.title)
    if not title:
        raise ConfigError('--title 不能为空')
    message = read_message(args)
    settings = load_settings(args.env_file)
    feishu = inspect_feishu(settings.env)
    qq = inspect_qq(settings.env)
    channels = select_channels(args.channel, feishu, qq)
    timestamp = local_timestamp()

    if args.dry_run:
        print('发送预览（dry-run，不联网，不重试）：')
        for cfg in channels:
            print('  ' + describe_dry_run(cfg, title, message))
        return 0

    print('发送结果（不自动重试）：')
    all_ok = True
    for cfg in channels:
        label = CHANNEL_LABELS[cfg.channel]
        try:
            if cfg.channel == 'feishu':
                send_feishu(cfg, title, message, timestamp)
            else:
                send_qq_email(cfg, title, message, timestamp)
        except SendError as exc:
            all_ok = False
            print(f'  [失败] {label}：{exc}')
        else:
            print(f'  [成功] {label}：已发送至 {cfg.target}')
    return 0 if all_ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='notify.py',
        description='发送通知到飞书自定义机器人（交互式卡片）或 QQ 邮箱（SMTP 授权码）。',
    )
    sub = parser.add_subparsers(dest='command', required=True)

    check_parser = sub.add_parser(
        'check', help='检查配置状态（不联网、不打印密钥）'
    )
    check_parser.add_argument(
        '--env-file', help='指定 .env 文件；默认从当前目录向上查找'
    )

    send_parser = sub.add_parser('send', help='发送通知（不自动重试）')
    send_parser.add_argument('--title', required=True, help='通知标题')
    content = send_parser.add_mutually_exclusive_group(required=True)
    content.add_argument('--message', help='消息正文')
    content.add_argument(
        '--message-file',
        help='从 UTF-8 文本文件读取正文；使用 - 从标准输入读取',
    )
    send_parser.add_argument(
        '--channel',
        choices=('all', 'feishu', 'qq_email'),
        default='all',
        help='发送渠道：all（默认，所有已完整配置的渠道）、feishu、qq_email',
    )
    send_parser.add_argument(
        '--dry-run', action='store_true', help='只校验配置并预览，不联网'
    )
    send_parser.add_argument(
        '--env-file', help='指定 .env 文件；默认从当前目录向上查找'
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == 'check':
            return command_check(args)
        if args.command == 'send':
            return command_send(args)
        raise ConfigError('未知命令')
    except ConfigError as exc:
        print(f'错误：{exc}', file=sys.stderr)
        return 2
    except SendError as exc:
        print(f'错误：{exc}', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('已中断', file=sys.stderr)
        return 130


if __name__ == '__main__':
    sys.exit(main())
