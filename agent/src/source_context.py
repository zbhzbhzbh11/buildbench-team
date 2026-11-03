"""Bounded source navigation. Heuristics never assert language semantics."""
from __future__ import annotations
import ast
import bisect
import re
from pathlib import PurePosixPath


def _masked(text):
    # Keep offsets/newlines; exclude braces inside ordinary C-family strings,
    # comments and Rust raw strings. Unsupported syntax remains heuristic.
    pattern = (r'(?:u8|u|U|L)?R"(?P<c_delim>[^\s()\\]{0,16})\([\s\S]*?\)(?P=c_delim)"'
               r'|r(?P<r_delim>#{0,16})"[\s\S]*?"(?P=r_delim)'
               r'|/\*[\s\S]*?\*/|//[^\r\n]*|`(?:\\.|[^`\\])*`'
               r'|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'')
    return re.sub(pattern, lambda m: ''.join('\n' if c == '\n' else ' ' for c in m[0]), text)


def _ocaml_masked(text):
    chars=list(text)
    def blank(start,end):
        for n in range(start,end):
            if chars[n]!='\n':chars[n]=' '
    i=0
    while i<len(text):
        start=i
        if text.startswith('(*',i):
            i+=2;depth=1
            while i<len(text) and depth:
                if text.startswith('(*',i):depth+=1;i+=2
                elif text.startswith('*)',i):depth-=1;i+=2
                else:i+=1
            blank(start,i)
        elif text[i]=='"':
            i+=1
            while i<len(text):
                if text[i]=='\\':i=min(len(text),i+2)
                elif text[i]=='"':i+=1;break
                else:i+=1
            blank(start,i)
        else:
            quoted=re.match(r'\{([a-z_]*)\|',text[i:i+128]) if text[i]=='{' else None
            if quoted:
                end=text.find('|'+quoted[1]+'}',i+len(quoted[0]))
                i=len(text) if end<0 else end+len(quoted[1])+2
                blank(start,i)
            else:i+=1
    return ''.join(chars)


def select_context(text, path, query, occurrence=None, limit=12000):
    """Return exact Unicode offsets; refuse ambiguous hits rather than guessing."""
    if (not isinstance(query, str) or not 1 <= len(query) <= 512
            or type(limit) is not int or not 128 <= limit <= 32768
            or (occurrence is not None and (type(occurrence) is not int or occurrence < 1))):
        raise ValueError('invalid_context_parameters')
    hits = [m.start() for m in re.finditer(re.escape(query), text)]
    if not hits:
        raise ValueError('context_query_not_found')
    if len(hits) > 1 and occurrence is None:
        raise ValueError('context_query_ambiguous: choose occurrence from search_text')
    if (occurrence or 1) > len(hits):
        raise ValueError('context_occurrence_out_of_range')
    anchor = hits[(occurrence or 1) - 1]
    starts = [0] + [m.end() for m in re.finditer('\n', text)]
    line = bisect.bisect_right(starts, anchor) - 1
    start, end = starts[max(0,line-20)], starts[line+41] if line+41 < len(starts) else len(text)
    boundary, confidence = 'line_window', 'fallback'
    suffix = PurePosixPath(path).suffix.lower()
    if suffix == '.py':
        try:
            candidates = []
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, (ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
                    first = min([node.lineno] + [x.lineno for x in node.decorator_list])
                    if not first<=line+1<=node.end_lineno:continue
                    left = starts[first-1]
                    right = starts[node.end_lineno] if node.end_lineno < len(starts) else len(text)
                    candidates.append((right-left,left,right))
            if candidates:
                _,start,end = min(candidates)
                boundary,confidence = 'python_ast','parsed'
        except (SyntaxError,ValueError,RecursionError):
            pass
    elif suffix in {'.ml','.mli'}:
        decls = list(re.finditer(r'^(?:let|type|module|class|external|exception)\b', _ocaml_masked(text), re.M))
        previous = [m for m in decls if m.start() <= anchor]
        if previous:
            start = previous[-1].start()
            end = next((m.start() for m in decls if m.start() > anchor),len(text))
            boundary,confidence = 'declaration_heuristic','heuristic'
    elif suffix in {'.c','.h','.cc','.cpp','.cxx','.hpp','.go','.rs','.js','.ts','.java'}:
        masked = _masked(text)
        stack,pairs = [],[]
        for match in re.finditer(r'[{}]',masked):
            pos = match.start()
            if match[0] == '{':
                stack.append(pos)
            elif stack:
                left = stack.pop()
                if left <= anchor < pos:
                    pairs.append((left,pos+1))
        if pairs:
            # Prefer a surrounding function-like header over a tiny if/body.
            functions=[]
            for left,right in pairs:
                head_start=max(masked.rfind(c,0,left) for c in ';{}')+1
                header=masked[head_start:left]
                if ((re.search(r'\)\s*(?:const\s*|noexcept\s*)?$',header)
                     or re.search(r'\b(?:fn|func|function)\s+\w+',header))
                        and not re.match(r'\s*(?:if|for|while|switch|catch)\b',header)):
                    functions.append((left,right,head_start+len(header)-len(header.lstrip())))
            if functions:
                left,end,start=min(functions,key=lambda pair:pair[1]-pair[0])
            else:
                left,end=min(pairs,key=lambda pair:pair[1]-pair[0])
                start=text.rfind('\n',0,left)+1
            if end < len(text) and text[end:end+2] == '\r\n':end+=2
            elif end < len(text) and text[end]=='\n':end+=1
            boundary,confidence = 'balanced_braces','heuristic'
    scope_start,scope_end = start,end
    if end-start > limit:
        start = max(start,min(anchor-limit//3,end-limit))
        end = min(scope_end,start+limit)
    return {'offset':start,'end_offset':end,'anchor_offset':anchor,'matches':len(hits),
            'boundary':boundary,'boundary_confidence':confidence,
            'scope_start':scope_start,'scope_end':scope_end,
            # Heuristic block navigation is useful, but only a parsed Python
            # AST can substantiate an exact scope-completeness claim here.
            'scope_complete':confidence=='parsed' and (start,end)==(scope_start,scope_end),
            'truncated':(start,end)!=(scope_start,scope_end),
            'next_offset':end if end<scope_end else None}
