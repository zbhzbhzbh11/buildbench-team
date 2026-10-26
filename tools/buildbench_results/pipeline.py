"""Import and offline report stages are separate; no history-wide success search."""
import contextlib
import hashlib
import pathlib

from . import __version__
from .adapters import load_inputs
from .identity import canonical, identity_digest, validate_config
from .reporting import write_summary
from .scoring import summarize
from .snapshot import Snapshot, atomic_write, strict_json


@contextlib.contextmanager
def store_writer(root):
    root = pathlib.Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    lock = root/'.results-writer.lock'
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError('results_store_writer_active:'+str(lock)) from None
    try:
        yield root
    finally:
        lock.rmdir()


def tool_fingerprint():
    p = pathlib.Path(__file__).parent
    return hashlib.sha256(b''.join(x.name.encode()+b'\0'+x.read_bytes() for x in sorted(p.glob('*.py')))).hexdigest()


def import_experiment(config_path, store,*,forbidden_input_paths=()):
    config_path = pathlib.Path(config_path).resolve()
    with store_writer(store) as root:
        snapshot = Snapshot(root, base=config_path.parent,forbidden_input_paths=forbidden_input_paths)
        config = snapshot.json({'path': str(config_path)})
        validate_config(config)
        contract = canonical({'identity_sha256':identity_digest(config)})
        contract_path = root/'experiments'/(config['experiment_id']+'.json')
        if contract_path.exists() and contract_path.read_bytes() != contract:
            raise ValueError('experiment_id_reused_with_different_contract')
        atomic_write(contract_path, contract, immutable=True)
        spec_valid = snapshot.read(config['identity']['scoring']) is not None
        identity_valid = all(snapshot.read(ref) is not None for ref in config.get('identity_evidence',[]))
        # Hash-only references are explicit; no fee book or credentials are traversed.
        for ref in config.get('provenance', {}).get('evidence', []):
            snapshot.read(ref)
        events = load_inputs(config, snapshot)
        # Read all required dependencies once, then re-evaluate against sealed bytes.
        summarize(config, events, snapshot)
        snapshot.finish()
        value = {'schema_version':'buildbench.snapshot.v1', 'tool_version':__version__,
                 'tool_source_sha256': tool_fingerprint(), 'config':config,
                 'config_source':str(config_path), 'base':str(config_path.parent),
                 'unresolved_inputs':snapshot.unresolved_inputs,
                 'spec_valid':spec_valid, 'identity_valid':identity_valid, 'events':events, 'files':snapshot.files, 'issues':snapshot.issues}
        sid = snapshot.save(value)
        atomic_write(root/'latest'/(config['experiment_id']+'.txt'), (sid+'\n').encode())
        return sid


def load_snapshot(store, sid):
    if len(sid) != 64 or any(c not in '0123456789abcdef' for c in sid):
        raise ValueError('invalid_snapshot_id')
    store = pathlib.Path(store).resolve()
    raw = (store/'snapshots'/(sid+'.json')).read_bytes()
    if hashlib.sha256(raw).hexdigest() != sid:
        raise ValueError('snapshot_manifest_corrupt')
    value = strict_json(raw)
    if value.get('schema_version') != 'buildbench.snapshot.v1':
        raise ValueError('unknown_snapshot_schema')
    return value


def render_snapshot(store, sid, output):
    value = load_snapshot(store, sid)
    output = pathlib.Path(output).resolve()
    # Output must not be an ancestor of any explicit input or of the store.
    for path in list(value['files'])+[str(pathlib.Path(store).resolve())]:
        if pathlib.Path(path).resolve().is_relative_to(output):
            raise ValueError('output_overlaps_input:'+path)
    snapshot = Snapshot(store, base=value['base'], frozen_files=value['files'])
    snapshot.issues.extend(value['issues'])
    snapshot.unresolved_inputs.extend(value.get('unresolved_inputs',[]))
    spec_valid = value['spec_valid'] and snapshot.read(value['config']['identity']['scoring']) is not None
    identity_valid = value.get('identity_valid',True) and all(snapshot.read(ref) is not None for ref in value['config'].get('identity_evidence',[]))
    config_valid = snapshot.read({'path':value['config_source']}) is not None
    events = value['events'] if spec_valid and identity_valid and config_valid else []
    if not spec_valid or not identity_valid or not config_valid:
        snapshot.issue('scoring_contract_unverified_no_scoring')
    summary = summarize(value['config'], events, snapshot)
    summary.update(snapshot_id=sid, tool_version=value['tool_version'], tool_source_sha256=value['tool_source_sha256'],
                   evidence_index=value['files'], provenance=value['config'].get('provenance', {}))
    target = output/value['config']['experiment_id']/sid
    return write_summary(summary, target)
