"""A preparation view is diagnostic evidence, never an editable submission."""
import hashlib
from pathlib import Path


def prepare_view_manifest(candidate_sha256: str, view_sha256: str, current_sha256: str) -> dict:
    return dict(candidate_sha256=candidate_sha256,view_sha256=view_sha256,
                current=candidate_sha256==current_sha256,editable=False)


def run_prepare(source: Path, package: str, config: dict, output: Path) -> dict:
    from tools.validation.docker_build import run_docker_build_result
    updated = {**config,'docker':{**config.get('docker',{}),'operation':'prepare','timeout_seconds':300}}
    result=run_docker_build_result(source,package,updated,output)
    view=output/'prepared.tar'
    result['prepared_view']=None
    if view.is_file():
        result['prepared_view']={**prepare_view_manifest(result['source_sha256'],hashlib.sha256(view.read_bytes()).hexdigest(),result['source_sha256']),'path':str(view)}
    return result
