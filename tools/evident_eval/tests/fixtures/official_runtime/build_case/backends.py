"""Backend registration and execution contracts for package builds."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from build_case.artifacts import ArtifactOutcome
from build_case.manifest import Manifest
from build_case.runner import RunOutcome
from build_case.workspace import Workspace


@dataclass(frozen=True)
class BackendDescriptor:
    """Stable identity and implementation state for one build backend."""

    name: str
    package_type: str
    available: bool
    unavailable_reason: str | None = None


@dataclass(frozen=True)
class BackendAdapter:
    """All backend-owned operations needed by the generic CLI."""

    descriptor: BackendDescriptor
    preflight: Callable[[], str | None]
    run: Callable[[Manifest, Path, Workspace, Path], RunOutcome]
    collect: Callable[[Manifest, Path, Path], ArtifactOutcome]
    cleanup: Callable[[Workspace], str | None]
    finished_marker: Callable[[Manifest], str]


_BACKENDS = {
    "obs-rpm": BackendDescriptor(
        name="obs-rpm",
        package_type="rpm",
        available=True,
    ),
    "koji-rpm": BackendDescriptor(
        name="koji-rpm",
        package_type="rpm",
        available=True,
    ),
    "deb-obs-build": BackendDescriptor(
        name="deb-obs-build",
        package_type="deb",
        available=True,
    ),
}


def get_backend(name: str) -> BackendDescriptor:
    """Return a validated descriptor for a manifest backend name."""

    try:
        return _BACKENDS[name]
    except KeyError:
        raise ValueError(f"unknown build backend {name!r}") from None


def registered_backends() -> tuple[BackendDescriptor, ...]:
    """Return registered backends in stable name order."""

    return tuple(_BACKENDS[name] for name in sorted(_BACKENDS))


def make_obs_rpm_adapter(
    *,
    preflight: Callable[[], str | None],
    run: Callable[[Manifest, Path, Workspace, Path], RunOutcome],
    collect: Callable[[Manifest, Path, Path], ArtifactOutcome],
    cleanup: Callable[[Workspace], str | None],
) -> BackendAdapter:
    """Create the existing OBS/RPM adapter from injectable operations."""

    descriptor = get_backend("obs-rpm")
    return BackendAdapter(
        descriptor=descriptor,
        preflight=preflight,
        run=run,
        collect=collect,
        cleanup=cleanup,
        finished_marker=lambda manifest: (
            f'finished "build {manifest.build.spec.name}"'
        ),
    )


def make_obs_build_adapter(
    name: str,
    *,
    preflight: Callable[[], str | None],
    run: Callable[[Manifest, Path, Workspace, Path], RunOutcome],
    collect: Callable[[Manifest, Path, Path], ArtifactOutcome],
    cleanup: Callable[[Workspace], str | None],
) -> BackendAdapter:
    """Create an adapter for a registered standalone obs-build backend."""

    descriptor = get_backend(name)
    if not descriptor.available:
        raise ValueError(f"build backend {name!r} is unavailable")
    return BackendAdapter(
        descriptor=descriptor,
        preflight=preflight,
        run=run,
        collect=collect,
        cleanup=cleanup,
        finished_marker=lambda manifest: (
            f'finished "build {manifest.build.spec.name}"'
        ),
    )
