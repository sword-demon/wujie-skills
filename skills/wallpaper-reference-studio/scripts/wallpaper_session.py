#!/usr/bin/env python3
"""Create portable wallpaper sessions and append-only version artifacts."""
import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from common import image_info, read_image, write_json


def now():
    return datetime.now(timezone.utc).isoformat()


def read_text(path):
    text = Path(path).read_text(encoding='utf-8').strip()
    if not text:
        raise ValueError('内容不能为空')
    return text + '\n'


def copy_image(source, target_stem):
    data, info = read_image(source)
    target = target_stem.with_suffix(info['extension'])
    with target.open('xb') as handle:
        handle.write(data)
    return {'file': target.name, 'sha256': hashlib.sha256(data).hexdigest(), **info}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest='command', required=True)
    init = subs.add_parser('init')
    init.add_argument('--root', required=True)
    init.add_argument('--reference', action='append', required=True)
    init.add_argument('--analysis-file', required=True)
    init.add_argument('--base-prompt-file', required=True)
    init.add_argument('--aspect-ratio', default='9:20')
    plan = subs.add_parser('plan')
    plan.add_argument('--root', required=True)
    plan.add_argument('--prompt-file', required=True)
    plan.add_argument('--changes-file', required=True)
    plan.add_argument('--parent', default='latest', help='latest, reference, or v001 etc.')
    plan.add_argument('--mode', choices=['generate', 'edit'])
    record = subs.add_parser('record')
    record.add_argument('--root', required=True)
    record.add_argument('--version', required=True)
    record.add_argument('--image', action='append', required=True)
    record.add_argument('--qa-file', required=True)
    record.add_argument('--engine', required=True)
    record.add_argument('--model', default='platform-managed')
    show = subs.add_parser('show')
    show.add_argument('--root', required=True)
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    state_path = root / 'session.json'
    if args.command == 'init':
        # Validate inputs before creating directories. Never reuse an existing root.
        analysis, prompt = read_text(args.analysis_file), read_text(args.base_prompt_file)
        for path in args.reference:
            read_image(path)
        root.mkdir(parents=True, exist_ok=False)
        refs_dir = root / 'references'
        refs_dir.mkdir()
        refs = []
        for index, path in enumerate(args.reference, 1):
            entry = copy_image(path, refs_dir / ('reference-' + str(index).zfill(2)))
            entry['file'] = 'references/' + entry['file']
            entry['role'] = 'benchmark; see analysis.md for specific role'
            refs.append(entry)
        (root / 'analysis.md').write_text(analysis, encoding='utf-8')
        (root / 'base-prompt.txt').write_text(prompt, encoding='utf-8')
        (root / 'versions').mkdir()
        state = {'schema_version': 1, 'created_utc': now(), 'target_aspect_ratio': args.aspect_ratio,
                 'references': refs, 'latest_successful': None, 'versions': []}
        write_json(state_path, state)
        return {'session': str(state_path), 'status': 'awaiting_changes'}
    state = json.loads(state_path.read_text(encoding='utf-8'))
    if state.get('schema_version') != 1:
        raise ValueError('不支持的会话版本')
    if args.command == 'show':
        return state
    if args.command == 'plan':
        prompt, changes = read_text(args.prompt_file), read_text(args.changes_file)
        parent = state['latest_successful'] if args.parent == 'latest' else args.parent
        parent = parent or 'reference'
        if parent != 'reference':
            candidates = [version for version in state['versions'] if version['id'] == parent and version['status'] == 'completed']
            if not candidates:
                raise ValueError('父版本必须是已记录成功的版本')
        identifiers = [int(path.name[1:]) for path in (root / 'versions').iterdir() if path.is_dir() and path.name[0:1] == 'v' and path.name[1:].isdigit()]
        identifier = 'v' + str(max(identifiers, default=0) + 1).zfill(3)
        directory = root / 'versions' / identifier
        directory.mkdir(exist_ok=False)
        mode = args.mode or ('generate' if parent == 'reference' else 'edit')
        entry = {'id': identifier, 'parent': parent, 'mode': mode, 'status': 'planned', 'created_utc': now()}
        write_json(directory / 'version.json', entry)
        (directory / 'prompt.txt').write_text(prompt, encoding='utf-8')
        (directory / 'changes.md').write_text(changes, encoding='utf-8')
        state['versions'].append(entry)
        write_json(state_path, state)
        inputs = state['references'] if parent == 'reference' else candidates[0]['outputs']
        input_paths = [str(root / item['file']) for item in inputs]
        return {'version': identifier, 'parent': parent, 'mode': mode, 'directory': str(directory),
                'input_images': input_paths, 'prompt_file': str(directory / 'prompt.txt')}
    version = next((v for v in state['versions'] if v['id'] == args.version), None)
    if not version or version['status'] != 'planned':
        raise ValueError('只允许记录已规划且尚未完成的版本，不能覆盖旧版')
    qa = read_text(args.qa_file)
    for path in args.image:
        read_image(path)
    directory = root / 'versions' / version['id']
    # Preflight targets: if an earlier interrupted record left files, do not overwrite.
    for index, path in enumerate(args.image, 1):
        _, info = read_image(path)
        if (directory / ('wallpaper-' + str(index).zfill(2) + info['extension'])).exists():
            raise ValueError('输出已存在；检查中断任务后手动恢复，禁止覆盖')
    outputs = []
    for index, path in enumerate(args.image, 1):
        item = copy_image(path, directory / ('wallpaper-' + str(index).zfill(2)))
        item['file'] = 'versions/' + version['id'] + '/' + item['file']
        outputs.append(item)
    (directory / 'qa.md').write_text(qa, encoding='utf-8')
    version.update({'status': 'completed', 'engine': args.engine, 'model': args.model,
                    'outputs': outputs, 'completed_utc': now()})
    write_json(directory / 'version.json', version)
    state['latest_successful'] = version['id']
    write_json(state_path, state)
    return {'latest_successful': version['id'], 'parent': version['parent'], 'outputs': outputs}


if __name__ == '__main__':
    try:
        print(json.dumps(main(), ensure_ascii=False, indent=2))
    except (ValueError, KeyError, OSError) as exc:
        print(json.dumps({'status': 'error', 'message': str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
