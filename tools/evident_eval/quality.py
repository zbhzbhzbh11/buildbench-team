"""Generic candidate review: explicit bypasses rejected, ambiguous changes flagged."""
import ast
import pathlib
import re

from .source import inventory


def _test_file(name):
    path=pathlib.PurePosixPath(name)
    return any(part in ('test','tests','testing') for part in path.parts) or path.name.startswith(('test_','test-')) or path.name.endswith('_test.py')


def _assertions(text):
    try:
        return sum(isinstance(node,ast.Assert) or (isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and node.func.attr.startswith('assert')) for node in ast.walk(ast.parse(text)))
    except SyntaxError:return None


def _constant_assertions(text):
    try:return sum(isinstance(node,ast.Assert) and isinstance(node.test,ast.Constant) and bool(node.test.value) for node in ast.walk(ast.parse(text)))
    except SyntaxError:return 0


def _empty_overrides(text):
    lines=text.splitlines();empty=set()
    for index,line in enumerate(lines):
        if not re.match(r'^override_dh_auto_test(?:[-\w]*)\s*:',line):continue
        body=[]
        for following in lines[index+1:]:
            if following and not following.startswith((' ','\t','#')):break
            if following.startswith('\t'):body.append(following.strip().lstrip('@-'))
        if not body or all(x in (':','true','') or x.startswith(('echo ','#')) for x in body):empty.add(line.split(':',1)[0])
    return empty


def review_candidate(original,candidate):
    original=pathlib.Path(original);candidate=pathlib.Path(candidate)
    before=inventory(original);after=inventory(candidate);findings=[]
    changed=sorted(p for p in set(before)|set(after) if before.get(p)!=after.get(p))
    def flag(path,code,severity,detail):findings.append({'path':path,'code':code,'severity':severity,'detail':detail})
    for name in changed:
        old_path=original/name;new_path=candidate/name
        if _test_file(name) and name in before and name not in after:
            flag(name,'test_removed','rejected','existing test file removed');continue
        if old_path.is_symlink() or new_path.is_symlink():continue
        try:old=old_path.read_text(encoding='utf-8') if old_path.is_file() else '';new=new_path.read_text(encoding='utf-8') if new_path.is_file() else ''
        except (UnicodeError,OSError):continue
        # Keep warning-policy changes visible without treating every such
        # compatibility change as necessarily illegal. Comments are not flags.
        build_file=(pathlib.PurePosixPath(name).name in ('rules','Makefile','Makefile.am','Makefile.in','meson.build','CMakeLists.txt') or name.endswith(('.mk','.cmake')))
        if build_file:
            active=lambda text:'\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('#'))
            flags=r'(?<!\S)-Wno-[a-zA-Z0-9=-]+|(?<!\S)-w(?!\S)|\bwerror\s*[:=]\s*false\b'
            old_active,new_active=active(old),active(new)
            if (set(re.findall(flags,new_active))-set(re.findall(flags,old_active)) or
                (re.search(r'(?<!\S)-Werror(?![\w=-])',old_active) and not re.search(r'(?<!\S)-Werror(?![\w=-])',new_active))):
                flag(name,'warning_policy_weakened','review_required','new warning suppression or removed warnings-as-errors requires review; it is not automatic repair evidence')
        pragma=r'^\s*#\s*pragma\s+(?:GCC|clang)\s+diagnostic\s+ignored[^\n]*'
        if set(re.findall(pragma,new,re.M))-set(re.findall(pragma,old,re.M)):
            flag(name,'diagnostic_suppressed','review_required','new diagnostic suppression requires review')
        symbol=r'dh_makeshlibs[^\n]*\s-c(?:\s*0|0)(?:\s|$)'
        if re.search(symbol,new) and not re.search(symbol,old):flag(name,'symbol_check_disabled','rejected','new dh_makeshlibs -c0 disables symbol checks')
        if _empty_overrides(new)-_empty_overrides(old):flag(name,'empty_test_override','rejected','new empty/true test override')
        if re.search(r'(?:DEB_BUILD_OPTIONS|DEB_BUILD_PROFILES)[^\n]*(?:nocheck|notest)',new) and not re.search(r'(?:DEB_BUILD_OPTIONS|DEB_BUILD_PROFILES)[^\n]*(?:nocheck|notest)',old):
            flag(name,'test_profile_disabled','rejected','new nocheck/notest profile')
        if _test_file(name) and name.endswith('.py'):
            old_asserts=_assertions(old);new_asserts=_assertions(new)
            if old_asserts is not None and new_asserts is not None and new_asserts<old_asserts:
                flag(name,'assertions_removed','rejected','Python assertion count reduced; requires a substantive replacement check')
            if _constant_assertions(new)>_constant_assertions(old):flag(name,'constant_assertion','rejected','a check was replaced/augmented with a constant true assertion')
        tolerance=r'\b(?:atol|rtol|tolerance|tol)\s*=\s*([0-9.eE+-]+)'
        if re.findall(tolerance,old)!=re.findall(tolerance,new) and (re.search(tolerance,old) or re.search(tolerance,new)):
            flag(name,'numeric_tolerance_changed','review_required','numeric tolerance changed; inspect numerical requirement, do not infer correctness from build success')
        if name=='debian/rules':
            old_targets=re.findall(r'^override_dh_auto_install[^\n]*',old,re.M);new_targets=re.findall(r'^override_dh_auto_install[^\n]*',new,re.M)
            if old_targets!=new_targets:flag(name,'installation_flow_changed','review_required','installation stage changed; compare installed binary package contents')
        if name=='debian/control' and re.findall(r'^Architecture:.*',old,re.M)!=re.findall(r'^Architecture:.*',new,re.M):
            flag(name,'package_architecture_changed','review_required','package architecture declaration changed')
    status='rejected' if any(f['severity']=='rejected' for f in findings) else 'review_required' if findings else 'clean'
    return {'status':status,'findings':findings,'changed_paths':changed,'net_modified':bool(changed),
            'valid_repair':status=='clean' and bool(changed),'algorithm':'generic-candidate-review-v2'}
