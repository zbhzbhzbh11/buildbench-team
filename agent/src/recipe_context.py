"""Literal recipe declarations with stage and branch context, never evaluation."""
import re
from pathlib import PurePosixPath


RPM_STAGES = {'%prep','%build','%install','%check','%generate_buildrequires',
              '%package','%description','%files','%changelog','%clean'}
MAKE_NAMES = {'rules','makefile','gnumakefile','makefile.am','makefile.in'}
BRANCHES = {
    'make': (r'^(?:ifeq|ifneq|ifdef|ifndef)\b',
             r'^else(?:\s+((?:ifeq|ifneq|ifdef|ifndef)\b.*))?$', r'^endif$'),
    'rpm': (r'^%if(?:arch|narch|os|nos)?\b',
            r'^(?:%else|(%elif(?:arch|narch|os|nos)?\b.*))$', r'^%endif$'),
    'cmake': (r'^if\s*\(', r'^(?:(elseif\s*\(.*)|else\s*\(.*\))$', r'^endif\s*\(.*\)$'),
}
CMAKE_TOKENS = re.compile(
    r'#?\[(?P<equals>=*)\[.*?\](?P=equals)\]|"(?:\\.|[^"\\])*"|\\.|#[^\n]*|[()]',
    re.S,
)


def recipe_dialect(path):
    name = PurePosixPath(path).name.lower()
    if name.endswith('.spec'):
        return 'rpm'
    if name in MAKE_NAMES or name.endswith(('.mk', '.am')):
        return 'make'
    if name == 'cmakelists.txt' or name.endswith('.cmake'):
        return 'cmake'
    return None


def make_directive(line):
    escaped=False
    for index,char in enumerate(line):
        if char=='#' and not escaped:return line[:index].rstrip()
        escaped=not escaped if char=='\\' else False
    return line


def recipe_lines(text, join_continuations):
    """Retain original source offsets while joining literal recipe continuations."""
    parts = []
    offset = start = 0
    first = 1
    for number, raw in enumerate(text.splitlines(keepends=True), 1):
        if not parts:
            first, start = number, offset
        offset += len(raw)
        line = raw.rstrip('\r\n')
        if join_continuations and line.endswith('\\') and raw.endswith('\n'):
            parts.append(line[:-1])
            continue
        yield first, start, offset - len(raw) + len(line), ' '.join([*parts, line])
        parts.clear()
    if parts:
        yield first, start, offset, ' '.join(parts)


def cmake_recipe_lines(text):
    """Keep complete multiline predicates, ignoring delimiters in quotes and comments."""
    def mask(token):
        return re.sub(r'[^\r\n]', ' ', token)

    code = CMAKE_TOKENS.sub(lambda m: mask(m[0]) if m[0].startswith('#') else m[0], text)
    delimiters = CMAKE_TOKENS.sub(lambda m: m[0] if m[0] in {'(', ')'} else mask(m[0]), code)
    start = offset = depth = 0
    first = 1
    for number, raw in enumerate(delimiters.splitlines(keepends=True), 1):
        offset += len(raw)
        depth += raw.count('(') - raw.count(')')
        if depth > 0:
            continue
        statement = code[start:offset].rstrip('\r\n')
        yield first, start, start + len(statement), statement
        start, first, depth = offset, number + 1, 0
    if start < offset:
        yield first, start, offset, code[start:offset]


def cmake_predicate(code):
    """Ignore layout outside literals while preserving quoted argument values."""
    parts = []
    offset = 0
    for token in CMAKE_TOKENS.finditer(code):
        parts.append(re.sub(r'[ \t\r\n]+', ' ', code[offset:token.start()]))
        parts.append(token[0])
        offset = token.end()
    parts.append(re.sub(r'[ \t\r\n]+', ' ', code[offset:]))
    return ''.join(parts).strip()


def scoped_recipe_rows(path, text):
    """Yield literal recipe statements and their enclosing branch predicates."""
    dialect = recipe_dialect(path)
    flags = re.I | re.S if dialect == 'cmake' else 0
    conditions = []
    rows = cmake_recipe_lines(text) if dialect == 'cmake' else recipe_lines(text, dialect in {'make', 'rpm'})
    for number, start, end, raw in rows:
        command = dialect == 'make' and raw.startswith('\t')
        code = make_directive(raw) if dialect in {'make', 'rpm'} and not command else raw
        line = code.strip()
        if not line or line.startswith('#'):
            continue
        if dialect and not command:
            opening, alternate, closing = BRANCHES[dialect]
            if re.match(opening, line, flags):
                conditions.append([cmake_predicate(line) if dialect == 'cmake' else line])
                continue
            alternative = re.match(alternate, line, flags)
            if alternative:
                if conditions:
                    branch = conditions[-1]
                    prefix = '%else of ' if dialect == 'rpm' else 'else of '
                    branch[-1] = prefix + branch[-1]
                    if alternative[1]:
                        condition = alternative[1]
                        branch.append(cmake_predicate(condition) if dialect == 'cmake' else condition)
                continue
            if re.match(closing, line, flags):
                if conditions:
                    conditions.pop()
                continue
        yield number, start, end, code, tuple(value for branch in conditions for value in branch)


def recipe_facts(path, text):
    dialect = recipe_dialect(path)
    if dialect not in {'make', 'rpm'}:
        return []
    rpm = dialect == 'rpm'
    facts=[]
    stage='preamble' if rpm else 'global'
    for number, _, _, raw, conditions in scoped_recipe_rows(path, text):
        line=raw.strip()
        displayed_conditions = [condition[:500] for condition in conditions[-16:]]
        if rpm:
            keyword=line.split()[0]
            if keyword in RPM_STAGES:
                stage=keyword
                facts.append({'path':path,'line':number,'kind':'stage','stage':stage,
                              'conditions':displayed_conditions,'value':line[:1024]})
                continue
            macro=re.match(r'^%(?:global|define)\s+(\S+)\s+(.*)',line)
            dependency=re.match(r'^(BuildRequires|Requires|Provides)\s*:\s*(.*)',line,re.I)
            if macro:
                kind,key,value='macro',macro[1],macro[2]
            elif dependency:
                kind,key,value='dependency_declaration',dependency[1],dependency[2]
            elif stage in {'%prep','%build','%install','%check','%generate_buildrequires'}:
                kind,key,value='command','',line
            else:
                continue
        else:
            variable=re.match(r'^(?:export\s+)?([\w.+-]+)\s*([:+?!]?=)\s*(.*)',line)
            target=re.match(r'^([\w./%+ -]+):(?!=)(.*)',line)
            if raw.startswith('\t'):
                kind,key,value='command','',line
            elif variable:
                kind,key,value='variable',variable[1],variable[2]+' '+variable[3]
            elif target:
                stage=target[1].strip()
                kind,key,value='target',stage,target[2].strip()
            else:
                continue
        facts.append({'path':path,'line':number,'kind':kind,'name':key,'value':value[:1024],
                      'stage':stage,'conditions':displayed_conditions,
                      'interpretation':'literal declaration; branches, macros and commands not evaluated'})
    return facts
