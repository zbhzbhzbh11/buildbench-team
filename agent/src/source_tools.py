"""Observed-version text tools and recoverable multi-file transactions.

Publication is atomic per file. A durable journal and original/staged bytes make
partial publication recoverable; this is not filesystem atomicity across files.
"""
from __future__ import annotations

import ast
import fnmatch
import os
import re
import stat
import time
import uuid
from copy import deepcopy
from pathlib import Path

from .candidate import CandidateStore, checked_target
from .common import AgentError, atomic_write, digest, write_json, strict_json
from .edit_plan import LocalEditError, prepare_local_edit_group
from .policy_guard import (MAX_FILE_BYTES, MAX_FILES, MAX_TREE_BYTES, checked_file, checked_source_file, editable,
                           inventory, no_links, read_text, relative_path, reject_test_weakening, source_alias)

TEXT_SUFFIXES = {".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".s", ".asm", ".py", ".pyx", ".pxd", ".pxi",
                 ".rs", ".go", ".java", ".js", ".ts", ".mjs", ".sh", ".bash", ".pl", ".rb", ".f", ".f90",
                 ".cmake", ".mk", ".in", ".ac", ".am", ".toml", ".yaml", ".yml", ".json", ".cfg", ".ini",
                 ".spec", ".txt", ".md", ".rst", ".xml", ".meson", ".gradle"}
TEXT_NAMES = {"makefile", "gnumakefile", "cmakelists.txt", "configure", "rules", "control", "changelog", "copyright",
              "readme", "license", "copying", "meson.build", "meson_options.txt", "dockerfile"}
MAX_PAGE_CHARS = 65536


class SourceEditError(AgentError):
    """Return locations and recovery instructions without granting read coverage."""
    def __init__(self, message, *, code, path, version, ranges, offset=0, end_offset=None, matches=None):
        super().__init__(message)
        limit = min(MAX_PAGE_CHARS, max(4096, (end_offset or offset) - offset))
        self.refusal = {"error_code": code, "retryable": True, "path": path,
            "sha256": version, "observed_ranges": [list(r) for r in ranges],
            "recovery": {"tool": "read_file", "arguments": {"path": path, "offset": offset, "limit": limit}},
            "suggested_next_action": "Read the indicated current source page and check complete/next_offset. "
                "For no or multiple matches, search_text within this exact path using a short observed fragment, "
                "then read enough surrounding text for one unique exact old_text. Preserve whitespace and line endings. "
                "Location hints grant no source observation; do not repeat the same rejected edit."}
        if matches is not None:
            self.refusal["match_count"] = matches
        if end_offset is not None:
            self.refusal["required_range"] = [offset, end_offset]


class SourcePathError(AgentError):
    """Safe recovery facts; submitted paths are never copied into feedback."""
    def __init__(self, message, *, code, field, allowed_prefix, category="request"):
        super().__init__(message)
        self.refusal = {
            "error_code": code, "field": field, "allowed_prefix": allowed_prefix,
            "retryable": True, "rejection_category": category,
            "example_prefix": allowed_prefix + "/" if allowed_prefix else "",
            "recovery": {"tool": "list_files", "arguments": {}},
            "suggested_next_action": "Call list_files with prefix omitted or empty to discover permitted source paths, "
                                     "then use an exact returned path. Do not guess or translate paths.",
        }


def integer(value, name, minimum=0, maximum=None):
    if type(value) is not int or value < minimum or maximum is not None and value > maximum:
        raise AgentError(f"Invalid {name}")


class SourceTools:
    def __init__(self, workspace, output):
        self.repo = no_links(Path(workspace.repo if hasattr(workspace, "repo") else workspace))
        if not self.repo.is_dir():
            raise AgentError("Missing source directory")
        self.prefix = getattr(workspace, "prefix", "")
        self.patch_policy=deepcopy(getattr(workspace,'patch_policy',None))
        self.manifest_sha256=getattr(workspace,'manifest_sha256',None)
        if self.prefix:
            relative_path(self.prefix)
        self.output = no_links(Path(output))
        if self.output.is_relative_to(self.repo) or self.repo.is_relative_to(self.output):
            raise AgentError("Audit state must be outside source directory")
        self.output.mkdir(parents=True, exist_ok=True)
        policy_path=no_links(self.output/'write-policy.json')
        if policy_path.exists():
            if strict_json(policy_path.read_text(encoding='utf-8'))!={'patch_policy':self.patch_policy}:
                raise AgentError('Patch policy changed since source state initialization')
        else:write_json(policy_path,{'patch_policy':self.patch_policy})
        self.store = CandidateStore(self.repo, self.output, self.prefix)
        # Policy evidence comes from immutable original blobs, including after
        # restart. Internal reads for classification grant no edit observation.
        self._build_references = {}
        for path, info in self.store.baseline.items():
            if 'link' in info or Path(path).name.lower() not in {'cmakelists.txt', 'dune', 'meson.build', 'makefile.am'}:
                continue
            data = self.store.baseline_content(path)
            if len(data) <= MAX_FILE_BYTES:
                try:
                    self._build_references[path] = data.decode('utf-8')
                except UnicodeDecodeError:
                    continue
        self._observed = {}
        self._cache = {}

    def _path_error(self, message, code, field, category="request"):
        return SourcePathError(message, code=code, field=field, allowed_prefix=self.prefix, category=category)

    def _relative(self, path, field):
        try:
            return relative_path(path)
        except AgentError as exc:
            protected = str(exc) == "Protected path"
            raise self._path_error(str(exc), "protected_path" if protected else "invalid_source_path", field,
                                   "policy" if protected else "request") from exc

    def _path(self, path, *, writing=False, field=None):
        field = field or ("edits.path" if writing else "path")
        self._relative(path, field)
        if self.prefix and not path.startswith(self.prefix + "/"):
            raise self._path_error("Source path is outside allowed prefix", "source_path_outside_prefix", field, "policy")
        if writing:
            if self.manifest_sha256 is not None and digest(checked_file(self.repo,'manifest.json').read_bytes())!=self.manifest_sha256:
                raise AgentError('Manifest changed after workspace initialization')
            from .patch_policy import permits
            if not permits(self.patch_policy,self._relative(path,field).as_posix()):
                raise self._path_error('Patch policy forbids this write','patch_policy_write_forbidden',field,'policy')
            try:
                editable(path, self.prefix)
            except AgentError as exc:
                code = "protected_path" if str(exc) == "Metadata is read-only" else "policy_rejected"
                raise self._path_error(str(exc), code, field, "policy") from exc
        try:
            return checked_target(self.repo, path)
        except AgentError:
            if not writing:
                resolved = source_alias(self.repo, path, self.prefix)
                if resolved is not None:
                    real = resolved.relative_to(self.repo).as_posix()
                    error = self._path_error("Source alias must be inspected through its real internal path",
                                             "source_alias_requires_real_path", field, "precondition")
                    error.refusal.update(resolved_path=real,
                        recovery={'tool': 'list_files', 'arguments': {'prefix': real + '/'}} if resolved.is_dir()
                        else {'tool': 'read_file', 'arguments': {'path': real}},
                        suggested_next_action='Read the real internal target separately; alias inspection grants no source coverage.')
                    raise error from None
            raise

    def _ready(self):
        self.recover()

    def _text(self, path, *, field="path"):
        self._path(path, field=field)
        try:
            data, text = read_text(self.repo, path)
        except FileNotFoundError as exc:
            raise self._path_error("Source file does not exist", "source_file_not_found", field, "precondition") from exc
        version = digest(data)
        cached = self._cache.get(path)
        if cached is not None and cached[0] == version:
            text = cached[1]
        else:
            self._cache[path] = (version, text)
            self._observed.pop(path, None)
        return data, text, version

    def _observe(self, path, version, start, end):
        observed = self._observed.setdefault(path, {"sha256": version, "ranges": []})
        if observed["sha256"] != version:
            observed = self._observed[path] = {"sha256": version, "ranges": []}
        merged = []
        for left, right in sorted(observed["ranges"] + [(start, end)]):
            if merged and left <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(right, merged[-1][1]))
            else:
                merged.append((left, right))
        observed["ranges"] = merged

    def _covered(self, path, version, start, end):
        observed = self._observed.get(path)
        return bool(observed and observed["sha256"] == version and
                    any(left <= start and right >= end for left, right in observed["ranges"]))

    def list_files(self, prefix="", offset=0, limit=200):
        self._ready()
        integer(offset, "offset")
        integer(limit, "limit", 1, 200)
        if prefix:
            # A listing prefix is a lexical filter, including directories and
            # partial file names. It must not be resolved as an ordinary file.
            self._relative(prefix[:-1] if prefix.endswith("/") else prefix, "prefix")
            if self.prefix and prefix != self.prefix and not prefix.startswith(self.prefix + "/"):
                raise self._path_error("Source path is outside allowed prefix", "source_path_outside_prefix", "prefix", "policy")
        entries = inventory(self.repo, self.prefix)
        names = sorted(path for path in entries if path.startswith(prefix))
        if offset > len(names):
            raise AgentError("File offset exceeds inventory")
        end = min(offset + limit, len(names))
        return {"files": [{"path": path, **entries[path]} for path in names[offset:end]], "offset": offset,
                "next_offset": end if end < len(names) else None, "total": len(names), "complete": end == len(names)}

    def read_file(self, path, offset=0, limit=8192):
        self._ready()
        integer(offset, "offset")
        integer(limit, "limit", 1, MAX_PAGE_CHARS)
        _, text, version = self._text(path)
        if offset > len(text):
            raise AgentError("Character offset exceeds source length")
        end = min(len(text), offset + limit)
        self._observe(path, version, offset, end)
        return {"path": path, "sha256": version, "hash": version, "content": text[offset:end], "offset": offset,
                "next_offset": end if end < len(text) else None, "total": len(text), "complete": end == len(text),
                "observed_ranges": [list(item) for item in self._observed[path]["ranges"]]}

    def read_context(self, path, query, occurrence=None, limit=12000):
        """Read a located block; internal boundary scanning grants no coverage."""
        from .source_context import select_context
        self._ready()
        _,text,version=self._text(path)
        try:
            selected=select_context(text,path,query,occurrence,limit)
        except ValueError as exc:
            raise AgentError(str(exc)) from None
        start,end=selected['offset'],selected['end_offset']
        self._observe(path,version,start,end)
        return {**selected,'path':path,'sha256':version,'hash':version,
                'content':text[start:end],'total':len(text),'complete':start==0 and end==len(text),
                'observed_ranges':[list(item) for item in self._observed[path]['ranges']]}

    def read_lines(self,path,start=1,count=80):
        self._ready()
        integer(start,'start',1);integer(count,'count',1,1000)
        _,text,_=self._text(path)
        rows=text.splitlines(keepends=True)
        if start>max(1,len(rows)):
            error=AgentError('source_line_out_of_range')
            error.refusal={'error_code':'source_line_out_of_range','total_lines':len(rows),
                'total_characters':len(text),
                'units':{'start':'1-based physical line','offset':'0-based Unicode character'},
                'recovery':{'tool':'read_lines','arguments':{'path':path,'start':max(1,len(rows)-count+1),'count':count}},
                'suggested_next_action':'Use a returned line number or search_text hit. For character offsets use read_file(offset=...).'}
            raise error
        left=sum(map(len,rows[:start-1]))
        wanted=''.join(rows[start-1:start-1+count])
        result=self.read_file(path,left,min(MAX_PAGE_CHARS,max(1,len(wanted))))
        shown=result['content'];partial=len(shown)<len(wanted)
        end_line=start-1+len(shown.splitlines())
        return {**result,'line_start':start,'line_end':end_line,'line_truncated':partial,
            'next_line':end_line if partial else end_line+1 if end_line<len(rows) else None,
            'guidance':'If a physical line is truncated, continue using read_file next_offset.'}

    def locate_source(self,reference,offset=0,limit=20):
        from .source_navigation import resolve_reference
        return resolve_reference(reference,sorted(inventory(self.repo,self.prefix)),offset,limit)

    def _documents(self,paths=None,build_only=False,errors=None):
        from .build_contracts import relevant
        names=sorted(inventory(self.repo,self.prefix)) if paths is None else paths
        documents={}
        for path in names:
            if build_only and not relevant(path):continue
            try:documents[path]=self._text(path)[1]
            except (AgentError,UnicodeError,OSError):
                if errors is not None:errors.append({'kind':'unreadable_source','path':path,
                    'reason':'Source could not be analyzed; inspect format, size, links and permissions. No read authority granted.'})
        return documents

    def inspect_build(self,metadata=None,paths=None,offset=0,limit=20):
        from .build_contracts import compare_documents
        from .source_navigation import page
        if paths is not None and (not isinstance(paths,list) or any(not isinstance(p,str) for p in paths)):
            raise AgentError('invalid_build_paths')
        errors=[]
        documents=self._documents(paths,build_only=True,errors=errors)
        before={}
        for path in documents:
            try:before[path]=self.store.baseline_content(path).decode('utf-8')
            except (AgentError,KeyError,UnicodeError):pass
        result=compare_documents(before,documents,metadata or {})
        result['warnings']+=errors
        result.update(scan_complete=not errors,unreadable_files=len(errors),
                      scan_scope='recognized build/packaging files only')
        return page(result,
            ['dependencies','commands','build_systems','generator_references','recipe_facts','warnings'],offset,limit)

    def inspect_impact(self,offset=0,limit=20):
        from .patch_impact import analyze_impact
        from .source_navigation import page
        changes={}
        for path in self.candidate()['modified_paths']:
            try:
                original=self.store.baseline_content(path).decode('utf-8') if path in self.store.baseline else ''
                changes[path]=(original,self._text(path)[1])
            except (AgentError,UnicodeError):continue
        errors=[]
        result=analyze_impact(changes,self._documents(errors=errors))
        result.update(scan_complete=not errors,unreadable_files=len(errors),warnings=errors)
        return page(result,['related_sites','warnings'],offset,limit)

    def inspect_relations(self,query,relation='all',offset=0,limit=20):
        from .source_relations import analyze_relations, TEMPLATES
        from .source_navigation import page
        paths=sorted(inventory(self.repo,self.prefix))
        names=[p for p in paths if Path(p).suffix.lower() in TEXT_SUFFIXES | TEMPLATES
               or Path(p).name.lower() in TEXT_NAMES or not Path(p).suffix]
        errors=[];documents=self._documents(names,errors=errors)
        result=analyze_relations(query,documents,paths,relation)
        result.update(scan_complete=not errors,unreadable_files=len(errors),warnings=errors,
            excluded_nontext_paths=len(paths)-len(names),scan_scope='recognized text files and extensionless files; lexical analysis only')
        return page(result,['sites','artifact_paths','warnings'],offset,limit)

    def validate_citations(self, citations):
        if not isinstance(citations,list) or len(citations)>8:
            raise AgentError('invalid_reasoning_evidence')
        for citation in citations:
            if not isinstance(citation,dict) or set(citation)!={'path','sha256','offset','end_offset'}:
                raise AgentError('reasoning_requires_exact_source_citation')
            path,version=citation['path'],citation['sha256']
            start,end=citation['offset'],citation['end_offset']
            integer(start,'offset')
            integer(end,'end_offset')
            _,text,current=self._text(path)
            if end<=start or end>len(text) or current!=version or not self._covered(path,version,start,end):
                raise AgentError('reasoning_evidence_unobserved_or_stale')

    def search_text(self, query, pattern="*", offset=0, limit=200):
        self._ready()
        if not isinstance(query, str) or not query or len(query) > 1024 or not isinstance(pattern, str) or not pattern or len(pattern) > 512:
            raise AgentError("Invalid source search")
        integer(offset, "offset")
        integer(limit, "limit", 1, 200)
        matches, truncated, matched = [], False, 0
        entries = inventory(self.repo, self.prefix)
        for path in sorted(entries):
            if not fnmatch.fnmatchcase(path, pattern):
                continue
            try:
                _, text, version = self._text(path)
            except AgentError:
                continue  # Inventory can include binary/large files, not search evidence.
            source_offset = 0
            for line, content in enumerate(text.splitlines(keepends=True), 1):
                found = content.find(query)
                if found >= 0:
                    matched += 1
                    if matched <= offset:
                        source_offset += len(content)
                        continue
                    if len(matches) >= limit:
                        truncated = True
                        break
                    start = source_offset + max(0, found - 200)
                    end = min(source_offset + len(content), start + max(512, len(query)))
                    shown = text[start:end]
                    self._observe(path, version, start, end)
                    matches.append({"path": path, "line": line, "text": shown, "sha256": version,
                                    "offset": start, "end_offset": end})
                source_offset += len(content)
            if truncated:
                break
        return {"query": query, "pattern": pattern, "matches": matches, "truncated": truncated,
                "offset": offset, "next_offset": offset + len(matches) if truncated else None}

    def validate_edits(self, edits):
        """Pure preflight; transaction publication independently rechecks disk."""
        from copy import deepcopy
        cache,observed=deepcopy(self._cache),deepcopy(self._observed)
        try:
            return self._prepare(edits)
        finally:
            self._cache,self._observed=cache,observed

    def _prepare(self, edits):
        if not isinstance(edits, list) or not edits or len(edits) > MAX_FILES:
            raise AgentError("Expected a nonempty list of source edits")
        prepared, groups, size_delta, new_count = [], {}, 0, 0
        for edit in edits:
            if not isinstance(edit, dict):
                raise AgentError("Source edit must be an object")
            kind = edit.get("kind")
            allowed = {"kind", "path", "reason"}
            if kind == "replace":
                allowed |= {"expected_sha256", "content"}
            elif kind == "edit":
                allowed |= {"expected_sha256", "old_text", "new_text"}
            elif kind == "create":
                allowed |= {"content", "executable"}
            else:
                raise AgentError("Unsupported source edit kind")
            required={'kind','path','reason'} | ({'old_text','new_text'} if kind=='edit' else {'content'})
            missing=sorted(required-set(edit))
            if missing or set(edit)-allowed or not isinstance(edit.get("reason"), str) or not edit["reason"].strip() or len(edit["reason"]) > 4096:
                error=AgentError("Unexpected edit field or missing reason")
                error.refusal={'error_code':'invalid_edit_parameters','field':'edits[]',
                    'required_fields':missing or ['reason'],'allowed_fields':sorted(allowed),
                    'rejection_category':'request','retryable':True,
                    'suggested_next_action':'Correct fields for this edit kind. replace/create need content; edit needs old_text/new_text. No modification was applied.'}
                raise error
            path = edit.get("path")
            self._path(path, writing=True)
            if path in groups and (kind != 'edit' or groups[path][0]['kind'] != 'edit'):
                raise AgentError("Only local edits may share a source path in a transaction")
            groups.setdefault(path, []).append(edit)
        for path, group in groups.items():
            edit = group[0]
            kind = edit['kind']
            target = self._path(path, writing=True)
            if kind == "create":
                if target.exists():
                    raise AgentError("Create requires a nonexistent source path")
                pure = relative_path(path)
                if pure.suffix.lower() not in TEXT_SUFFIXES and pure.name.lower() not in TEXT_NAMES:
                    raise AgentError("New files must be recognized source, build or test text")
                if "executable" in edit and type(edit["executable"]) is not bool:
                    raise AgentError("Executable flag must be boolean")
                before, old, version = None, "", None
                content = edit.get("content")
                mode = 0o755 if edit.get("executable", False) else 0o644
                new_count += 1
            else:
                before, old, version = self._text(path, field="edits.path")
                observed = self._observed.get(path, {})
                ranges = observed.get('ranges', []) if observed.get('sha256') == version else []
                if edit.get("expected_sha256") != version:
                    quote = edit.get('old_text')
                    offset = max(0, old.find(quote)) if isinstance(quote, str) else 0
                    raise SourceEditError("Source SHA-256 precondition is stale",
                                          code='source_edit_stale_version', path=path,
                                          version=version, ranges=ranges, offset=offset)
                mode = stat.S_IMODE(checked_file(self.repo, path).stat().st_mode)
                if kind == "replace":
                    if not self._covered(path, version, 0, len(old)):
                        offset = ranges[0][1] if ranges and ranges[0][0] == 0 else 0
                        raise SourceEditError("Full replacement requires observation of the complete current source",
                                              code='source_edit_full_read_required', path=path,
                                              version=version, ranges=ranges, offset=offset, end_offset=len(old))
                    content = edit.get("content")
                else:
                    try:
                        local = prepare_local_edit_group(old, version, ranges, group)
                    except LocalEditError as exc:
                        raise SourceEditError(str(exc), code=exc.code, path=path, version=version,
                                              ranges=ranges, offset=exc.offset, end_offset=exc.end_offset,
                                              matches=exc.matches) from exc
                    content = local.content
            if not isinstance(content, str) or "\0" in content:
                raise AgentError("Source content must be text without NUL bytes")
            try:
                after = content.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise AgentError("Source must encode as UTF-8") from exc
            if len(after) > MAX_FILE_BYTES:
                raise AgentError("Source exceeds configured source text limit")
            if after == before:
                raise AgentError("Edit must change source content")
            if "\r\n" in old and re.search(r"(?<!\r)\n", content):
                raise AgentError("Edit must preserve CRLF line endings")
            reject_test_weakening(path, old, content, build_references=self._build_references)
            if path.endswith(".py"):
                try:
                    ast.parse(content, filename=path)
                except (SyntaxError, ValueError) as exc:
                    raise AgentError("Candidate fails Python syntax check") from exc
            size_delta += len(after) - len(before or b"")
            prepared.append({"path": path, "kind": kind, "reason": '\n'.join(item['reason'] for item in group), "before_bytes": before,
                             "after_bytes": after, "mode": mode})
        current = inventory(self.repo, self.prefix)
        self.store.check_links(current)
        if len(current) + new_count > MAX_FILES or sum(checked_source_file(self.repo, p).stat().st_size
                for p, info in current.items() if 'link' not in info) + size_delta > MAX_TREE_BYTES:
            raise AgentError("Candidate exceeds source resource limit")
        return prepared

    def _precheck(self, entries, directory, *, rollback=False):
        if self.store.links or self.store.git_markers:
            self.store.check_links()
        for entry in entries:
            target = self._path(entry["path"], writing=True)
            before = self.store.blob(directory, entry, "before")
            after = self.store.blob(directory, entry, "after")
            if target.exists():
                actual = target.read_bytes()
                mode = stat.S_IMODE(target.stat().st_mode)
                expected = [(after, entry["after"]["mode"])] if rollback else []
                if before is not None:
                    expected.append((before, entry["before"]["mode"]))
                if (actual, mode) not in expected:
                    raise AgentError("Source changed before transaction publication or recovery")
            elif before is not None:
                raise AgentError("Existing transaction source disappeared")

    def _temporary(self, directory, entry):
        index = entry.get("index")
        integer(index, "transaction entry index", 0, MAX_FILES)
        parent = relative_path(entry["path"]).parent
        expected = (parent / f".bb-publish-{directory.name}-{index}").as_posix()
        if entry.get("temporary") != expected or not re.fullmatch(r"[0-9a-f]{32}", directory.name):
            raise AgentError("Invalid journaled publication temporary path")
        return checked_target(self.repo, expected)

    def _publish(self, directory, entry, side):
        target = self._path(entry["path"], writing=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._temporary(directory, entry)
        data = self.store.blob(directory, entry, side)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            no_links(temporary)
            os.chmod(temporary, entry[side]["mode"])
            self._path(entry["path"], writing=True)
            os.replace(temporary, target)
        finally:
            if temporary.exists():
                checked_file(self.repo, entry["temporary"]).unlink()

    def _cleanup_temporaries(self, directory, entries):
        for entry in entries:
            target = self._temporary(directory, entry)
            if target.exists():
                checked_file(self.repo, entry["temporary"]).unlink()

    def _rollback(self, directory, journal):
        # Recheck every participant before the first restoration. A link or
        # unrelated external change leaves a pending journal for safe retry.
        self._cleanup_temporaries(directory, journal["entries"])
        self._precheck(journal["entries"], directory, rollback=True)
        journal["status"] = "rolling_back"
        write_json(no_links(directory / "journal.json"), journal)
        for entry in reversed(journal["entries"]):
            target = self._path(entry["path"], writing=True)
            before = self.store.blob(directory, entry, "before")
            if before is None:
                if target.exists():
                    if digest(target.read_bytes()) != entry["after"]["sha256"]:
                        raise AgentError("Created source changed during rollback")
                    target.unlink()
            else:
                self._publish(directory, entry, "before")
            self._cache.pop(entry["path"], None)
            self._observed.pop(entry["path"], None)
        journal["status"] = "rolled_back"
        write_json(no_links(directory / "journal.json"), journal)

    def recover(self):
        if self.store.links or self.store.git_markers:
            self.store.check_links()
        recovered = []
        for directory, journal in self.store.journals():
            status = journal.get("status")
            if status in {"committed", "rolled_back"}:
                continue
            if status not in {"staged", "publishing", "rolling_back"}:
                raise AgentError("Unknown transaction recovery status")
            self._rollback(directory, journal)
            recovered.append({"transaction_id": directory.name, "status": "rolled_back"})
        return recovered

    def apply_edits(self, edits):
        self._ready()
        prepared = self._prepare(edits)
        transaction_id = uuid.uuid4().hex
        directory = no_links(self.store.transactions / transaction_id)
        directory.mkdir(mode=0o700)
        entries = []
        for index, op in enumerate(prepared):
            entry = {key: op[key] for key in ("path", "kind", "reason")}
            entry["index"] = index
            entry["temporary"] = (relative_path(op["path"]).parent / f".bb-publish-{transaction_id}-{index}").as_posix()
            entry["before"] = None
            if op["before_bytes"] is not None:
                name = f"{index}-before.bin"
                atomic_write(directory / name, op["before_bytes"], op["mode"])
                entry["before"] = {"blob": name, "sha256": digest(op["before_bytes"]), "mode": op["mode"]}
            name = f"{index}-after.bin"
            atomic_write(directory / name, op["after_bytes"], op["mode"])
            entry["after"] = {"blob": name, "sha256": digest(op["after_bytes"]),
                              "mode": stat.S_IMODE((directory / name).stat().st_mode)}
            entries.append(entry)
        journal = {"schema_version": "source-transaction.1", "workspace": str(self.repo), "created_ns": time.time_ns(),
                   "status": "staged", "entries": entries, "published": []}
        write_json(directory / "journal.json", journal)
        try:
            self._precheck(entries, directory)
            journal["status"] = "publishing"
            write_json(directory / "journal.json", journal)
            for entry in entries:
                # Paths and bytes are rechecked immediately before each publish.
                self._precheck([entry], directory)
                self._publish(directory, entry, "after")
                self._cache.pop(entry["path"], None)
                self._observed.pop(entry["path"], None)
                journal["published"].append(entry["path"])
                write_json(directory / "journal.json", journal)
            journal["status"] = "committed"
            write_json(directory / "journal.json", journal)
        except BaseException:
            self._rollback(directory, journal)
            raise
        candidate = self.candidate()
        return {"transaction_id": transaction_id, "status": "committed", "modified_paths": candidate["modified_paths"],
                "checks": [{"id": "policy", "status": "passed"}], **candidate}

    def candidate(self):
        self._ready()
        return self.store.candidate()

    def replay(self, destination):
        self._ready()
        return self.store.replay(destination)
