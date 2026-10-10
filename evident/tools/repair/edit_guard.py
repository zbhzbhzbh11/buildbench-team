"""Targeted checks for observed unsafe edits; this is not a semantic verifier."""
import hashlib
import ast
import re
import textwrap
from collections import Counter
from pathlib import PurePosixPath


class EditRejected(ValueError):
    pass


def is_test_path(name: str) -> bool:
    path = PurePosixPath(name.replace('\\', '/'))
    return (any(part in {'test', 'tests', 'testing'} for part in path.parts)
            or path.name in {'test.py', 'tests.py'}
            or path.name.startswith('test_') or path.name.endswith('_test.py'))


_ASSERT_ALIASES = {'assertEquals': 'assertEqual', 'assertNotEquals': 'assertNotEqual',
                   'assert_': 'assertTrue', 'failUnless': 'assertTrue', 'failIf': 'assertFalse'}
_MOCK_ALIASES = {'called_with': 'assert_called_with', 'called_once_with': 'assert_called_once_with'}


def _compat_test_tree(text: str):
    """Canonicalize only enumerated API migrations; all other executable AST must match."""
    tree = ast.parse(textwrap.dedent(text))
    class Migration(ast.NodeTransformer):
        def visit_Attribute(self, node):
            node = self.generic_visit(node)
            node.attr = _ASSERT_ALIASES.get(node.attr, node.attr)
            return node

        def visit_Assert(self, node):
            node = self.generic_visit(node)
            call = node.test
            if node.msg is None and isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr in {*_MOCK_ALIASES, *_MOCK_ALIASES.values()}:
                call.func.attr = _MOCK_ALIASES.get(call.func.attr, call.func.attr)
                return ast.Expr(value=call)
            return node

        def visit_Expr(self, node):
            node = self.generic_visit(node)
            if isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute):
                node.value.func.attr = _MOCK_ALIASES.get(node.value.func.attr, node.value.func.attr)
            return node

        def visit_With(self, node):
            node = self.generic_visit(node)
            if len(node.items) != 1:
                return node
            call = node.items[0].context_expr
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name) and call.func.value.id == 'warnings'
                    and call.func.attr == 'catch_warnings' and not call.args
                    and len(call.keywords) == 1 and call.keywords[0].arg == 'record'
                    and isinstance(call.keywords[0].value, ast.Constant) and call.keywords[0].value.value is True
                    and node.body and isinstance(node.body[0], ast.Expr)
                    and ast.dump(node.body[0].value) == ast.dump(ast.parse('warnings.simplefilter("always")').body[0].value)):
                node.items[0].context_expr = ast.parse('pytest.warns(None)').body[0].value
                node.body = node.body[1:]
            return node
    tree = Migration().visit(tree)
    # A warnings import is allowed only alongside an actual warning recorder migration.
    if any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
           and n.func.value.id == 'pytest' and n.func.attr == 'warns' and len(n.args) == 1
           and isinstance(n.args[0], ast.Constant) and n.args[0].value is None for n in ast.walk(tree)):
        tree.body = [n for n in tree.body if not (isinstance(n, ast.Import) and len(n.names) == 1
                                                and n.names[0].name == 'warnings' and n.names[0].asname is None)]
    return ast.dump(tree, include_attributes=False)


def _evidenced_migration(before: str, after: str, evidence: dict | None) -> bool:
    if not evidence:
        return False
    try:
        source=ast.parse(evidence.get('original_source',''))
        original=ast.parse(textwrap.dedent(before))
        proposed=ast.parse(textwrap.dedent(after))
        old_calls=[n for n in ast.walk(original) if isinstance(n,ast.Call)]
        new_calls=[n for n in ast.walk(proposed) if isinstance(n,ast.Call)]
        if len(old_calls)!=len(new_calls):return False
        actual=[n for n in ast.walk(source) if isinstance(n,ast.Call)]
        changed=False
        for old,new in zip(old_calls,new_calls):
            if not isinstance(new.func,ast.Attribute) or new.func.attr not in {'assert_called_with','assert_called_once_with'}:continue
            if ast.dump(old.func)!=ast.dump(new.func) or [ast.dump(x) for x in old.args]!=[ast.dump(x) for x in new.args]:continue
            old_keywords={k.arg:ast.dump(k.value) for k in old.keywords}
            new_keywords={k.arg:ast.dump(k.value) for k in new.keywords}
            if any(new_keywords.get(k)!=v for k,v in old_keywords.items()) or None in new_keywords:continue
            added={k:v for k,v in new_keywords.items() if k not in old_keywords}
            if not added:continue
            target=new.func.value
            matched=[c for c in actual if ast.dump(c.func)==ast.dump(target)]
            if not matched or not all(all({k.arg:ast.dump(k.value) for k in c.keywords}.get(k)==v for k,v in added.items()) for c in matched):continue
            new.keywords=[k for k in new.keywords if k.arg not in added]
            changed=True
        if changed and ast.dump(original)==ast.dump(proposed):return True
        for approved in evidence.get('approved_test_migrations',[]):
            if (approved.get('expected_basis') and approved.get('before_sha256')==hashlib.sha256(before.encode()).hexdigest()
                    and approved.get('after_sha256')==hashlib.sha256(after.encode()).hexdigest()):
                def assertions(tree):
                    return [ast.dump(n) for n in ast.walk(tree) if isinstance(n,ast.Assert) or isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr.startswith('assert')]
                def tests(tree):return sum(isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name.startswith('test') for n in ast.walk(tree))
                return assertions(original)==assertions(ast.parse(textwrap.dedent(after))) and tests(original)==tests(ast.parse(textwrap.dedent(after)))
    except (SyntaxError,TypeError,ValueError):pass
    return False


def _review_test_migration(before: str, after: str, evidence: dict | None = None) -> None:
    if _evidenced_migration(before,after,evidence):
        return
    try:
        before_tree = ast.parse(textwrap.dedent(before))
        after_tree = ast.parse(textwrap.dedent(after))
        def obsolete_warning_count(tree):
            return sum(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                       and isinstance(n.func.value, ast.Name) and n.func.value.id == 'pytest'
                       and n.func.attr == 'warns' and len(n.args) == 1
                       and isinstance(n.args[0], ast.Constant) and n.args[0].value is None for n in ast.walk(tree))
        if obsolete_warning_count(after_tree) > obsolete_warning_count(before_tree):
            raise EditRejected('review_required: do not introduce obsolete pytest.warns(None)')
        if obsolete_warning_count(before_tree) > obsolete_warning_count(after_tree):
            recorder_names = {item.optional_vars.id for node in ast.walk(after_tree) if isinstance(node, ast.With)
                for item in node.items if isinstance(item.optional_vars, ast.Name)
                and isinstance(item.context_expr, ast.Call) and isinstance(item.context_expr.func, ast.Attribute)
                and isinstance(item.context_expr.func.value, ast.Name) and item.context_expr.func.value.id == 'warnings'
                and item.context_expr.func.attr == 'catch_warnings'}
            if any(isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in recorder_names
                   for n in ast.walk(after_tree)):
                raise EditRejected('review_required: pytest recorder methods/attributes may differ from a warnings list; preserve checks with proven list-compatible access')
        obsolete = {*_ASSERT_ALIASES, *_MOCK_ALIASES}
        before_names = Counter(n.attr for n in ast.walk(before_tree) if isinstance(n, ast.Attribute) and n.attr in obsolete)
        after_names = Counter(n.attr for n in ast.walk(after_tree) if isinstance(n, ast.Attribute) and n.attr in obsolete)
        if after_names - before_names:
            raise EditRejected('review_required: compatibility migration must not introduce obsolete APIs')
        def imports_warnings(tree):
            return any(isinstance(n, ast.Import) and any(a.name == 'warnings' and a.asname is None for a in n.names) for n in ast.walk(tree))
        if imports_warnings(before_tree) and not imports_warnings(after_tree):
            raise EditRejected('review_required: retain the original warnings import')
        for node in ast.walk(after_tree):
            if (isinstance(node, ast.Assert) and isinstance(node.test, ast.Call)
                    and isinstance(node.test.func, ast.Attribute) and node.test.func.attr in _MOCK_ALIASES.values()):
                raise EditRejected('review_required: Mock assertion returns None; remove the outer assert and keep all arguments')
        if _compat_test_tree(before) == _compat_test_tree(after):
            # New warnings references must actually be bound, not rely on an invented global.
            uses_recorder = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                                and isinstance(n.func.value, ast.Name) and n.func.value.id == 'warnings'
                                and n.func.attr == 'catch_warnings' for n in ast.walk(after_tree))
            if uses_recorder and not any(isinstance(n, ast.Import) and any(a.name == 'warnings' and a.asname is None for a in n.names) for n in ast.walk(after_tree)):
                raise EditRejected('review_required: warning recorder requires import warnings')
            return
    except SyntaxError:
        pass
    raise EditRejected('review_required: test changes must be an enumerated compatibility migration retaining inputs, calls and assertions')


def _patch_test_views(text: str) -> dict:
    views, path = {}, None
    in_hunk = False
    for line in text.splitlines():
        if line.startswith('+++ '):
            path = line[4:].split('\t')[0].removeprefix('b/')
            in_hunk = False
            if is_test_path(path):
                views.setdefault(path, [[], []])
        elif line.startswith('@@ '):
            in_hunk = True
        elif line.startswith(('diff ', '--- ')):
            in_hunk = False
        elif in_hunk and path in views:
            if line.startswith((' ', '-')):
                views[path][0].append(line[1:])
            if line.startswith((' ', '+')):
                views[path][1].append(line[1:])
    return {name: ('\n'.join(old), '\n'.join(new)) for name, (old, new) in views.items()}


def review_change(name: str, before: str, after: str, migration_evidence: dict | None = None) -> None:
    if before == after:
        return
    if is_test_path(name):
        _review_test_migration(before, after, migration_evidence)
    path = PurePosixPath(name)
    added = Counter(after.splitlines()) - Counter(before.splitlines())
    new_lines = '\n'.join(added.elements())
    if re.search(r'(?m)^\+\+\+\s+.*(?:/tests?/|test_)', before + '\n' + after):
        old_views, new_views = _patch_test_views(before), _patch_test_views(after)
        if not new_views or set(old_views) - set(new_views):
            raise EditRejected('review_required: test patch removed or uninspectable')
        for test_name, (old, new) in new_views.items():
            previous = old_views.get(test_name)
            if previous:
                if previous[0] != old:
                    raise EditRejected('review_required: original test patch context changed')
                _review_test_migration(previous[1], new, migration_evidence)
            else:
                _review_test_migration(old, new, migration_evidence)
    dangerous = r'(?:--ignore(?:=|\s)|--deselect|\bIGNORED_CHECKS\b|\bskip_python313\b|\bpytest\.skip\b|\bpytest\.mark\.(?:skip|xfail)\b|@(?:unittest\.)?skip|\|\|\s*(?:true|:)|\bpytest\b[^\n]*\s-k\s)'
    if re.search(dangerous, new_lines):
        raise EditRejected('policy_rejected: new test skipping or ignored failures')
    if path.suffix in {'.spec', '.patch'} or path.name in {'setup.py', 'setup.cfg', 'pyproject.toml', 'tox.ini'} or path.name.startswith('requirements'):
        if re.search(r'python(?:3\.(?:11|12)|311|312)\b', new_lines):
            raise EditRejected('policy_rejected: changing to an older Python runtime')
        if path.suffix == '.spec':
            runtime = r'(?m)^\s*%(?:define|global)\s+(?:pythons|python_flavors|skip_python\w*)\s+.*$'
            if [line.strip() for line in re.findall(runtime, before)] != [line.strip() for line in re.findall(runtime, after)]:
                raise EditRejected('policy_rejected: Python flavor configuration is fixed')
            if '%check' in before and '%check' not in after:
                raise EditRejected('policy_rejected: removing %check')
            def test_commands(text):
                text = '\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('#'))
                match = re.search(r'(?ms)^\s*%check\b(.*?)(?=^\s*%(?:prep|build|install|files|changelog|clean|package|description|generate_buildrequires)\b|\Z)', text)
                return set(re.findall(r'(?:%pytest\w*|\bpytest\b|\bpy\.test\b|\bunittest\b|\bctest\b|\btox\b|\bmeson\s+test\b)', match.group(1))) if match else set()
            if not test_commands(before).issubset(test_commands(after)):
                raise EditRejected('policy_rejected: original test command removed or disabled')
        # Deliberately limited to added dependency upper bounds, not all '<' operators.
        if re.search(r'(?:BuildRequires|Requires|pytest|install_requires|dependencies)[^\n]*<\s*=?\s*\d', new_lines):
            raise EditRejected('review_required: new dependency upper bound may force a downgrade')
    if len(before.splitlines()) >= 100 and len(after.splitlines()) < len(before.splitlines()) / 5:
        raise EditRejected('review_required: severe file truncation')


def edited_text(original: str, expected_sha256: str, edits: list[dict]) -> str:
    if hashlib.sha256(original.encode('utf-8')).hexdigest() != expected_sha256:
        raise EditRejected('File SHA-256 changed; read a new snapshot')
    if not edits:
        raise EditRejected('No edits supplied')
    ranges = []
    for edit in edits:
        if set(edit) != {'old_text', 'new_text'} or not all(isinstance(v, str) for v in edit.values()):
            raise EditRejected('Each edit requires only old_text and new_text strings')
        old = edit['old_text']
        if not old or original.count(old) != 1:
            raise EditRejected('old_text must match exactly once')
        start = original.index(old)
        ranges.append((start, start + len(old), edit['new_text']))
    ranges.sort()
    if any(a[1] > b[0] for a, b in zip(ranges, ranges[1:])):
        raise EditRejected('Overlapping edits')
    if len(original.splitlines()) >= 100 and any(a == 0 and b == len(original) for a, b, _ in ranges):
        raise EditRejected('Whole-file replacement is disabled; use a local edit')
    result = original
    for start, end, replacement in reversed(ranges):
        result = result[:start] + replacement + result[end:]
    return result
