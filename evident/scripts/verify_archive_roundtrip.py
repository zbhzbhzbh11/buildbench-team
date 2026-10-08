"""Offline verification of original RPM source archives in fresh copies."""
import argparse
import json
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
from tools.dataset.preflight import inspect_package
from tools.repair.archive_io import digest_file, digest_stream, save_json
from tools.validation.batch import _repair_work_dir


def contents(archive: Path) -> dict:
    with tarfile.open(archive) as reader:
        result = {}
        for member in reader:
            content = None
            if member.isfile():
                with reader.extractfile(member) as stream:
                    content = digest_stream(stream)
            result[member.name] = {'type': member.type.decode('ascii'), 'mode': member.mode,
                                   'uid': member.uid, 'gid': member.gid, 'mtime': member.mtime,
                                   'sha256': content}
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--packages', nargs='+', required=True)
    args = parser.parse_args()
    dataset = args.dataset.resolve(strict=True)
    output = args.output_dir.resolve()
    if output == dataset or output.is_relative_to(dataset) or output.exists():
        raise ValueError('Output must be a fresh directory outside the dataset')
    for name in args.packages:
        if name in {'', '.', '..'} or Path(name).name != name:
            raise ValueError('Invalid package name')
    (output / 'results').mkdir(parents=True)
    work = _repair_work_dir(output)
    results = {}
    for name in args.packages:
        original_hash = inspect_package(dataset / name)['input_sha256']
        init = json.loads(server.init_package_environment_tool(str(dataset), name, str(work), str(output / 'results')))
        if not init['success']:
            raise RuntimeError(init['message'])
        source = Path(init['package_path'])
        archives = [p for p in source.iterdir() if server.get_archive_format(p.name)[0]]
        if len(archives) != 1:
            raise ValueError('Expected one source archive')
        archive = archives[0]
        before = contents(archive)
        extraction = server.extract_archive_tool(str(source))
        if not extraction.startswith('Successfully'):
            raise RuntimeError(extraction)
        repack = server.compress_to_archive_tool(str(source))
        if not repack.startswith('Success:'):
            raise RuntimeError(repack)
        equal = before == contents(archive)
        unchanged = original_hash == inspect_package(dataset / name)['input_sha256']
        results[name] = {'members': len(before), 'members_content_and_modes_equal': equal,
                         'original_input_unchanged': unchanged, 'source_copy': str(source),
                         'archive_sha256': digest_file(archive)}
        save_json(output / 'roundtrip.json', results)
        if not equal or not unchanged:
            raise RuntimeError(f'Roundtrip verification failed: {name}')
    sys.stdout.write(json.dumps(results, ensure_ascii=True, indent=2) + '\n')


if __name__ == '__main__':
    main()
