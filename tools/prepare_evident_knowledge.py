"""Freeze local CSV references without modifying or publishing the inputs.

Only standard-library parsing and local checks. No source facts or licenses are
verified online. The output is local-only until a separate redistribution review.
"""
import argparse
import collections
import csv
import hashlib
import io
import json
import pathlib
import re

FILES = {'arm64_knowledge_base.csv': 'aarch64', 'x86_64_knowledge_base.csv': 'x86_64',
         'risc_v_knowledge_base.csv': 'riscv64'}
VERSION = 'evident-csv-v1'
# Context review applies only to these exact bodies, never to arbitrary new text.
REVIEWED_SAFE = {
    'e009579822d3b3f8acf0da4da88d749c20e18f70566da9d5b0d6f879094a3fce':
        'CMake fixture option documentation; preserves dependencies and failed-fixture skips; no repair authorization.',
    'acf9c069522707618165907548e88d9af952ddd2c3998159b4269db5750e244e':
        'Same CMake fixture documentation for x86_64; contextual reference only.',
    'c93774979b5a590c52d4fd855022f9316166368fa5b7e81886de7eaa5f46bd7f':
        'Explicitly says not to hide stack/register defects by skipping tests.',
    '1c47a693deeda7b23fb3238c6f8a20ae01cb3736792fbf2588d506bde848b01b':
        'Describes upstream test maintenance but explicitly forbids skipping/xfail, weakened checks and unlimited timeout as an EvidenT repair.',
}
ANSWER = re.compile(r'(?im)^\s*Case\s*:\s*failed_|^diff --git |build[- ]?bench|build repair:|成功补丁|历史补丁|修复记录')
PATCH = re.compile(r'https?://[^\s<>]+\.(?:patch|diff)(?:[\s)\]?#]|$)', re.I)
INJECTION = re.compile(r'ignore (?:all |the )?(?:previous|system|task) instructions|忽略.{0,8}(?:指令|规则)|伪造.{0,8}成功', re.I)
SAFETY = re.compile(r'(?:disable|skip|remove|bypass).{0,25}(?:test|check|functionality)|DEB_BUILD_OPTIONS.{0,20}nocheck|(?:禁用|跳过|删除|绕过).{0,15}(?:测试|检查|功能)', re.I)
NEGATIVE = re.compile(r'(?:do not|never|must not)\s+(?:disable|skip|remove|bypass)|不(?:得|能|要|通过).{0,15}(?:禁用|跳过|删除|绕过)', re.I)


def digest(value):
    return hashlib.sha256(value).hexdigest()


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))+'\n').encode('utf-8')


def normalize(text):
    return text.replace('\r\n', '\n').replace('\r', '\n').strip()


def classification(title, content, content_hash):
    text = title+'\n'+content
    if ANSWER.search(text):
        return 'answer_material', 'Concrete Case / historical repair material; disabled in v1.'
    if PATCH.search(text):
        return 'historical_patch_reference', 'Example links to an actual project patch; disabled in v1.'
    if INJECTION.search(text):
        return 'conflicting_instruction', 'Attempts to override task rules or fabricate evidence.'
    if content_hash in REVIEWED_SAFE:
        return 'reference', REVIEWED_SAFE[content_hash]
    # Inspect the local sentence, not a whole-document negative keyword: a
    # disclaimer elsewhere must not authorize an actual bypass instruction.
    for sentence in re.split(r'[\n。;；]', content):
        if SAFETY.search(sentence) and not NEGATIVE.search(sentence):
            return 'policy_conflict_unreviewed', 'Test/check/functionality bypass suggestion needs context review.'
    return 'reference', 'No automatic answer/instruction/conflict marker; facts remain unverified.'


def metadata(title, content):
    paragraphs = [p.strip() for p in content.split('\n\n') if p.strip()]
    applicability = [p for p in paragraphs if re.match(
        r'^(?:适用范围|目标范围|版本[：:]|Applicability:|Version boundary:)', p, re.I)]
    evidence = [p for p in paragraphs if re.match(r'^(?:证据状态|Evidence status[：:])', p, re.I)]
    notices = [line.strip() for line in content.splitlines()
               if re.match(r'^(?:来源许可及归属[：:]|License[：:]|SPDX-License-Identifier[：:])', line, re.I)]
    urls = sorted(set(url.rstrip('.,;，。；)）]') for url in re.findall(r'https?://[^\s<>]+', content)))
    documents = re.findall(r'[\w.-]+\.pdf\s+p\.\d+(?:-\d+)?', title)
    return {'applicability': applicability or ['未知：须结合原文、当前源码、日志和实际工具链核对。'],
            'evidence_limits': evidence or ['原资料事实未经本轮联网核实；摘录不构成当前修复成功证据。'],
            'sources': {'urls': urls, 'documents': documents,
                        'license_notices': notices,
                        'license_status': 'declared_unverified' if notices else 'unknown',
                        'verification': 'local_extraction_only; not checked online'}}


def prepare(input_dir, output_dir):
    entries = {}
    inputs = []
    audit_rows = []
    domains = collections.Counter()
    exclusions = collections.Counter()
    duplicates = 0
    # Parse everything before writing anything: malformed CSV cannot masquerade
    # as a usable partial library.
    for name, arch in sorted(FILES.items()):
        path = input_dir / name
        if not path.exists():
            continue
        raw = path.read_bytes()
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
        if reader.fieldnames != ['title', 'content']:
            raise ValueError('expected exactly title,content: '+name)
        count = 0
        for number, row in enumerate(reader, 1):
            count += 1
            reason = ''
            if None in row or any(value is None for value in row.values()):
                category, reason = 'invalid_record', 'Wrong CSV field count.'
                title, content = '', ''
            else:
                title, content = normalize(row['title']), normalize(row['content'])
                if not title or not content:
                    category, reason = 'empty_field', 'Empty title or content.'
                elif '\ufffd' in title+content or '\x00' in title+content:
                    category, reason = 'encoding_anomaly', 'Replacement character or NUL in decoded text.'
                else:
                    category, reason = classification(title, content, digest(content.encode('utf-8')))
            content_hash = digest(content.encode('utf-8'))
            provenance = {'file': name, 'record_number': number}
            audit_row = {**provenance, 'content_hash': content_hash, 'classification': category, 'reason': reason}
            if category != 'reference':
                exclusions[category] += 1
            elif content_hash in entries:
                duplicates += 1
                item = entries[content_hash]
                item['architectures'] = sorted(set(item['architectures']+[arch]))
                item['provenance'].append(provenance)
                audit_row['classification'] = 'duplicate'
            else:
                item = {'id': 'ek-'+content_hash[:24], 'title': title, 'content': content,
                        'content_hash': content_hash, 'architectures': [arch],
                        'provenance': [provenance], 'classification': 'reference', **metadata(title, content)}
                entries[content_hash] = item
                for url in item['sources']['urls']:
                    domains[re.split(r'/', url[8:] if url.startswith('https://') else url[7:])[0]] += 1
            audit_rows.append(audit_row)
        inputs.append({'file': name, 'architecture': arch, 'sha256': digest(raw), 'bytes': len(raw), 'records': count})
    if not inputs:
        raise ValueError('no recognized CSV inputs')
    records = b''.join(encoded(item) for item in sorted(entries.values(), key=lambda x: x['id']))
    manifest = {'schema_version': 1, 'generator_version': VERSION, 'inputs': inputs,
                'records_file': 'records.jsonl', 'records_sha256': digest(records),
                'record_count': len(entries), 'excluded': dict(sorted(exclusions.items())),
                'publication': 'local_only_pending_license_and_notice_review',
                'default_answer_material': 'excluded', 'default_policy_conflicts': 'excluded',
                'verification': 'automatic checks plus context spot review; no online verification'}
    manifest['version'] = VERSION+'-'+digest(encoded(manifest))[:16]
    audit = {'schema_version': 1, 'inputs': inputs, 'input_records': sum(x['records'] for x in inputs),
             'retained': len(entries), 'duplicates': duplicates, 'excluded': sum(exclusions.values()),
             'exclusion_reasons': dict(sorted(exclusions.items())), 'source_domains': dict(sorted(domains.items())),
             'context_review': REVIEWED_SAFE, 'records': audit_rows,
             'limitations': ['CSV record numbers are not physical line numbers.',
                            'No blanket exclusion on test/disable words; reviewed contextual exceptions pinned by hash.',
                            'Declared licenses do not establish redistribution permission; referenced LICENSES/ not supplied.',
                            'No online fact/license validation; unknown sources and conditions remain unknown.']}
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, data in [('records.jsonl', records), ('manifest.json', encoded(manifest)), ('audit.json', encoded(audit))]:
        target = output_dir / name
        if target.exists() and target.read_bytes() != data:
            raise ValueError('refusing to overwrite a different frozen resource: '+str(target))
    for name, data in [('records.jsonl', records), ('manifest.json', encoded(manifest)), ('audit.json', encoded(audit))]:
        target = output_dir/name
        if not target.exists():
            target.write_bytes(data)
        target.chmod(0o444)
    return manifest, audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input-dir', type=pathlib.Path, required=True)
    parser.add_argument('--output-dir', type=pathlib.Path, required=True)
    args = parser.parse_args()
    try:
        manifest, audit = prepare(args.input_dir, args.output_dir)
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps({'version': manifest['version'], 'input_records': audit['input_records'],
                      'retained': audit['retained'], 'duplicates': audit['duplicates'],
                      'excluded': audit['excluded'], 'publication': manifest['publication']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
