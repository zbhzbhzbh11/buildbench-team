"""Sparse physical-line access for large immutable logs with bounded memory."""
from bisect import bisect_right
from functools import lru_cache
import hashlib


BLOCK_BYTES=1024*1024
PAGE_BYTES=2*1024*1024


class SparseLogIndex:
    def __init__(self,path):
        self.path=path
        self.anchors=[(1,0)]
        self.byte_points=[(0,0)]
        checksum=hashlib.sha256()
        position=newlines=0
        last=b''
        with path.open('rb') as stream:
            while block:=stream.read(BLOCK_BYTES):
                checksum.update(block)
                newlines+=block.count(b'\n')
                last=block[-1:]
                if b'\n' in block:
                    self.anchors.append((newlines+1,position+block.rfind(b'\n')+1))
                position+=len(block)
                self.byte_points.append((position,newlines))
        self.size=position
        self.total_lines=newlines+int(bool(last) and last!=b'\n')
        self.sha256=checksum.hexdigest()
        self._line_keys=[row[0] for row in self.anchors]
        self._byte_keys=[row[0] for row in self.byte_points]

    def line_at_byte(self,offset):
        point=bisect_right(self._byte_keys,offset)-1
        start,newlines=self.byte_points[point]
        with self.path.open('rb') as stream:
            stream.seek(start)
            return newlines+stream.read(offset-start).count(b'\n')+1

    def region(self,offset,first_line,end,*,partial_prefix=False,ranker=None):
        with self.path.open('rb') as stream:
            stream.seek(offset)
            number=first_line
            while stream.tell()<end:
                first=stream.readline(min(4097,end-stream.tell()))
                if not first:break
                part=first
                excerpt=first[:4096].decode('utf-8',errors='replace').rstrip('\r\n')
                diagnostic=None
                truncated=len(first)>4096 or partial_prefix
                while part and not part.endswith(b'\n') and stream.tell()<end:
                    part=stream.readline(min(4097,end-stream.tell()))
                    truncated=True
                    if ranker and ranker(part.decode('utf-8',errors='replace'),'unknown')>=85:
                        diagnostic=part[:4096].decode('utf-8',errors='replace').rstrip('\r\n')
                truncated=truncated or bool(part and not part.endswith(b'\n') and end<self.size)
                if diagnostic and ranker(excerpt,'unknown')<85:
                    excerpt=diagnostic
                yield number,excerpt+(' [line truncated]' if truncated else '')
                number+=1
                partial_prefix=False

    def rows(self,start=1,max_bytes=PAGE_BYTES):
        first,offset=self.anchor(start)
        end=min(self.size,offset+max_bytes)
        for number,text in self.region(offset,first,end):
            if number>=start:yield number,text

    def anchor(self,start):
        # Resolve the exact requested boundary before charging its page. A
        # multi-megabyte preceding line can span many sparse checkpoints.
        first,offset=self.anchors[max(0,bisect_right(self._line_keys,start)-1)]
        with self.path.open('rb') as stream:
            stream.seek(offset)
            while first<start:
                part=stream.readline(65536)
                if not part:break
                if part.endswith(b'\n') or stream.tell()==self.size:first+=1
            return first,stream.tell()

    def sample(self,sample_bytes,ranker):
        head_end=min(self.size,sample_bytes)
        yield from self.region(0,1,head_end,ranker=ranker)
        if head_end==self.size:return
        tail=max(head_end,self.size-sample_bytes)
        with self.path.open('rb') as stream:
            stream.seek(tail-1)
            aligned=stream.read(1)==b'\n'
            if aligned:boundary=tail
            else:
                suffix=stream.readline(min(sample_bytes,self.size-tail))
                boundary=tail+len(suffix) if suffix.endswith(b'\n') else tail
        line=self.line_at_byte(boundary)
        yield from self.region(boundary,line,self.size,partial_prefix=not aligned and boundary==tail,ranker=ranker)

@lru_cache(maxsize=4)
def _cached_index(path,size,mtime,ctime,inode):
    return SparseLogIndex(path)


def log_index(path):
    stat=path.stat()
    return _cached_index(path.resolve(),stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns,stat.st_ino)
