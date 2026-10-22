"""Conservative, offline test-contract checks; never execute target code.

Python uses the standard AST. Other supported languages use a comment/string
aware token comparison, permitting import/include/open compatibility changes.
For those languages a test-bearing translation unit is deliberately frozen
outside imports: lexical checks do not establish control-flow equivalence.
Build descriptions supply positive registration evidence only, never authority
to edit. Callers must supply original repository snapshots, not model claims.
This guard cannot establish semantic equivalence of imports, dependencies,
macros, dynamic discovery or arbitrary programs. Allowed is not verified.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from collections.abc import Mapping


@dataclass(frozen=True)
class TestContract:
    language: str
    origin: str = 'production'
    capabilities: tuple[str, ...] = ()


@dataclass(frozen=True)
class ContractDecision:
    allowed: bool
    reason: str
    capabilities: tuple[str, ...]
    semantic_safety_proven: bool = False


LANGUAGES = {'.py': 'python', '.ml': 'ocaml', '.mli': 'ocaml', '.go': 'go',
             '.rs': 'rust', '.c': 'c', '.h': 'c', '.cc': 'cpp', '.cpp': 'cpp',
             '.cxx': 'cpp', '.hpp': 'cpp'}
REGISTRATION = re.compile(r'\b(?:add_test|test)\s*\(|\(\s*tests?\b|^\s*(?:TESTS|check_PROGRAMS)\s*[:+?]?=', re.M)


def _lex(text: str, language: str) -> tuple[str, ...]:
    """Retain syntax, including C directive boundaries, and ignore comments."""
    if language in {'c', 'cpp', 'build'}:
        # C preprocessing and Make recipes splice escaped newlines before
        # recognizing comments; adding a splice can swallow retained checks.
        text = re.sub(r'\\\r?\n', '', text)
    # OCaml permits nested comments. Keep quoted strings opaque in all modes.
    out, index, depth = [], 0, 0
    c_directive = False
    c_comments = language in {'c', 'cpp', 'go', 'rust'}
    token = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`[^`]*`|[A-Za-z_]\w*|\d+|[^\s]', re.S)
    while index < len(text):
        if text[index] == '\n' and c_directive:
            out.append('<directive-end>')
            c_directive = False
        if language == 'build' and text[index] == '#':
            end = text.find('\n', index)
            index = len(text) if end < 0 else end + 1
            continue
        if language == 'ocaml' and text.startswith('(*', index):
            depth, index = 1, index + 2
            while depth and index < len(text):
                if text.startswith('(*', index):
                    depth, index = depth + 1, index + 2
                elif text.startswith('*)', index):
                    depth, index = depth - 1, index + 2
                else:
                    index += 1
            if depth:
                out.append('<unterminated-comment>')
            continue
        if c_comments and text.startswith('//', index):
            end = text.find('\n', index)
            # Leave the newline for directive termination below.
            index = len(text) if end < 0 else end
            continue
        if c_comments and text.startswith('/*', index):
            end = text.find('*/', index + 2)
            if end < 0:
                out.append('<unterminated-comment>')
            index = len(text) if end < 0 else end + 2
            continue
        match = token.match(text, index)
        if match:
            out.append(match.group())
            if language in {'c', 'cpp'} and match.group() == '#':
                c_directive = True
            index = match.end()
        else:
            index += 1
    if c_directive:
        out.append('<directive-end>')
    return tuple(out)


def _registered(path: str, references) -> bool:
    if not isinstance(references, Mapping):
        return False
    source = PurePosixPath(path)
    # Source path/stem must occur as an exact build token, not a substring.
    for build_path, content in references.items():
        if not isinstance(content, str) or not REGISTRATION.search(content):
            continue
        parent = PurePosixPath(build_path).parent
        candidates = {source.as_posix(), source.name, source.stem}
        try:
            candidates.add(source.relative_to(parent).as_posix())
        except ValueError:
            pass
        atoms = set(re.findall(r'[\w./+-]+', content))
        if atoms & candidates:
            return True
    return False


def classify_test_contract(path: str, content: str, build_references=()) -> TestContract:
    source = PurePosixPath(path)
    language = LANGUAGES.get(source.suffix.lower(), 'unknown')
    if language == 'unknown' and REGISTRATION.search(content):
        return TestContract('build', 'test_registration', ('registration-statements', 'control-context'))
    if _registered(path, build_references):
        return TestContract(language, 'registered_test', ('build-registration', 'python-ast' if language == 'python' else 'lexical-contract'))
    recognized = False
    if language == 'python':
        try:
            tree = ast.parse(content)
            recognized = any(
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith('test')
                or isinstance(node, ast.ClassDef) and (node.name.startswith('Test') or any(ast.unparse(base).endswith('TestCase') for base in node.bases))
                for node in ast.walk(tree))
        except (SyntaxError, ValueError):
            pass
    else:
        tokens = ' '.join(_lex(content, language))
        patterns = {
            'go': r'\bfunc\s+(?:Test|Benchmark|Fuzz)\w*\s*\(.*?\*\s*testing\s*\.\s*(?:T|B|F)\b',
            'rust': r'#\s*\[\s*(?:(?:\w+\s*:\s*:\s*)*test\s*\]|cfg\s*\(\s*test\s*\))',
            'ocaml': r'>\s*:\s*:[\s:]*|\b(?:Alcotest|OUnit2?|run_test_tt_main|test_case|assert_equal|assert_bool)\b',
            'c': r'\b(?:TEST\w*|ASSERT_\w+|EXPECT_\w+|g_test_add\w*)\s*\(|\bmain\s*\([^)]*\).*\bassert\s*\(',
            'cpp': r'\b(?:TEST\w*|ASSERT_\w+|EXPECT_\w+|CHECK\w*)\s*\(|\bmain\s*\([^)]*\).*\bassert\s*\(',
        }
        recognized = bool(re.search(patterns.get(language, r'(?!)'), tokens, re.S))
    parts = [part.lower() for part in source.parts]
    named = any(part.startswith('test') or part in {'testing', 'spec', 'specs'} or
                re.search(r'(?:_test\.|\.test\.|\.spec\.)', part) for part in parts)
    if recognized or named:
        return TestContract(language, 'source_test' if recognized else 'test_path',
                            ('python-ast' if language == 'python' else 'lexical-contract',))
    return TestContract(language)


def _python_contract(text: str):
    tree = ast.parse(text)
    # Imports may change for compatibility. Freeze other executable syntax,
    # including discovery, statement order, exception paths and helper bodies.
    class WithoutImports(ast.NodeTransformer):
        def visit_Import(self, node):
            return None

        def visit_ImportFrom(self, node):
            return None
    return ast.dump(WithoutImports().visit(tree), include_attributes=False)


def _without_imports(text: str, language: str) -> tuple[str, ...]:
    tokens = _lex(text, language)
    # Work on lexical tokens so imports in comments/string literals cannot
    # hide executable code. Only top-level directives are omitted.
    out, index, brace_depth = [], 0, 0
    while index < len(tokens):
        item = tokens[index]
        if brace_depth == 0:
            if language in {'c', 'cpp'} and item == '#' and index + 2 < len(tokens) and tokens[index + 1] == 'include':
                end = index + 2
                if tokens[end] == '<':
                    while end < len(tokens) and tokens[end] != '>':
                        end += 1
                index = end + 1
                continue
            if language == 'ocaml' and item == 'open':
                end = index + 1
                if end < len(tokens) and tokens[end] == '!':
                    end += 1
                if end < len(tokens) and re.fullmatch(r'[A-Z]\w*', tokens[end]):
                    end += 1
                    while end + 1 < len(tokens) and tokens[end] == '.' and re.fullmatch(r'[A-Z]\w*', tokens[end + 1]):
                        end += 2
                    index = end
                    continue
            if language == 'rust' and item == 'use':
                end = index + 1
                while end < len(tokens) and tokens[end] != ';':
                    end += 1
                index = min(end + 1, len(tokens))
                continue
            if language == 'go' and item == 'import':
                end = index + 1
                if end < len(tokens) and tokens[end] == '(':
                    while end < len(tokens) and tokens[end] != ')':
                        end += 1
                elif end + 1 < len(tokens) and not tokens[end].startswith('"'):
                    end += 1  # optional import alias
                index = end + 1
                continue
        out.append(item)
        brace_depth += (item == '{') - (item == '}')
        index += 1
    return tuple(out)


def _build_contract(text: str):
    # Freeze complete registration descriptions: target/source edges, properties,
    # variables and nested actions all affect discovery. Without build-language
    # parsers, extracting only add_test/test lines would authorize bypasses.
    # Make assignments/recipes depend on line boundaries. Retain physical
    # nonempty lines and continuation state; this deliberately also refuses
    # otherwise harmless rewrapping in build languages without a parser.
    lines = []
    for line in text.splitlines():
        tokens = _lex(line, 'build')
        continued = line.endswith('\\')
        if tokens or continued:
            lines.append((tokens, continued))
    return tuple(lines)


def check_test_contract(before: str, after: str, contract: TestContract) -> ContractDecision:
    capabilities = contract.capabilities or ('conservative-static-contract',)
    def result(allowed, reason):
        return ContractDecision(allowed, reason, capabilities)
    if before == after or contract.origin == 'production':
        return result(True, 'unchanged' if before == after else 'no_test_contract_detected')
    if contract.language == 'unknown':
        return result(False, 'unsupported_test_language: retain test execution and edit a supported compatibility boundary')
    try:
        if contract.language == 'python':
            unchanged = _python_contract(before) == _python_contract(after)
        elif contract.language == 'build':
            unchanged = _build_contract(before) == _build_contract(after)
        else:
            unchanged = _without_imports(before, contract.language) == _without_imports(after, contract.language)
    except (SyntaxError, ValueError):
        return result(False, 'test_source_syntax_invalid')
    return result(unchanged, 'static_test_contract_retained' if unchanged else 'test_execution_removed_or_disabled')
