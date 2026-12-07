#!/usr/bin/env python3
"""Summarise selected AS2/AVM1 references in unmodified local FWS/CWS movies.
Read-only: no AVM execution, decompilation output, Flash player, or imports from the movie.
Offsets are in the expanded SWF (including its 8-byte header), NOT offsets in a CWS file.
"""
import argparse
import collections
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

LIMIT = 128 << 20
MAX_DEPTH = 48
MAX_ACTIONS = 3_000_000
WATCH = ('_level0', 'log', '_level0.log', '_visible', '__set__visible', 'RunActivate',
         'IgnoreServerTime', 'ExternalInterface', 'fscommand', 'call', 'addCallback',
         '__codexProbe', 'main.swf', 'FloatingHeader.swf', 'debug.Debug.log', '_root.log', '_global.log', 'isUiLogEnabled', 'WriteUiLog', '_log')
CANON = {v.casefold(): v for v in WATCH}
UNKNOWN = object()


class BadMovie(ValueError):
    pass


class Cursor:
    def __init__(self, buf, pos, end):
        self.b, self.p, self.end = buf, pos, end
        if not 0 <= pos <= end <= len(buf):
            raise BadMovie('invalid subrange')

    def take(self, n):
        if n < 0 or self.p + n > self.end:
            raise BadMovie(f'truncated field at expanded offset 0x{self.p:X}')
        a = self.p
        self.p += n
        return self.b[a:self.p]

    def u8(self):
        return self.take(1)[0]

    def u16(self):
        return int.from_bytes(self.take(2), 'little')

    def cstr(self):
        q = self.b.find(b'\0', self.p, self.end)
        if q < 0:
            raise BadMovie('unterminated ActionScript string')
        val = self.take(q-self.p+1)[:-1]
        return val.decode('utf-8', errors='replace')


def expand(raw):
    if len(raw) < 14 or raw[:3] not in (b'FWS', b'CWS'):
        raise BadMovie('only FWS and zlib CWS movies are supported')
    size = struct.unpack_from('<I', raw, 4)[0]
    if not 14 <= size <= LIMIT or len(raw) > LIMIT:
        raise BadMovie('movie exceeds bounds')
    if raw[:3] == b'CWS':
        z = zlib.decompressobj()
        body = z.decompress(raw[8:], size - 8 + 1)
        if not z.eof or z.unconsumed_tail or z.unused_data:
            raise BadMovie('invalid or oversized zlib stream')
    else:
        body = raw[8:]
    if len(body) != size - 8:
        raise BadMovie('expanded size mismatch')
    return b'FWS' + raw[3:8] + body


class Analysis:
    def __init__(self, movie):
        self.b = movie
        self.tags = collections.Counter()
        self.ops = collections.Counter()
        self.notes = collections.Counter()
        self.pools = 0
        self.count = 0
        self.refs = {}

    def ref(self, value, usage, va, scope, frame):
        if not isinstance(value, str):
            return
        key = CANON.get(value.casefold())
        if key is None:
            return
        row = self.refs.setdefault(key, {}).setdefault(usage, {'count': 0, 'examples': []})
        row['count'] += 1
        if len(row['examples']) < 5:
            row['examples'].append({'expanded_offset': hex(va), 'scope': scope, 'frame': frame})

    def actions(self, a, e, scope, frame, depth, pool=()):
        if depth > MAX_DEPTH:
            raise BadMovie('AVM1 nesting limit')
        block = Cursor(self.b, a, e)
        stack = []
        def pop():
            return stack.pop() if stack else UNKNOWN
        def path(obj, member):
            if isinstance(obj, str) and isinstance(member, str) and len(obj)+len(member) < 192:
                return obj + '.' + member
            return UNKNOWN
        def args():
            n = pop()
            if type(n) is int and 0 <= n <= len(stack):
                if n:
                    del stack[-n:]
            else:
                stack.clear()
        while block.p < e:
            va = block.p
            op = block.u8()
            if op == 0:
                if any(self.b[block.p:e]):
                    self.notes['unparsed bytes after action End'] += 1
                return
            self.count += 1
            if self.count > MAX_ACTIONS:
                raise BadMovie('AVM1 action budget exceeded')
            self.ops[op] += 1
            size = block.u16() if op >= 0x80 else 0
            c = Cursor(self.b, block.p, block.p+size)
            block.take(size)
            def child(n, label):
                # Ordinary AVM1 encodes nested bodies immediately AFTER the action header.
                # Accept an entirely inline body too, but never read beyond its enclosing block.
                if n == 0:
                    return
                if c.end-c.p >= n:
                    s = c.p
                    c.take(n)
                elif c.p == c.end:
                    s = block.p
                    block.take(n)
                else:
                    raise BadMovie('partial nested action body')
                self.actions(s, s+n, label, frame, depth+1, pool)
            if op == 0x88:  # ConstantPool
                n = c.u16()
                pool = tuple(c.cstr() for _ in range(n))
                if c.p != c.end:
                    raise BadMovie('trailing pool data')
                self.pools += n
                for s in pool:
                    self.ref(s, 'pool declaration', va, scope, frame)
            elif op == 0x96:  # Push: resolved constant indexes are syntax, not proof of a runtime call
                while c.p < c.end:
                    ty = c.u8()
                    if ty == 0: v = c.cstr()
                    elif ty == 1: c.take(4); v = UNKNOWN
                    elif ty in (2, 3): v = UNKNOWN
                    elif ty == 4: c.take(1); v = UNKNOWN
                    elif ty == 5: v = bool(c.u8())
                    elif ty == 6: c.take(8); v = UNKNOWN
                    elif ty == 7: v = int.from_bytes(c.take(4), 'little', signed=True)
                    elif ty in (8, 9):
                        ix = c.u8() if ty == 8 else c.u16()
                        v = pool[ix] if ix < len(pool) else UNKNOWN
                        if v is UNKNOWN:
                            self.notes['unresolved constant index'] += 1
                    else:
                        raise BadMovie(f'unknown Push type {ty}')
                    self.ref(v, 'pushed name', va, scope, frame)
                    stack.append(v)
                    if len(stack) > 4096:
                        stack.clear()
            elif op in (0x9B, 0x8E):
                name = c.cstr()
                self.ref(name, 'function definition', va, scope, frame)
                n = c.u16()
                if op == 0x8E:
                    c.take(3)
                for _ in range(n):
                    if op == 0x8E: c.take(1)
                    c.cstr()
                nbytes = c.u16()
                child(nbytes, f'{scope}/fn@{va:X}')
                if not name: stack.append(UNKNOWN)
            elif op == 0x94:  # With
                n = c.u16()
                pop()
                child(n, f'{scope}/with@{va:X}')
                stack.clear()
            elif op == 0x8F:  # Try/Catch/Finally, even when a size is zero
                flags = c.u8()
                sizes = [c.u16() for _ in range(3)]
                if flags & 4: c.u8()
                else: c.cstr()
                for n, label in zip(sizes, ('try', 'catch', 'finally')):
                    child(n, f'{scope}/{label}@{va:X}')
                stack.clear()
            elif op == 0x1C:
                s = pop()
                self.ref(s, 'GetVariable', va, scope, frame)
                stack.append(s if isinstance(s, str) else UNKNOWN)
            elif op == 0x1D:
                pop()
                self.ref(pop(), 'SetVariable', va, scope, frame)
            elif op in (0x4E, 0x4F):
                if op == 0x4F: pop()
                member, obj = pop(), pop()
                combined = path(obj, member)
                use = 'GetMember' if op == 0x4E else 'SetMember'
                self.ref(member, use, va, scope, frame)
                self.ref(combined, use+' path', va, scope, frame)
                if op == 0x4E: stack.append(combined)
            elif op in (0x3D, 0x52):
                name = pop()
                self.ref(name, 'CallFunction' if op == 0x3D else 'CallMethod', va, scope, frame)
                if op == 0x52:
                    obj = pop()
                    self.ref(path(obj, name), 'CallMethod path', va, scope, frame)
                    if isinstance(obj, str) and obj.split('.')[-1].casefold() == 'externalinterface':
                        self.ref('ExternalInterface', 'method receiver', va, scope, frame)
                args()
                stack.append(UNKNOWN)
            elif op == 0x83:
                url = c.cstr(); c.cstr()
                if url.casefold().startswith('fscommand:'):
                    self.ref('fscommand', 'GetURL command', va, scope, frame)
            elif op == 0x9A:
                c.u8(); pop(); url = pop()
                if isinstance(url, str) and url.casefold().startswith('fscommand:'):
                    self.ref('fscommand', 'GetURL2 command', va, scope, frame)
            elif op == 0x2D:  # FSCommand2, no host execution
                self.ref('fscommand', 'FSCommand2 action', va, scope, frame)
                stack.clear()
            elif op == 0x17: pop()
            elif op == 0x4C: stack.append(stack[-1] if stack else UNKNOWN)
            elif op == 0x4D:
                x, y = pop(), pop(); stack.extend((x, y))
            elif op in (0x47, 0x21):  # Add2/StringAdd. Only fold literal-sized text.
                right, left = pop(), pop()
                stack.append(left+right if isinstance(left,str) and isinstance(right,str) and len(left)+len(right)<192 else UNKNOWN)
            elif op == 0x87:  # StoreRegister leaves the top intact; register values not inferred
                c.u8()
            elif op == 0x22:
                prop, target = pop(), pop()
                if prop == 7: self.ref('_visible', 'GetProperty index 7', va, scope, frame)
                stack.append(UNKNOWN)
            elif op == 0x23:
                pop(); prop, target = pop(), pop()
                if prop == 7: self.ref('_visible', 'SetProperty index 7', va, scope, frame)
            else:
                # No execution/symbolic guesses beyond the tracked straight-line stack idioms.
                stack.clear()
        return

    def timeline(self, start, end, scope='root', depth=0):
        if depth > MAX_DEPTH:
            raise BadMovie('sprite nesting limit')
        c = Cursor(self.b, start, end); frame = 1
        while c.p < end:
            at = c.p
            h = c.u16(); typ = h >> 6; n = h & 63
            if n == 63: n = int.from_bytes(c.take(4), 'little')
            a = c.p; c.take(n); self.tags[typ] += 1
            if typ == 0:
                if n or c.p != end: raise BadMovie('misplaced End tag')
                return
            if typ == 1: frame += 1
            elif typ == 39:
                if n < 6: raise BadMovie('short sprite')
                sid = int.from_bytes(self.b[a:a+2], 'little')
                self.timeline(a+4, c.p, f'sprite:{sid}', depth+1)
            elif typ == 12:
                self.actions(a, c.p, f'{scope}/action@{at:X}', frame, 0)
            elif typ == 59:
                if n < 2: raise BadMovie('short init action')
                sid = int.from_bytes(self.b[a:a+2], 'little')
                self.actions(a+2, c.p, f'{scope}/init:{sid}@{at:X}', frame, 0)
        raise BadMovie('missing End tag')


def analyse(raw):
    b = expand(raw); bits = b[8] >> 3; start=8+(5+4*bits+7)//8+4
    if not 1 <= bits <= 31 or start > len(b)-2: raise BadMovie('invalid stage header')
    a=Analysis(b); a.timeline(start, len(b))
    return {'sha256':hashlib.sha256(raw).hexdigest(),'version':b[3],'expanded_bytes':len(b),
            'tags':{str(k):n for k,n in sorted(a.tags.items()) if k in (12,39,59)},
            'action_records':a.count,'pool_entries':a.pools,'opcodes':{f'0x{k:02X}':n for k,n in sorted(a.ops.items())},
            'references':a.refs,'notes':a.notes,
            'limits':'Static references, not runtime traces; no button/clip event handlers or host implementations are executed/inferred.'}


def test():
    def action(op,p=b''):
        return bytes([op])+(struct.pack('<H',len(p))+p if op >=128 else b'')
    def tag(t,p=b''):
        return (struct.pack('<H',t<<6|len(p)) if len(p)<63 else struct.pack('<HI',t<<6|63,len(p)))+p
    def movie(tags):
        b=b'\x08\0'+struct.pack('<HH',256,1)+tags
        return b'FWS\x08'+struct.pack('<I',len(b)+8)+b
    pool=action(0x88,struct.pack('<H',2)+b'_level0\0log\0')
    act=pool+action(0x96,b'\x08\0')+action(0x1C)+action(0x96,b'\x08\x01')+action(0x4E)+b'\0'
    fn=action(0x9b,b'RunActivate\0\0\0'+struct.pack('<H',len(act)))+act+b'\0'
    nested=tag(39,struct.pack('<HH',5,1)+tag(59,b'\x05\0'+fn)+tag(0))
    plain=movie(nested+tag(0)); cws=b'CWS'+plain[3:8]+zlib.compress(plain[8:])
    for s in (plain,cws):
        r=analyse(s)
        assert r['tags']=={'39':1,'59':1} and r['references']['_level0.log']['GetMember path']['count']==1
        assert r['references']['RunActivate']['function definition']['count']==1
    # Exercise host crossings and distinguish a literal declaration from an actual call.
    push=lambda s:action(0x96,b'\x00'+s.encode()+b'\x00')
    zero=action(0x96,b'\x07'+struct.pack('<i',0))
    bridge=zero+push('ExternalInterface')+action(0x1c)+push('addCallback')+action(0x52)+action(0x17)
    visible=push('_level0')+action(0x1c)+push('_visible')+zero+action(0x4f)
    urls=action(0x83,b'FSCommand:synthetic\0unused\0')
    probe=analyse(movie(tag(12,bridge+visible+urls+b'\0')+tag(0)))['references']
    assert probe['ExternalInterface']['method receiver']['count']==1 and probe['addCallback']['CallMethod']['count']==1
    assert probe['_visible']['SetMember']['count']==1 and probe['fscommand']['GetURL command']['count']==1
    for bad in (plain[:-1],cws+b'extra',movie(tag(12,action(0x96,b'\xff'))+tag(0)),
                movie(tag(39,b'\0\0')+tag(0)), movie(tag(12,action(0x9b,b'x\0\0\0\xff\xff'))+tag(0))):
        try: analyse(bad)
        except (BadMovie,zlib.error): pass
        else: raise AssertionError('invalid movie accepted')
    return {'self_test':True}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--swf', type=Path);p.add_argument('--self-test',action='store_true');a=p.parse_args()
    if not a.self_test and not a.swf: p.error('use --self-test or --swf PATH')
    try:
        result=test() if a.self_test else {}
        if a.swf:
            if not 14<=a.swf.stat().st_size<=LIMIT: raise BadMovie('input outside size limit')
            result['movie']=analyse(a.swf.read_bytes())
        print(json.dumps(result,indent=2))
    except (ValueError,OSError,zlib.error) as e:
        print(f'analysis refused: {e}',file=sys.stderr);return 2
    return 0

if __name__ == '__main__':
    sys.exit(main())
