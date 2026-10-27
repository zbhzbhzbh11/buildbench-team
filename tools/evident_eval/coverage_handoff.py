"""Atomic Runner-owned pointer and immutable shared-file handoff adoption."""
import datetime
from pathlib import Path
import re

from . import case_catalog as c,case_batch as b
from .source import save

DEFAULT=Path('D:/竞赛/build-bench/交接/coverage-expansion-20261026')


def references(value):
    if isinstance(value,dict):
        if isinstance(value.get('path'),str) and value.get('sha256'):yield value
        for child in value.values():yield from references(child)
    elif isinstance(value,list):
        for child in value:yield from references(child)


def read_final(entry,workspace):
    """Read the user-defined minimum pointer contract, then hash every reference.

    Material catalog/content schemas are checked separately by their consumers.
    A newer pointer never rewrites an adopted experiment's snapshot.
    """
    path=c.plain(Path(entry).absolute());root=c.plain(Path(workspace).absolute())
    c.need(path.resolve().is_relative_to(root.resolve()),'handoff_entry_outside_workspace')
    before=c.sha(path);value=c.read(path)
    c.need(value.get('status')=='final' and value.get('version')
        and value.get('updated_at'),'handoff_final_version_required')
    refs=[]
    for item in references(value):
        target=c.plain(item['path']);c.need(target.is_absolute(),'handoff_absolute_artifact_required')
        expected={**item,'bytes':item.get('bytes',target.stat().st_size)}
        c.check_ref(expected,[str(root)]);refs.append(b.ref(target))
    c.need(bool(refs),'handoff_artifacts_required')
    c.need(c.sha(path)==before,'handoff_entry_changed_during_read')
    return dict(schema='buildbench-adopted-handoff-v1',entry=b.ref(path),version=value['version'],
        payload=value,verified_artifacts=refs)


def publish_runner(output,*,status,version,code_commit,artifacts,completed_scope,pending_items,
                   shared_root=DEFAULT):
    c.need(status in ('working','final','blocked') and re.fullmatch('[A-Za-z0-9._-]+',version),
        'Runner_handoff_status_or_version_invalid')
    c.need(re.fullmatch('[0-9a-f]{40}',code_commit),'Runner_handoff_commit_required')
    output=c.plain(Path(output).absolute());output.mkdir(parents=True,exist_ok=True)
    refs=[b.ref(c.plain(item['path'])) for item in artifacts]
    c.need(refs==artifacts,'Runner_handoff_artifact_identity_mismatch')
    shared_root=c.plain(Path(shared_root).absolute());shared_root.mkdir(parents=True,exist_ok=True)
    path=output/('runner-entry-'+version+'.json')
    value=dict(schema='buildbench-coverage-Runner-entry-v1',task='Runner',status=status,version=version,
        updated_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),code_commit=code_commit,
        artifacts=refs,completed_scope=completed_scope,pending_items=pending_items)
    c.need(not path.exists(),'published_Runner_version_must_not_be_overwritten')
    save(path,value)
    # Only this fixed owner path is mutable. Neither materials nor scoring is written.
    pointer={**value,'publication':b.ref(path)}
    save(shared_root/'runner.json',pointer)
    return pointer
