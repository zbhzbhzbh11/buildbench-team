"""Conservative technical-query normalization, never root-cause inference."""
import re

TOKEN=re.compile(r'(?:--?)[A-Za-z_][A-Za-z0-9_.+-]*(?:=[A-Za-z0-9_.+:-]+)?|[A-Za-z_][A-Za-z0-9_.+]*(?:::[A-Za-z0-9_]+)*|[\u4e00-\u9fff]+')
PLURALS={'references':'reference','symbols':'symbol','dependencies':'dependency'}
QUOTES=str.maketrans({ch:' ' for ch in '`\'"‘’“”'})


def canonical_text(text):
    words=[]
    for term in TOKEN.findall(text.translate(QUOTES)):
        if term.startswith('-') or '_' in term or '::' in term:words.append(term)
        else:words.append(PLURALS.get(term.lower(),term.lower()))
    return ' '.join(words)


def phrase_matches(phrase,query):
    # Token boundaries preserve the complete flag/symbol: --x is not --no-x.
    key=canonical_text(phrase)
    return bool(key and (' '+key+' ') in (' '+canonical_text(query)+' '))


def technical_query(text):
    rows=[]
    for row in text.splitlines():
        row=re.sub(r'^\s*\d+:\s*','',row)
        row=re.sub(r'^(?:[A-Za-z]:)?[^\s:]+:\d+(?::\d+)?:\s*','',row)
        rows.append(row)
    diagnostic=re.compile(r'error|undefined|unresolved|cannot|not found|unmet|failed|failure|assert|segmentation|help2man|timeout|timed out',re.I)
    selected=[row for row in rows if diagnostic.search(row)]
    return canonical_text(' '.join((selected or rows)[:8]))[:16000]


def stage_hint(query):
    key=canonical_text(query)
    if 'undefined reference' in key or 'undefined symbol' in key or 'cannot find -l' in key:return 'link'
    if re.search(r'\b(?:ctest|pytest)\b',key):return 'test'
    if 'unmet dependency' in key or 'unmet build dependency' in key:return 'dependency'
    return None
