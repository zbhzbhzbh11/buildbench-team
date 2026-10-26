"""Strict POSIX archive views. Host indexing never creates source-tree links.

Only files, directories and symbolic links are supported. Link validation uses
the complete POSIX graph, independently of tar ordering and the host filesystem.
Native capture/restore is explicit and never enabled on Windows.
"""
import hashlib
import json
import os
import re
from pathlib import Path, PurePosixPath
import shutil
import stat
import tarfile


def need(ok,message):
    if not ok:raise ValueError('POSIX_archive_'+message)


def sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def encoded(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()


def name(value):
    need(isinstance(value,str) and value and not any(c in value for c in ('\\','\x00'))
        and not re.match(r'^[A-Za-z]:',value),'unsafe_path')
    need(not PurePosixPath(value).is_absolute() and all(p not in ('','.','..') for p in value.split('/')),'unsafe_path')
    return value


def _graph(entries,roots):
    table={r['path']:r for r in entries};roots=tuple(roots or ('',))
    for root in roots:
        if root:
            name(root)
            need(root in table and table[root]['kind']=='directory','source_root_directory_required')
    for row in entries:
        path=row['path'];parts=path.split('/')
        matching=[r for r in roots if not r or path==r or path.startswith(r+'/')]
        need(bool(matching),'outside_source_root')
        boundary=max(matching,key=len);floor=len(boundary.split('/')) if boundary else 0
        for at in range(1,len(parts)):
            parent='/'.join(parts[:at])
            need(parent not in table or table[parent]['kind']=='directory','non_directory_parent')
        if row['kind']!='symlink':continue
        todo=row['link'].split('/');current=parts[:-1];seen={path}
        while todo:
            bit=todo.pop(0)
            if isinstance(bit,tuple):
                seen.remove(bit[1]);continue
            if bit in ('','.'):continue
            if bit=='..':
                need(len(current)>floor,'link_escape');current.pop();continue
            current.append(bit);lookup='/'.join(current)
            target=table.get(lookup)
            if target and target['kind']=='symlink':
                # An internal cycle is retained as an ELOOP link graph. It is
                # never followed while indexing, writing or restoring archives.
                if lookup in seen:break
                seen.add(lookup);current.pop();todo=target['link'].split('/')+[('expanded',lookup)]+todo


def validate_archive(archive,*,expected=None,roots=None):
    archive=Path(archive);need(archive.is_file() and not archive.is_symlink(),'regular_tar_required')
    before=archive.stat();before_sha=sha(archive);rows=[];seen=set()
    with tarfile.open(archive,'r:') as source:
        for member in source:
            path=member.name.rstrip('/') if member.isdir() else member.name;name(path)
            need(path not in seen,'duplicate_member');seen.add(path)
            need(type(member.mode) is int and 0<=member.mode<=0o7777,'invalid_mode')
            need(not member.sparse and not any(k.startswith('GNU.sparse') for k in member.pax_headers),'sparse_refused')
            row=dict(path=path,mode=member.mode,uid=member.uid,gid=member.gid)
            if member.isfile():
                need(0<=member.size<=2**31,'file_size_limit')
                with source.extractfile(member) as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
                row.update(kind='file',bytes=member.size,sha256=digest)
            elif member.isdir():row.update(kind='directory')
            elif member.issym():
                target=member.linkname
                need(isinstance(target,str) and target and not any(c in target for c in ('\\','\x00'))
                    and not re.match(r'^[A-Za-z]:',target)
                    and not PurePosixPath(target).is_absolute(),'unsafe_link')
                row.update(kind='symlink',link=target)
            else:raise ValueError('POSIX_archive_special_or_hardlink_refused')
            rows.append(row)
    _graph(rows,roots)
    if expected is not None:
        need(isinstance(expected,list),'manifest_required');wanted={}
        for row in expected:
            key=name(row['path']);need(key not in wanted,'duplicate_manifest_member');wanted[key]=row
        actual={row['path']:row for row in rows};need(set(actual)==set(wanted),'member_set_changed')
        for key,row in wanted.items():
            need(all(k in actual[key] and actual[key][k]==v for k,v in row.items()),'member_identity_changed:'+key)
    identity=lambda s:(s.st_dev,s.st_ino,s.st_mode,s.st_size,s.st_mtime_ns)
    after_sha=sha(archive)
    need(identity(archive.stat())==identity(before) and after_sha==before_sha,'tar_changed_during_validation')
    return dict(schema='evident-posix-archive-index-v1',archive_sha256=after_sha,
        archive_bytes=before.st_size,roots=list(roots or ['']),entries=sorted(rows,key=lambda r:r['path']))


def validate_receipt_archive(archive,raw,*,receipt_sha256,receipt_mode=None):
    expected=[]
    for row in raw['files']:
        item=dict(path=row['path'],mode=row['mode'],kind='symlink' if 'link' in row else 'file')
        if 'link' in row:item['link']=row['link']
        else:item.update(bytes=row['bytes'],sha256=row['sha256'])
        expected.append(item)
    with tarfile.open(archive,'r:') as source:
        members=[m for m in source.getmembers() if m.name=='receipt.json']
        need(len(members)==1 and members[0].isfile(),'one_receipt_required')
        data=source.extractfile(members[0]).read()
        need(hashlib.sha256(data).hexdigest()==receipt_sha256 and json.loads(data)==raw,'receipt_changed')
        mode=members[0].mode
        if receipt_mode is not None:need(mode==receipt_mode,'receipt_mode_changed')
    expected.append(dict(path='receipt.json',kind='file',mode=mode,bytes=len(data),sha256=receipt_sha256))
    return validate_archive(archive,expected=expected)


def _safe_new_destination(destination):
    p=Path(destination).absolute()
    need('..' not in p.parts,'destination_traversal')
    for component in (p,*p.parents):
        if component.exists() or component.is_symlink():
            need(not component.is_symlink() and not getattr(component.lstat(),'st_file_attributes',0)&0x400,'destination_reparse')
    need(not p.exists(),'new_destination_required');return p


def store_archive_view(archive,destination,*,expected=None,roots=None):
    # The entire tar and graph is checked before any derived directory is made.
    index=validate_archive(archive,expected=expected,roots=roots)
    dest=_safe_new_destination(destination);dest.mkdir(parents=True,exist_ok=False)
    path=dest/'archive-index.json';path.write_bytes(encoded(index))
    value=dict(schema='evident-posix-archive-view-v1',archive_path=str(Path(archive).resolve()),
        archive_sha256=index['archive_sha256'],archive_bytes=index['archive_bytes'],
        index_path=str(path.resolve()),index_sha256=sha(path),source_tree_materialized=False)
    (dest/'archive-view.json').write_bytes(encoded(value));return value


def source_inventory(index,prefix):
    name(prefix);result={}
    for row in index['entries']:
        if not row['path'].startswith(prefix+'/'):continue
        path=row['path'][len(prefix)+1:]
        if any(bit in ('.git','.pc') for bit in path.split('/')):continue
        if row['kind']=='file':result[path]=dict(sha256=row['sha256'],executable=bool(row['mode']&0o111))
        elif row['kind']=='symlink':result[path]=dict(link=row['link'])
    return result


def capture_trees(roots,archive):
    need(os.name=='posix','native_POSIX_required');archive=Path(archive).absolute()
    need(not archive.exists(),'new_archive_required');records=[]
    for label,source in roots.items():
        name(label);root=Path(source).absolute()
        need(root.is_dir() and not root.is_symlink(),'source_directory_required')
        need(not archive.is_relative_to(root),'archive_inside_source_refused')
        paths=[root]
        for parent,dirs,files in os.walk(root,followlinks=False):
            base=Path(parent)
            for child in sorted(dirs+files):paths.append(base/child)
        for path in paths:
            info=path.lstat();relative=path.relative_to(root).as_posix()
            key=label if relative=='.' else label+'/'+relative
            row=dict(path=key,mode=stat.S_IMODE(info.st_mode),uid=info.st_uid,gid=info.st_gid)
            if stat.S_ISDIR(info.st_mode):row['kind']='directory'
            elif stat.S_ISLNK(info.st_mode):row.update(kind='symlink',link=os.readlink(path))
            else:
                need(stat.S_ISREG(info.st_mode) and info.st_nlink==1,'source_special_or_hardlink')
                row.update(kind='file',bytes=info.st_size,sha256=sha(path))
            records.append((path,row))
    _graph([row for _,row in records],list(roots))
    with tarfile.open(archive,'x',dereference=False) as target:
        for path,row in records:target.add(path,arcname=row['path'],recursive=False)
    return validate_archive(archive,expected=[row for _,row in records],roots=list(roots))


def restore_archive(archive,destination,*,expected=None,roots=None):
    need(os.name=='posix','native_POSIX_required')
    index=validate_archive(archive,expected=expected,roots=roots)
    dest=_safe_new_destination(destination);dest.mkdir(parents=True,mode=0o700,exist_ok=False)
    table={row['path']:row for row in index['entries']}
    with tarfile.open(archive,'r:') as source:
        # No symlink is installed until all file and directory writes finish.
        for row in sorted(table.values(),key=lambda r:(r['path'].count('/'),r['path'])):
            path=dest.joinpath(*PurePosixPath(row['path']).parts);path.parent.mkdir(parents=True,exist_ok=True)
            if row['kind']=='directory':path.mkdir(exist_ok=True)
            elif row['kind']=='file':
                with source.extractfile(row['path']) as input_file,path.open('xb') as output:
                    shutil.copyfileobj(input_file,output,length=1024*1024)
                need(sha(path)==row['sha256'],'restore_bytes_changed')
        for row in table.values():
            path=dest.joinpath(*PurePosixPath(row['path']).parts)
            if row['kind']=='symlink':os.symlink(row['link'],path)
        for row in sorted(table.values(),key=lambda r:r['path'].count('/'),reverse=True):
            path=dest.joinpath(*PurePosixPath(row['path']).parts)
            if os.geteuid()==0:os.chown(path,row['uid'],row['gid'],follow_symlinks=False)
            if row['kind']!='symlink':os.chmod(path,row['mode'])
    return index
