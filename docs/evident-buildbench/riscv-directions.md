# Three architectures and four additional RISC-V directions

Version 0.1.4 accepts x86_64/amd64, aarch64/arm64 and riscv64/risc-v64 at both
case boundaries. Four added directions are x86_64 → riscv64, aarch64 → riscv64,
riscv64 → x86_64 and riscv64 → aarch64. Existing x86_64 ↔ aarch64 behavior is
retained. Unknown/32-bit architectures and conflicting direction metadata fail
explicitly. The model/controller remains a single implementation.

## Local images and environments

Use the existing local Docker images. Prepared Ubuntu 24.04 images must include
the actual case Build-Depends, GCC, make, dpkg-dev, fakeroot and binutils.
openSUSE/RPM images cannot serve as Debian build profiles.

To add tools to an existing local Ubuntu 24.04 variant without replacing it:

```sh
python -m tools.evident_eval.prepare_environment --architecture riscv64 --output /absolute/new-environment-directory
```

Repeat with amd64 and arm64. `--mirror` accepts an HTTPS mirror origin (for
example `https://mirrors.tuna.tsinghua.edu.cn`); `--ca-file` accepts an existing
public CA bundle. Ubuntu repository signatures and TLS verification stay
enabled. The command never pulls a base image, saves a new UUID-tagged image,
retains package/toolchain provenance and only removes its own labeled temporary
container. It deliberately rejects an existing output directory.

Each generated `profile.json` contains an immutable local `sha256:...` image ID,
architecture, distribution ubuntu, release 24.04, series noble, network none
and timeout_seconds. Combine three profiles into a JSON object keyed by
`x86_64`, `aarch64`, `riscv64`. Profiles reject mutable image tags, mismatched
case environments, wrong image architecture and host networking.

During a prepared-profile build no dependencies are installed and no image is
pulled. Missing tools/dependencies are environment errors. Build results bind
to the candidate hash and retain launch, phase, installed packages and full logs.
Debian package identities/checksums and regular ELF payloads are checked: ELF64,
little endian, target e_machine. Architecture-all packages cannot hide ELF code.
This does not prove every optional ISA extension, ABI or static archive member.

## Independent case manifests

Existing fixed24 configuration is unchanged. New real-case evaluations add these
run-config fields:

- `case_manifest`: absolute or run-relative JSON path, with a nonempty `cases`
  list of normal public-case objects (or existing `{case: ...}` wrappers).
- `source_archive`: absolute or run-relative archive path using the established
  dataset/cases/direction/case-id layout and source checksums.
- `result_scope`: a separate lowercase name such as `riscv-directions`, never
  `fixed24` and never a filesystem path.
- `build_profiles`: the three pinned profiles keyed by canonical target name.
- `case_ids`: manifest IDs in the same frozen order. Normal provider, budget,
  run and Agent package fields remain required as in existing evaluations.

Freeze binds the manifest, source archive, profiles and scope to freeze.json.
Changing/removing their identities after freezing is rejected. New cases write
to their own result scope and do not modify the old fixed24 results.

Competition mode still never launches Docker. It reports unverified without
external feedback. Do not copy case answers or runtime reports into submission.

## Windows host tools

The standard host tooling requires Python 3.11+. If native dpkg-source/dpkg-deb
are unavailable, set `EVIDENT_HOST_TOOLS_IMAGE` to the pinned ID of the prepared
amd64 tools image. The host executes Debian tools in an offline container.
Source export/unpack uses temporary Linux storage to avoid Windows shared-file
permission semantics; only new/changed outputs are copied back. Git replay
overrides autocrlf for that command only and must reproduce exact candidate bytes.

## Synthetic implementation acceptance

```sh
python scripts/validate_architectures.py --profiles /absolute/profiles.json --output /absolute/new-acceptance-directory --regress-existing
```

This command exercises the real production controller and external builder with
an explicitly deterministic test model. Each source-specific C fence initially
builds/runs on its source architecture and fails assembly on the target. The
test model supplies a portable C11 fence through the guarded full-file tool.
Each direction then checks target build, .deb/ELF identity, executable runtime,
source regression, exact clean replay, source export and unpack roundtrip.
Logs, artifacts and hashes are written separately for every direction.

These are synthetic fixtures with real native-code builds and zero model API
calls. They do not establish success on arbitrary real packages or official
competition scores. Genuine failure cases require their own source-side
provenance, unchanged-environment target baseline and model evaluation.

## Tests

From `agents/evident-buildbench`: `python -B -m unittest discover -s tests -q`.
From repository root: `python -B -m unittest discover -s tools/evident_eval/tests -q`.
Full Debian artifact/source checks and link tests run in Linux. Optional cached
Docker integration tests require `EVIDENT_TEST_CACHE_IMAGE` and a Docker CLI.
