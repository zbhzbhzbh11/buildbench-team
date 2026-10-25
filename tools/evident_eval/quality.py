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


def _disabled_features(text):
    variables=re.findall(r'\bset\s*\(\s*([A-Za-z][A-Za-z0-9_]*)\s+[\"\']?(?:OFF|FALSE|0)(?:[\"\']|\b)',text,re.I)
    variables+=re.findall(r'-D([A-Za-z][A-Za-z0-9_]*)\s*=\s*[\"\']?(?:OFF|FALSE|0)(?:[\"\']|\b)',text,re.I)
    return {name.upper() for name in variables if re.search(r'(?:^|_)(?:ENABLE|BUILD|WITH)(?:_|$)',name,re.I)}


def _symbol_coverage(text):
    result={}
    for line in text.splitlines():
        if not line.startswith((' ','\t')) or not line.strip():continue
        token=line.strip().split()[0]
        if '@' not in token:continue
        name=re.sub(r'^(?:\([^)]*\))*','',token)
        result[name]=token[:-len(name)]
    return result


def _cmake_subdirectory_conditions(text):
    """Track simple CMake feature scopes for conservative dependency-gate review."""
    scopes=[];calls={}
    for line in text.splitlines():
        line=line.split('#',1)[0].strip()
        statement=re.match(r'(if|elseif|else|endif|add_subdirectory)\s*\((.*)\)\s*$',line,re.I)
        if not statement:continue
        name,argument=statement.groups();name=name.lower();argument=' '.join(argument.split())
        if name=='if':scopes.append(argument)
        elif name=='elseif' and scopes:scopes[-1]=argument
        elif name=='else' and scopes:scopes[-1]='NOT ('+scopes[-1]+')'
        elif name=='endif' and scopes:scopes.pop()
        elif name=='add_subdirectory':calls.setdefault(argument.strip().strip('"'),[]).append(tuple(scopes))
    return calls


def _new_enabled_dependency_gates(before,after):
    old,new=_cmake_subdirectory_conditions(before),_cmake_subdirectory_conditions(after)
    found=lambda scopes:set(re.findall(r'\b[A-Za-z_]\w*_FOUND\b',' '.join(scopes)))
    requested=lambda scopes:any(re.search(r'(?:^|_)(?:ENABLE|BUILD|WITH)(?:_|$)',token,re.I) for token in re.findall(r'\b[A-Za-z_]\w*\b',' '.join(scopes)))
    return sorted(name for name in old.keys()&new.keys() if any(
        requested(previous) and any(current not in old[name] and found(current)-found(previous) for current in new[name])
        for previous in old[name]))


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
            if pathlib.PurePosixPath(name).name=='CMakeLists.txt' or name.endswith('.cmake'):
                for directory in _new_enabled_dependency_gates(old_active,new_active):
                    flag(name,'enabled_feature_dependency_gated','review_required',
                         'existing enabled feature subdirectory '+directory+' gained a dependency_FOUND gate; explicit ON must not silently skip its required build')
            for feature in sorted(_disabled_features(new_active)-_disabled_features(old_active)):
                testing=bool(re.search(r'TEST|CHECK',feature))
                flag(name,'test_configuration_disabled' if testing else 'feature_configuration_disabled',
                     'rejected' if testing else 'review_required',
                     'new disabled '+feature+'; preserve required checks and explicit feature requests, inspect supported-target behavior')
            required=lambda text:set(re.findall(r'\bpkg_check_modules\s*\(\s*(\w+)\s+REQUIRED\b',text,re.I))
            if required(old_active)-required(new_active):
                flag(name,'required_dependency_check_removed','review_required','a required dependency probe became optional or disappeared')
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
        if _test_file(name) and name.endswith(('.c','.cc','.cpp','.cxx','.h','.hpp')):
            assertions=r'\b(?:assert|static_assert|BOOST_(?:CHECK|REQUIRE|TEST)[A-Z_]*|ASSERT_[A-Z_]+|EXPECT_[A-Z_]+|CHECK(?:_[A-Z_]+)?|REQUIRE(?:_[A-Z_]+)?)\s*\('
            uncomment=lambda text:re.sub(r'/\*.*?\*/|//[^\n]*','',text,flags=re.S)
            if len(re.findall(assertions,uncomment(new)))<len(re.findall(assertions,uncomment(old))):
                flag(name,'cpp_test_assertions_changed','review_required','C/C++ test assertion count fell; inspect equivalent replacement checks')
        if name.startswith('debian/') and (name.endswith('.symbols') or '.symbols.' in pathlib.PurePosixPath(name).name):
            previous,current=_symbol_coverage(old),_symbol_coverage(new)
            weakened=set(previous)-set(current) or any(
                (('optional' in current[symbol] and 'optional' not in previous[symbol]) or
                 ('arch' in current[symbol] and current[symbol]!=previous[symbol])) for symbol in set(previous)&set(current))
            if weakened:flag(name,'symbol_coverage_changed','review_required','export requirements removed, made optional, or architecture-scoped; require ABI evidence')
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
            'valid_repair':status=='clean' and bool(changed),'algorithm':'generic-candidate-review-v3'}
