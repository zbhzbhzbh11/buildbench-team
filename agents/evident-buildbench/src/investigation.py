"""Evidence references, bounded investigation and atomic hypothesis revisions."""
import copy
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import shutil
import re


def identity(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def file_hash(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


class Investigation:
    def __init__(self, output, case_id, baseline):
        self.output = Path(output); self.output.mkdir(parents=True, exist_ok=True)
        self.case_id, self.baseline = case_id, baseline
        self.issue_id = identity([case_id, baseline])[:24]
        self.database = self.output/'investigation.sqlite3'
        with self.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
                CREATE TABLE IF NOT EXISTS hypotheses (id TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, payload TEXT, result TEXT);
                CREATE TABLE IF NOT EXISTS revisions (id INTEGER PRIMARY KEY, value TEXT);''')
            scope = [case_id, baseline]
            old = self.get(db, 'scope', scope)
            if old != scope: raise ValueError('investigation_scope_mismatch')
            self.put(db, 'scope', scope)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.execute('PRAGMA synchronous=FULL')
        try:
            with db: yield db
        finally:
            db.close()

    @staticmethod
    def get(db, key, default):
        row = db.execute('SELECT v FROM kv WHERE k=?', (key,)).fetchone()
        return json.loads(row[0]) if row else copy.deepcopy(default)

    @staticmethod
    def put(db, key, value):
        db.execute('INSERT OR REPLACE INTO kv VALUES (?,?)', (key, json.dumps(value)))

    def append(self, name, record):
        with (self.output/name).open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(record, ensure_ascii=False)+'\n')

    def index_file(self, path, candidate, role):
        path = Path(path).resolve(strict=True)
        digest=file_hash(path)
        snapshot=self.output/'evidence-materials'/digest
        snapshot.parent.mkdir(exist_ok=True)
        if not snapshot.exists(): shutil.copyfile(path,snapshot)
        if file_hash(snapshot)!=digest: raise ValueError('snapshot_identity_mismatch')
        record = dict(path=str(snapshot), original_path=str(path), sha256=digest, candidate_hash=candidate, role=role)
        if role in ('build_log','diagnostic_log'):
            hits=[]
            with snapshot.open(encoding='utf-8',errors='replace') as stream:
                for n,line in enumerate(stream,1):
                    if re.search(r'^\s*#\d+\s+(?:0x|\w+\s*\()',line) and len(hits)<80:
                        hits.append(dict(line=n,kind='stack_frame',excerpt=line[:200]))
            record['diagnostic_hits']=hits
        ref = identity(record)
        with self.connect() as db: self.put(db, 'evidence:'+ref, record)
        with self.connect() as db:
            index=self.get(db,'material_index',{})
            index[ref]={k:v for k,v in record.items() if k!='path'}
            self.put(db,'material_index',index)
        return ref

    def reference(self, ref):
        with self.connect() as db: record = self.get(db, 'evidence:'+ref, None)
        if not record: raise ValueError('unknown_evidence_id')
        if not Path(record['path']).is_file() or file_hash(record['path']) != record['sha256']:
            raise ValueError('stale_evidence')
        return record

    def read(self, ref, start=1, count=200):
        record = self.reference(ref)
        if start < 1 or not 1 <= count <= 2000: raise ValueError('invalid_page')
        # Stream through the full material; no fixed prefix masquerades as absence.
        kept = []; size = 0; next_start = None; total = 0
        with open(record['path'], encoding='utf-8', errors='replace') as stream:
            for n, line in enumerate(stream, 1):
                total = n
                if n < start: continue
                if len(kept) >= count or size+len(line.encode()) > 64000:
                    next_start = n; break
                kept.append(line); size += len(line.encode())
        if start > total and start != 1: raise ValueError('line_out_of_range')
        return dict(evidence_id=ref, identity=record, start=start, text=''.join(kept),
                    truncated=next_start is not None, next_start=next_start)

    def create_hypothesis(self, description, refs, parent=None):
        for ref in refs: self.reference(ref)
        h = identity([self.case_id, description, parent])
        value = dict(hypothesis_id=h, description=description, parent=parent,
                     revision=0, state='open', evidence_refs=refs)
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO hypotheses VALUES (?,?)', (h, json.dumps(value)))
        return h

    def hypothesis(self, h):
        with self.connect() as db:
            row = db.execute('SELECT value FROM hypotheses WHERE id=?', (h,)).fetchone()
        if not row: raise ValueError('unknown_hypothesis')
        return json.loads(row[0])

    def update_hypothesis(self, event):
        keys = ('event_id', 'hypothesis_id', 'expected_revision', 'state', 'reason', 'evidence_refs', 'source')
        if any(k not in event for k in keys): raise ValueError('event_schema')
        if event['state'] not in ('open', 'supported', 'rejected'): raise ValueError('hypothesis_state')
        payload = {k:event[k] for k in keys}; payload['evidence_refs'] = sorted(set(payload['evidence_refs']))
        fingerprint = identity(payload)
        eid = identity([self.case_id, event['hypothesis_id'], event['event_id']])
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT payload,result FROM events WHERE id=?', (eid,)).fetchone()
            if old:
                return json.loads(old[1]) if old[0] == fingerprint else dict(reason='event_id_conflict')
            row = db.execute('SELECT value FROM hypotheses WHERE id=?', (event['hypothesis_id'],)).fetchone()
            if not row: raise ValueError('unknown_hypothesis')
            current = json.loads(row[0])
            if current['revision'] != event['expected_revision']:
                result = dict(reason='revision_conflict', current_revision=current['revision'])
            else:
                for ref in payload['evidence_refs']: self.reference(ref)
                if not payload['evidence_refs'] or not event['reason']: raise ValueError('evidence_required')
                previous = copy.deepcopy(current)
                current.update(state=event['state'], revision=current['revision']+1)
                result = dict(status='applied', applied_revision=current['revision'])
                db.execute('UPDATE hypotheses SET value=? WHERE id=?', (json.dumps(current), event['hypothesis_id']))
                db.execute('INSERT INTO revisions(value) VALUES (?)', (json.dumps(dict(before=previous,
                    after=current, event=payload, semantic_verification='model_asserted')),))
            db.execute('INSERT INTO events VALUES (?,?,?)', (eid, fingerprint, json.dumps(result)))
        return result

    def read_action(self):
        with self.connect() as db:
            self.put(db, 'no_progress', self.get(db, 'no_progress', 0)+1)

    def checkpoint(self):
        with self.connect() as db: return self.get(db, 'no_progress', 0) >= 6

    def validate_progress(self, record):
        if record.get('issue_id') != self.issue_id: raise ValueError('issue_identity_mismatch')
        relation = record.get('relation', {})
        valid = all(relation.get(k) for k in ('from', 'to', 'type', 'from_location', 'to_location'))
        if valid:
            records = [self.reference(relation[k]) for k in ('from', 'to')]
            valid = records[0]['candidate_hash'] == records[1]['candidate_hash']
            lines={k:self.read(relation[k],int(relation[k+'_location']),1)['text'] for k in ('from','to')}
            if relation['type']=='call':
                names=set(re.findall(r'\b([A-Za-z_]\w*)\s*\(',lines['to']))-{'if','for','while','sizeof','switch'}
                valid=valid and any(re.search(r'\b'+re.escape(n)+r'\s*\(',lines['from']) for n in names)
            elif relation['type']=='include':
                valid=valid and Path(records[1]['original_path']).name in lines['from'] and '#include' in lines['from']
            else: valid=False  # uncheckable relations remain investigative directions
        key = identity({k:relation.get(k) for k in ('from','to','from_location','to_location')})
        return key, valid

    def record_progress(self, record):
        key, valid = self.validate_progress(record)
        with self.connect() as db:
            seen = self.get(db, 'relations', [])
            progress = bool(valid and key not in seen)
            if progress:
                seen.append(key); self.put(db, 'relations', seen); self.put(db, 'no_progress', 0)
        result = dict(progress=progress, hypothesis_state='unchanged', semantic_status='direction_to_verify')
        self.append('investigation.jsonl', dict(record=record, result=result))
        return result

    def correct(self, round_number, finish=False):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            state = self.get(db, 'corrections', dict(total=0, finishes=[]))
            if state['total'] >= 2 or (finish and round_number in state['finishes']): return False
            state['total'] += 1
            if finish: state['finishes'].append(round_number)
            self.put(db, 'corrections', state)
        return True

    def assess_finish(self, record, capabilities, remaining_seconds, round_number):
        reason = record.get('stop_reason')
        allowed = reason in ('capability_unavailable', 'material_unavailable', 'not_reproduced',
            'diagnostic_failed', 'budget_exhausted', 'evidence_paths_exhausted', 'user_stop')
        # Missing generated diagnostics does not remove ordinary source/log paths.
        available = (bool(capabilities) or not record or bool(record.get('next_action'))) and remaining_seconds > 180
        if not allowed and available and self.correct(round_number, finish=True):
            return dict(allow=False, reason='specific_next_action_or_stop_reason_required')
        return dict(allow=True, reason=reason or 'no_available_evidence_path')

    def summary(self):
        with self.connect() as db:
            hypotheses = [json.loads(r[0]) for r in db.execute('SELECT value FROM hypotheses')]
            corrections = self.get(db, 'corrections', dict(total=0, finishes=[]))
            repairs=self.get(db,'repairs',[]); observations=self.get(db,'observation_results',[])
            materials=self.get(db,'material_index',{})
        return dict(issue_id=self.issue_id, hypotheses=hypotheses, corrections=corrections,
                    repairs=repairs[-6:],observation_results=observations[-6:],materials=materials)

    def remember(self,key,record):
        with self.connect() as db:
            records=self.get(db,key,[]);records.append(record);self.put(db,key,records)
