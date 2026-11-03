"""Metadata normalization and read-only build-system discovery; no host probes."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from .common import AgentError
from .policy_guard import no_links


def normalize_arch(value: object) -> str:
    aliases = {"amd64": "x86_64", "x86_64": "x86_64", "x86-64": "x86_64",
               "arm64": "aarch64", "aarch64": "aarch64", "riscv64": "riscv64"}
    return aliases.get(value.strip().lower(), "unknown") if isinstance(value, str) else "unknown"


def _arch_value(value: object) -> object:
    if isinstance(value, dict):
        return value.get("arch", value.get("architecture", "unknown"))
    return value


def _architecture(metadata: dict, side: str) -> str:
    # An explicit unknown never falls through to an inferred value.
    for container in (metadata, metadata.get("platform", {})):
        if not isinstance(container, dict):
            continue
        for key in (side + "_arch", side + "_architecture", side):
            if key in container:
                return normalize_arch(_arch_value(container[key]))
        for key in ("architecture", "architectures"):
            architecture = container.get(key)
            if isinstance(architecture, dict) and side in architecture:
                return normalize_arch(_arch_value(architecture[side]))
    build=metadata.get('build',{})
    if side=='target' and isinstance(build,dict) and 'architecture' in build:
        return normalize_arch(build['architecture'])
    return "unknown"


def _metadata_value(metadata: dict, key: str) -> object:
    if key in metadata:
        return metadata[key]
    platform = metadata.get("platform", {})
    return platform.get(key) if isinstance(platform, dict) else None


def profile(metadata: dict, repo: Path | str | None = None) -> dict:
    if not isinstance(metadata, dict):
        raise AgentError("Environment metadata must be an object")
    source, target = _architecture(metadata, "source"), _architecture(metadata, "target")
    ecosystem_value = _metadata_value(metadata, "ecosystem")
    ecosystems = {"debian": "debian", "deb": "debian", "dpkg": "debian", "rpm": "rpm"}
    ecosystem = ecosystems.get(str(ecosystem_value).lower(), "unknown")
    build_value = _metadata_value(metadata, "build_system")
    systems = {"cmake", "meson", "autotools", "python", "cargo", "make", "ninja", "dune", "go"}
    build_system = str(build_value).lower() if str(build_value).lower() in systems else "unknown"
    signals: dict[str, list[str]] = {"ecosystem": [], "build_system": []}
    if repo is not None:
        root = no_links(Path(repo))
        if not root.is_dir():
            raise AgentError("Environment repository must be a directory")

        def ordinary(relative: str) -> bool:
            path = root / relative
            return all(not part.is_symlink() for part in (path, *path.parents)) and path.is_file()

        if ordinary("debian/control"):
            signals["ecosystem"].append("debian")
        if any(path.is_file() and not path.is_symlink() for path in root.glob("*.spec")):
            signals["ecosystem"].append("rpm")
        for system, markers in [("cmake", ("CMakeLists.txt",)), ("meson", ("meson.build",)),
                                ("autotools", ("configure.ac", "configure.in", "configure")),
                                ("python", ("pyproject.toml", "setup.py", "setup.cfg")),
                                ("cargo", ("Cargo.toml",)), ("make", ("Makefile", "makefile", "GNUmakefile")),
                                ("ninja", ("build.ninja",))]:
            if any(ordinary(marker) for marker in markers):
                signals["build_system"].append(system)
        if ecosystem_value is None and len(signals["ecosystem"]) == 1:
            ecosystem = signals["ecosystem"][0]
        if build_value is None and signals["build_system"]:
            # Prefer declarative inputs over a generated Makefile/build.ninja.
            build_system = signals["build_system"][0]
        for system,markers in [('dune',('dune-project','dune-workspace','dune')),('go',('go.mod','go.work'))]:
            if any(ordinary(marker) for marker in markers):
                signals['build_system'].append(system)
                if build_value is None and build_system in {'unknown','make','ninja'}:
                    build_system=system
    toolchain = _metadata_value(metadata, "toolchain_version")
    if toolchain is None:
        toolchain = "unknown"
    if not isinstance(toolchain, (str, dict)):
        raise AgentError("Toolchain versions must be a string or object")
    if isinstance(toolchain, dict) and any(not isinstance(key, str) or not isinstance(value, str)
                                            for key, value in toolchain.items()):
        raise AgentError("Toolchain version object must map names to strings")
    return {"schema_version": "environment.1", "source_arch": source, "target_arch": target,
            "direction": source + "->" + target, "ecosystem": ecosystem, "build_system": build_system,
            "toolchain_version": deepcopy(toolchain), "discovery": signals}
