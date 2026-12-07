#!/usr/bin/env python3
"""Portable image API client, Python 3.9+, standard library only.

Exactly one POST per generate/edit invocation. Resume only polls/downloads.
Secrets are obtained from one named environment variable, never persisted.
"""
import argparse
import base64
import hashlib
import json
import os
import re
import socket
import sys
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

from common import image_info, read_image, write_json

MAX_BODY = 128 * 1024 * 1024
TOKEN = re.compile(r'\$\{([a-z_]+)\}')


class ApiError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def url_check(url):
    parts = urlsplit(url)
    if parts.username or parts.password or not parts.hostname:
        raise ApiError('URL必须有主机名且不能内嵌凭据')
    if parts.scheme != 'https' and not (parts.scheme == 'http' and parts.hostname in ('localhost', '127.0.0.1', '::1')):
        raise ApiError('仅允许HTTPS或本机HTTP接口')
    if parts.fragment:
        raise ApiError('URL不能带fragment')
    return parts


def at(value, path, default=None):
    try:
        for part in path.split('.') if path else []:
            value = value[int(part)] if isinstance(value, list) else value[part]
        return value
    except (KeyError, IndexError, TypeError, ValueError):
        return default


def render(value, variables):
    if isinstance(value, dict):
        return {key: render(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [render(item, variables) for item in value]
    if not isinstance(value, str):
        return value
    exact = TOKEN.fullmatch(value)
    if exact:
        if exact[1] not in variables:
            raise ApiError('未知模板变量：' + exact[1])
        return variables[exact[1]]
    def sub(match):
        name = match[1]
        if name not in variables or isinstance(variables[name], (dict, list)):
            raise ApiError('模板变量缺失或不能嵌入字符串：' + name)
        return str(variables[name])
    return TOKEN.sub(sub, value)


def load_config(path):
    raw = Path(path).read_bytes()
    cfg = json.loads(raw)
    if re.search(r'REPLACE_[A-Z0-9_]+', raw.decode('utf-8')):
        raise ApiError('配置仍有REPLACE_占位符；先按厂商文档填写')
    if cfg.get('protocol') not in ('openai-images', 'gemini', 'generic-json'):
        raise ApiError('protocol应为openai-images、gemini或generic-json')
    if not cfg.get('model'):
        raise ApiError('配置缺少model')
    endpoint = cfg.get('base_url') or cfg.get('requests', {}).get('generate', {}).get('url')
    if not endpoint:
        raise ApiError('配置缺少base_url或requests.generate.url')
    url_check(endpoint)
    for header in cfg.get('headers', {}):
        if header.lower() in ('authorization', 'x-key', 'x-goog-api-key', 'api-key', 'x-api-key'):
            raise ApiError('密钥请求头必须通过auth.env配置，不能写入headers')
    auth = cfg.get('auth')
    if auth and (not auth.get('env') or not auth.get('header')):
        raise ApiError('auth需要env与header')
    poll = cfg.get('poll')
    if poll:
        if not poll.get('status_path') or not poll.get('success') or not (poll.get('url_path') or (poll.get('url_template') and poll.get('id_path'))):
            raise ApiError('poll缺少状态、成功状态或任务URL映射')
        if not 0.1 <= float(poll.get('interval', 3)) <= 60:
            raise ApiError('轮询间隔须为0.1至60秒')
    if cfg['protocol'] == 'generic-json':
        if not cfg.get('result') or 'items_path' not in cfg['result']:
            raise ApiError('generic-json需要result.items_path及图片字段映射')
        if not any(key in cfg['result'] for key in ('url_path', 'base64_path')):
            raise ApiError('result需要url_path或base64_path')
        for spec in cfg.get('requests', {}).values():
            url_check(render(spec['url'], {'model': quote(cfg['model'], safe='/-')}))
            if not isinstance(spec.get('body'), dict):
                raise ApiError('JSON请求需要body对象')
    timeout = float(cfg.get('timeout', 120))
    if not 1 <= timeout <= 900:
        raise ApiError('timeout须为1至900秒')
    cfg['_fingerprint'] = hashlib.sha256(raw).hexdigest()
    return cfg


def auth_headers(cfg, url, enabled=True):
    headers = dict(cfg.get('headers', {})) if enabled else {}
    if enabled and cfg.get('auth'):
        source = cfg.get('base_url') or cfg['requests']['generate']['url']
        origin = url_check(source).netloc
        allowed = set(cfg.get('credential_hosts', [])) | {origin}
        if url_check(url).netloc not in allowed:
            raise ApiError('拒绝把密钥发送到未配置的任务域名；核对credential_hosts')
        auth = cfg['auth']
        key = os.environ.get(auth['env'])
        if not key:
            raise ApiError('本地环境变量未设置：' + auth['env'])
        headers[auth['header']] = auth.get('prefix', '') + key
    return headers


def request(url, cfg, method='GET', body=None, content_type=None, authenticated=True, binary=False):
    url_check(url)
    headers = auth_headers(cfg, url, authenticated)
    if content_type:
        headers['Content-Type'] = content_type
    req = Request(url, data=body, headers=headers, method=method)
    # Never follow redirects with credentials. Downloads also require final URLs.
    try:
        with build_opener(NoRedirect()).open(req, timeout=float(cfg.get('timeout', 120))) as response:
            data = response.read(MAX_BODY + 1)
    except HTTPError as exc:
        raise ApiError('HTTP ' + str(exc.code) + '；检查端点、权限及参数，响应正文不输出以避免泄露凭据') from None
    except (URLError, TimeoutError, socket.timeout):
        raise ApiError('请求超时或网络异常；POST状态可能未知，禁止直接重发') from None
    if len(data) > MAX_BODY:
        raise ApiError('响应超过128MiB限制')
    if binary:
        return data
    try:
        response = json.loads(data)
    except (ValueError, UnicodeError):
        raise ApiError('接口没有返回有效JSON，不能把该响应当作图片') from None
    if not isinstance(response, dict):
        raise ApiError('接口JSON根节点应为对象')
    if response.get('error'):
        raise ApiError('服务商返回错误；查看供应商控制台，客户端不回显原始响应')
    return response


def multipart(fields, images, image_field='image[]'):
    boundary = 'wallpaper-' + uuid.uuid4().hex
    parts = []
    for key, value in fields.items():
        if not re.fullmatch(r'[\w\[\]-]+', key):
            raise ApiError('非法multipart字段名')
        if isinstance(value, bool):
            value = str(value).lower()
        elif isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        parts.append(('--' + boundary + '\r\nContent-Disposition: form-data; name="' + key + '"\r\n\r\n' + str(value) + '\r\n').encode('utf-8'))
    if not re.fullmatch(r'[\w\[\]-]+', image_field):
        raise ApiError('非法image_field')
    for index, (data, info) in enumerate(images):
        head = '--' + boundary + '\r\nContent-Disposition: form-data; name="' + image_field + '"; filename="input-' + str(index + 1) + info['extension'] + '"\r\nContent-Type: ' + info['mime'] + '\r\n\r\n'
        parts.extend((head.encode(), data, b'\r\n'))
    parts.append(('--' + boundary + '--\r\n').encode())
    return b''.join(parts), 'multipart/form-data; boundary=' + boundary


def prepare(cfg, args):
    prompt = Path(args.prompt_file).read_text(encoding='utf-8').strip()
    if not prompt:
        raise ApiError('提示词文件为空')
    negative = Path(args.negative_file).read_text(encoding='utf-8').strip() if args.negative_file else ''
    images = [read_image(path) for path in args.image]
    urls = list(args.image_url)
    for url in urls:
        url_check(url)
    if args.command == 'edit' and not (images or urls):
        raise ApiError('编辑须提供--image或--image-url，不能降级成纯文生图')
    protocol = cfg['protocol']
    params = dict(cfg.get('parameters', {}))
    if any(key in params for key in ('prompt', 'model', 'image', 'contents', 'stream', 'n')):
        raise ApiError('parameters不能覆盖核心输入、stream或n；默认单图非流式')
    if protocol != 'generic-json' and negative:
        prompt += '\n避免：' + negative
    if protocol == 'openai-images':
        if urls:
            raise ApiError('multipart适配器需要本地图片；远程图请由Agent下载或使用JSON接口')
        fields = {'model': cfg['model'], 'prompt': prompt, 'n': 1, **params}
        suffix = '/images/edits' if images else '/images/generations'
        url = cfg['base_url'].rstrip('/') + suffix
        if images:
            body, content_type = multipart(fields, images, cfg.get('image_field', 'image[]'))
        else:
            body, content_type = json.dumps(fields, ensure_ascii=False).encode(), 'application/json'
    elif protocol == 'gemini':
        if urls:
            raise ApiError('Gemini适配器需要本地图片作为inlineData')
        parts = [{'text': prompt}]
        parts.extend({'inlineData': {'mimeType': info['mime'], 'data': base64.b64encode(data).decode()}} for data, info in images)
        payload = {'contents': [{'role': 'user', 'parts': parts}], 'generationConfig': {'responseModalities': ['TEXT', 'IMAGE'], **params}}
        url = cfg['base_url'].rstrip('/') + '/models/' + quote(cfg['model'], safe='') + ':generateContent'
        body, content_type = json.dumps(payload, ensure_ascii=False).encode(), 'application/json'
    else:
        spec = cfg.get('requests', {}).get(args.command)
        if not spec:
            raise ApiError('配置不支持本操作；需要requests.' + args.command)
        data_uris = ['data:' + info['mime'] + ';base64,' + base64.b64encode(data).decode() for data, info in images]
        variables = {'prompt': prompt, 'negative_prompt': negative, 'model': cfg['model'], 'images_data': data_uris,
                     'images_urls': urls, 'first_image_data': data_uris[0] if data_uris else None,
                     'first_image_url': urls[0] if urls else None, 'n': 1, **cfg.get('variables', {})}
        used = set(TOKEN.findall(json.dumps(spec['body'])))
        if images and not (used & {'images_data', 'first_image_data'}):
            raise ApiError('请求模板不会发送本地参考图；请配置图像字段，不可静默忽略')
        if urls and not (used & {'images_urls', 'first_image_url'}):
            raise ApiError('请求模板不会发送参考图URL；请配置图像字段')
        if ('first_image_data' in used and len(images) > 1 and 'images_data' not in used) or ('first_image_url' in used and len(urls) > 1 and 'images_urls' not in used):
            raise ApiError('模板仅使用首图，不能悄悄忽略其他输入图')
        required = set(spec.get('required_variables', []))
        if any(variables.get(name) is None or variables.get(name) == [] for name in required):
            raise ApiError('请求缺少必需模板变量/图像输入')
        # Core variables cannot be overridden through variables.
        for key in ('prompt', 'negative_prompt', 'model', 'images_data', 'images_urls', 'first_image_data', 'first_image_url', 'n'):
            if key in cfg.get('variables', {}):
                raise ApiError('variables不能覆盖核心输入变量：' + key)
        url = render(spec['url'], {'model': quote(cfg['model'], safe='/-')})
        payload = render(spec['body'], variables)
        # Optional top-level inputs can be absent for text-only generation.
        # Nonempty reference fields are never removed.
        for key in spec.get('optional_fields', []):
            if payload.get(key) is None or payload.get(key) == []:
                payload.pop(key, None)
        body, content_type = json.dumps(payload, ensure_ascii=False).encode(), 'application/json'
    url_check(url)
    return url, body, content_type


def extract(cfg, response):
    if cfg['protocol'] == 'gemini':
        rows = []
        for candidate in response.get('candidates', []):
            for part in candidate.get('content', {}).get('parts', []):
                item = part.get('inlineData') or part.get('inline_data')
                if item:
                    rows.append(('base64', item['data']))
        return rows
    spec = cfg.get('result', {'items_path': 'data', 'base64_path': 'b64_json', 'url_path': 'url'})
    rows = at(response, spec['items_path'])
    if rows is None:
        return []
    rows = rows if isinstance(rows, list) else [rows]
    result = []
    for row in rows:
        b64 = at(row, spec['base64_path']) if 'base64_path' in spec else None
        url = at(row, spec['url_path']) if 'url_path' in spec else None
        if b64:
            result.append(('base64', b64))
        elif url:
            result.append(('url', url))
    return result


def poll_result(cfg, receipt, receipt_path, response=None, wait_seconds=45):
    poll = cfg.get('poll')
    if not poll:
        if response is None:
            raise ApiError('同步接口无法恢复未知POST；请查询供应商控制台')
        return response
    if response is not None:
        identifier = at(response, poll.get('id_path', '')) if poll.get('id_path') else None
        poll_url = at(response, poll['url_path']) if poll.get('url_path') else None
        if not poll_url and identifier:
            poll_url = poll['url_template'].replace('${task_id}', quote(str(identifier), safe=''))
        result_url = at(response, poll['result_url_path']) if poll.get('result_url_path') else None
        if poll_url:
            url_check(poll_url)
            receipt.update({'poll_url': poll_url, 'task_id': identifier, 'result_url': result_url, 'status': 'submitted'})
            write_json(receipt_path, receipt)
    deadline = time.monotonic() + wait_seconds
    while True:
        if response is not None:
            status = at(response, poll['status_path'])
            if status in poll.get('failure', []):
                receipt['status'] = 'failed'
                write_json(receipt_path, receipt)
                raise ApiError('生图任务失败或取消；不会自动重新提交')
            if status in poll['success']:
                if poll.get('result_url_path'):
                    result_url = at(response, poll['result_url_path']) or receipt.get('result_url')
                    if not result_url:
                        raise ApiError('任务完成但缺少结果URL')
                    return request(result_url, cfg, authenticated=poll.get('auth', True))
                return response
        if not receipt.get('poll_url'):
            raise ApiError('异步响应缺少任务URL/ID，无法安全恢复；不要重发POST')
        if time.monotonic() >= deadline:
            receipt['status'] = 'pending'
            write_json(receipt_path, receipt)
            return None
        # Bound individual sleeps so calling agents can keep communicating.
        time.sleep(min(float(poll.get('interval', 3)), max(0, deadline - time.monotonic())))
        if time.monotonic() >= deadline:
            response = None
            continue
        response = request(receipt['poll_url'], cfg, authenticated=poll.get('auth', True))


def save_result(cfg, response, directory, receipt, receipt_path):
    rows = extract(cfg, response)
    if not rows:
        raise ApiError('没有返回图片；可能拒绝、仅文本或字段映射有误，不算生成成功')
    saved = []
    for index, (kind, value) in enumerate(rows):
        if kind == 'url' and isinstance(value, str) and value.startswith('data:'):
            kind = 'base64'
        if kind == 'url':
            # No API headers or credentials are ever sent to image/CDN URLs.
            data = request(value, cfg, authenticated=False, binary=True)
        else:
            if not isinstance(value, str):
                raise ApiError('图片base64字段必须为字符串')
            if value.startswith('data:'):
                if ';base64,' not in value:
                    raise ApiError('不支持非base64的data URI')
                value = value.split(';base64,', 1)[1]
            try:
                data = base64.b64decode(value, validate=True)
            except ValueError:
                raise ApiError('图片base64无效') from None
        info = image_info(data)
        target = directory / ('wallpaper-' + str(index + 1).zfill(2) + info['extension'])
        if target.exists():
            if target.read_bytes() != data:
                raise ApiError('已存在不同内容的输出文件，拒绝覆盖')
        else:
            with target.open('xb') as handle:
                handle.write(data)
        saved.append({'file': target.name, **info})
    receipt.update({'status': 'completed', 'outputs': saved, 'actual_count': len(saved)})
    write_json(receipt_path, receipt)
    write_json(directory / 'result.json', {'protocol': cfg['protocol'], 'model': cfg['model'], 'outputs': saved})
    return {'status': 'completed', 'outputs': [{'path': str((directory / item['file']).resolve()), **item} for item in saved]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest='command', required=True)
    for mode in ('generate', 'edit', 'check', 'resume'):
        sub = subs.add_parser(mode)
        sub.add_argument('--config', required=True)
        if mode in ('generate', 'edit'):
            sub.add_argument('--prompt-file', required=True)
            sub.add_argument('--negative-file')
            sub.add_argument('--image', action='append', default=[])
            sub.add_argument('--image-url', action='append', default=[])
            sub.add_argument('--out-dir', required=True)
            sub.add_argument('--dry-run', action='store_true')
        if mode == 'resume':
            sub.add_argument('--receipt', required=True)
        if mode != 'check':
            sub.add_argument('--wait-seconds', type=float, default=45)
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    if args.command == 'check':
        auth = cfg.get('auth', {})
        return {'status': 'config_valid', 'protocol': cfg['protocol'], 'model': cfg['model'],
                'key_env': auth.get('env'), 'key_is_set': bool(os.environ.get(auth.get('env', ''))),
                'network_called': False}
    if not 0 <= args.wait_seconds <= 60:
        raise ApiError('wait-seconds须为0至60；待完成任务用resume继续')
    if args.command == 'resume':
        receipt_path = Path(args.receipt).resolve()
        directory = receipt_path.parent
        receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
        if receipt.get('config_fingerprint') != cfg['_fingerprint']:
            raise ApiError('恢复须使用提交时相同配置，防止任务/域名/模型错配')
        if receipt.get('status') == 'completed':
            return {'status': 'already_completed', 'receipt': str(receipt_path), 'outputs': receipt.get('outputs', [])}
        if receipt.get('status') == 'failed':
            raise ApiError('任务已失败；resume不会再次提交')
        response = poll_result(cfg, receipt, receipt_path, wait_seconds=args.wait_seconds)
    else:
        url, body, content_type = prepare(cfg, args)
        if args.dry_run:
            return {'status': 'dry_run', 'protocol': cfg['protocol'], 'model': cfg['model'],
                    'operation': args.command, 'endpoint_host': url_check(url).netloc,
                    'content_type': content_type.split(';')[0], 'input_image_count': len(args.image) + len(args.image_url),
                    'payload_bytes': len(body), 'network_called': False}
        # Check credentials before creating a directory or submitting anything.
        auth_headers(cfg, url)
        directory = Path(args.out_dir).resolve()
        directory.mkdir(parents=True, exist_ok=False)
        receipt_path = directory / 'task.json'
        receipt = {'status': 'post_started', 'config_fingerprint': cfg['_fingerprint'],
                   'protocol': cfg['protocol'], 'model': cfg['model'], 'operation': args.command}
        write_json(receipt_path, receipt)
        (directory / 'prompt.txt').write_text(Path(args.prompt_file).read_text(encoding='utf-8'), encoding='utf-8')
        if args.negative_file:
            (directory / 'negative.txt').write_text(Path(args.negative_file).read_text(encoding='utf-8'), encoding='utf-8')
        # Deliberately no automatic retries, including HTTP 429/5xx/timeouts.
        response = request(url, cfg, method='POST', body=body, content_type=content_type)
        response = poll_result(cfg, receipt, receipt_path, response, args.wait_seconds)
    if response is None:
        return {'status': 'pending', 'receipt': str(receipt_path), 'next_action': 'resume; do not resubmit'}
    return save_result(cfg, response, directory, receipt, receipt_path)


if __name__ == '__main__':
    try:
        print(json.dumps(main(), ensure_ascii=False, indent=2))
    except (ApiError, ValueError, KeyError, OSError) as exc:
        # Filesystem/config errors are reported by class, not raw data/URLs.
        message = str(exc) if isinstance(exc, ApiError) else '本地文件或配置错误（' + type(exc).__name__ + '），请检查输入'
        print(json.dumps({'status': 'error', 'message': message}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
