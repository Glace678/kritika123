"""Unchanged read-only UI timeline summary. Does not execute input or start media."""

from swf_ui_records import (
    BadMovie,
    CANON,
    Cursor,
    FunctionRef,
    Graph,
    MAX_ACTIONS,
    MAX_DEPTH,
    Symbol,
    UNKNOWN,
    collections,
    literal,
)


class Analysis:
    def __init__(self, movie, targets=None):
        self.b = movie
        self.tags = collections.Counter()
        self.ops = collections.Counter()
        self.notes = collections.Counter()
        self.graph = Graph()
        self.targets = set() if targets is None else set(targets)
        self.pools = 0
        self.count = 0
        self.refs = {}

    def ref(self, value, usage, va, scope, frame):
        if not isinstance(value, str):
            return
        key = CANON.get(value.casefold())
        if key is None:
            return
        row = self.refs.setdefault(key, {}).setdefault(usage, {"count": 0, "examples": []})
        row["count"] += 1
        if len(row["examples"]) < 5:
            row["examples"].append({"expanded_offset": hex(va), "scope": scope, "frame": frame})

    def read_nested_op(self, op, c, child, scope, frame, va, stack, pop, registers):
        match op:
            case 0x9B | 0x8E:
                name = c.cstr()
                self.ref(name, "function definition", va, scope, frame)
                n = c.u16()
                if op == 0x8E:
                    c.take(3)
                for _ in range(n):
                    if op == 0x8E:
                        c.take(1)
                    c.cstr()
                nbytes = c.u16()
                child(nbytes, f"{scope}/fn@{va:X}")
                fn = f"{scope}/fn@{va:X}"
                if name:
                    self.graph.bindings[fn] = name
                else:
                    stack.append(FunctionRef(fn))
            case 0x94:  # With
                n = c.u16()
                pop()
                child(n, f"{scope}/with@{va:X}")
                stack.clear()
                registers.clear()
            case 0x8F:  # Try/Catch/Finally, even when a size is zero
                flags = c.u8()
                sizes = [c.u16() for _ in range(3)]
                if flags & 4:
                    c.u8()
                else:
                    c.cstr()
                for n, label in zip(sizes, ("try", "catch", "finally")):
                    child(n, f"{scope}/{label}@{va:X}")
                stack.clear()
                registers.clear()

    def record_access_op(self, op, scope, frame, va, stack, pop, path, args):
        match op:
            case 0x1C:
                s = pop()
                self.ref(s, "GetVariable", va, scope, frame)
                stack.append(Symbol(s) if isinstance(s, str) else UNKNOWN)
            case 0x1D:
                pop()
                self.ref(pop(), "SetVariable", va, scope, frame)
            case 0x4E | 0x4F:
                assigned = pop() if op == 0x4F else None
                member, obj = pop(), pop()
                if isinstance(assigned, FunctionRef) and literal(member):
                    self.graph.bindings[assigned.path] = member
                combined = path(obj, member)
                use = "GetMember" if op == 0x4E else "SetMember"
                self.ref(member, use, va, scope, frame)
                self.ref(combined, use + " path", va, scope, frame)
                if op == 0x4E:
                    stack.append(combined)
            case 0x3D | 0x52:
                name = pop()
                self.ref(name, "CallFunction" if op == 0x3D else "CallMethod", va, scope, frame)
                obj = pop() if op == 0x52 else UNKNOWN
                if op == 0x52:
                    self.ref(path(obj, name), "CallMethod path", va, scope, frame)
                    if isinstance(obj, str) and obj.split(".")[-1].casefold() == "externalinterface":
                        self.ref("ExternalInterface", "method receiver", va, scope, frame)
                n, av = args()
                if op == 0x3D and type(name) is str and name.casefold() == "fscommand":
                    self.graph.call(
                        scope,
                        frame,
                        va,
                        obj,
                        av[0] if av else None,
                        None if n is None else max(0, n - 1),
                        av,
                        "host.fscommand",
                    )
                else:
                    self.graph.call(scope, frame, va, obj, name, n, av)
                result = (
                    Symbol(str(obj) + ".getInstance()")
                    if n == 0 and name == "getInstance" and isinstance(obj, Symbol)
                    else UNKNOWN
                )
                stack.append(result)
            case 0x42:  # InitArray, entries pop in source order
                n, av = args()
                stack.append(av if n is not None else UNKNOWN)

    def record_host_op(self, op, c, scope, frame, va, stack, pop, args):
        match op:
            case 0x83:
                url = c.cstr()
                target = c.cstr()
                if url.casefold().startswith("fscommand:"):
                    self.ref("fscommand", "GetURL command", va, scope, frame)
                    self.graph.call(scope, frame, va, None, url[10:], 1, (), "host.geturl_fscommand")
            case 0x9A:
                c.u8()
                pop()
                url = pop()
                if type(url) is str and url.casefold().startswith("fscommand:"):
                    self.ref("fscommand", "GetURL2 command", va, scope, frame)
                    self.graph.call(scope, frame, va, None, url[10:], 1, (), "host.geturl2_fscommand")
            case 0x2D:
                self.ref("fscommand", "FSCommand2 action", va, scope, frame)
                n, av = args()
                self.graph.call(
                    scope,
                    frame,
                    va,
                    None,
                    av[0] if av else None,
                    None if n is None else max(0, n - 1),
                    av,
                    "host.fscommand2",
                )
                stack.append(UNKNOWN)

    def update_stack_op(self, op, c, scope, frame, va, stack, pop, registers):
        match op:
            case 0x17:
                pop()
            case 0x4C:
                stack.append(stack[-1] if stack else UNKNOWN)
            case 0x4D:
                x, y = pop(), pop()
                stack.extend((x, y))
            case 0x47 | 0x21:  # Add2/StringAdd. Only fold literal-sized text.
                right, left = pop(), pop()
                stack.append(
                    left + right
                    if isinstance(left, str) and isinstance(right, str) and len(left) + len(right) < 192
                    else UNKNOWN
                )
            case 0x87:
                registers[c.u8()] = stack[-1] if stack else UNKNOWN
            case 0x22:
                prop, target = pop(), pop()
                if prop == 7:
                    self.ref("_visible", "GetProperty index 7", va, scope, frame)
                stack.append(UNKNOWN)
            case 0x23:
                pop()
                prop, target = pop(), pop()
                if prop == 7:
                    self.ref("_visible", "SetProperty index 7", va, scope, frame)
            case _:
                # No execution/symbolic guesses beyond the tracked straight-line stack idioms.
                stack.clear()

    def decode_push_operand(self, c, pool, registers, ty):
        match ty:
            case 0:
                v = c.cstr()
            case 1:
                c.take(4)
                v = UNKNOWN
            case 2 | 3:
                v = UNKNOWN
            case 4:
                v = registers.get(c.u8(), UNKNOWN)
            case 5:
                v = bool(c.u8())
            case 6:
                c.take(8)
                v = UNKNOWN
            case 7:
                v = int.from_bytes(c.take(4), "little", signed=True)
            case 8 | 9:
                ix = c.u8() if ty == 8 else c.u16()
                v = pool[ix] if ix < len(pool) else UNKNOWN
                if v is UNKNOWN:
                    self.notes["unresolved constant index"] += 1
            case _:
                raise BadMovie(f"unknown Push type {ty}")
        return v

    def read_pushed_values(self, c, pool, registers, scope, frame, va, stack):
        while c.p < c.end:
            ty = c.u8()
            v = self.decode_push_operand(c, pool, registers, ty)
            self.ref(v, "pushed name", va, scope, frame)
            stack.append(v)
            if len(stack) > 4096:
                stack.clear()

    def read_child_actions(self, block, c, n, label, frame, depth, pool):
        # Ordinary AVM1 encodes nested bodies immediately AFTER the action header.
        # Accept an entirely inline body too, but never read beyond its enclosing block.
        if n == 0:
            return
        if c.end - c.p >= n:
            s = c.p
            c.take(n)
        elif c.p == c.end:
            s = block.p
            block.take(n)
        else:
            raise BadMovie("partial nested action body")
        self.actions(s, s + n, label, frame, depth + 1, pool)

    def read_constant_pool(self, c, va, scope, frame):
        n = c.u16()
        pool = tuple(c.cstr() for _ in range(n))
        if c.p != c.end:
            raise BadMovie("trailing pool data")
        self.pools += n
        for s in pool:
            self.ref(s, "pool declaration", va, scope, frame)
        return pool

    def validate_branch_target(self, c, block, a, e, stack, registers):
        rel = int.from_bytes(c.take(2), "little", signed=True)
        target = block.p + rel
        if not 0 <= target <= len(self.b):
            raise BadMovie("branch beyond movie")
        if not a <= target <= e:
            self.notes["branches crossing nested scope"] += 1
        self.targets.add(target)
        stack.clear()
        registers.clear()

    def actions(self, a, e, scope, frame, depth, pool=()):
        if depth > MAX_DEPTH:
            raise BadMovie("AVM1 nesting limit")
        block = Cursor(self.b, a, e)
        stack = []
        registers = {}

        def pop():
            return stack.pop() if stack else UNKNOWN

        def path(obj, member):
            if isinstance(obj, str) and isinstance(member, str) and len(obj) + len(member) < 192:
                return Symbol(obj + "." + member)
            return UNKNOWN

        def args():
            n = pop()
            if type(n) is not int or not 0 <= n <= 1024:
                stack.clear()
                return None, ()
            # If earlier stack state is unavailable, preserve any proven top arguments,
            # not stale values from before a control-flow boundary.
            return n, tuple(pop() for _ in range(n))

        while block.p < e:
            va = block.p
            if va in self.targets:
                stack.clear()
                registers.clear()
            op = block.u8()
            if op == 0:
                if any(self.b[block.p : e]):
                    self.notes["unparsed bytes after action End"] += 1
                return
            self.count += 1
            if self.count > MAX_ACTIONS:
                raise BadMovie("AVM1 action budget exceeded")
            self.ops[op] += 1
            size = block.u16() if op >= 0x80 else 0
            c = Cursor(self.b, block.p, block.p + size)
            block.take(size)

            def child(n, label):
                self.read_child_actions(block, c, n, label, frame, depth, pool)

            match op:
                case 0x88:  # ConstantPool
                    pool = self.read_constant_pool(c, va, scope, frame)
                case 0x96:  # Push: resolved constant indexes are syntax, not proof of a runtime call
                    self.read_pushed_values(c, pool, registers, scope, frame, va, stack)
                case 0x9B | 0x8E | 0x94 | 0x8F:
                    self.read_nested_op(op, c, child, scope, frame, va, stack, pop, registers)
                case 0x1C | 0x1D | 0x4E | 0x4F | 0x3D | 0x52 | 0x42:
                    self.record_access_op(op, scope, frame, va, stack, pop, path, args)
                case 0x99 | 0x9D:  # Branch or jump: straight-line constants do not cross a join.
                    self.validate_branch_target(c, block, a, e, stack, registers)
                case 0x83 | 0x9A | 0x2D:
                    self.record_host_op(op, c, scope, frame, va, stack, pop, args)
                case _:
                    self.update_stack_op(op, c, scope, frame, va, stack, pop, registers)
        return

    def placement(self, a, end, scope, frame, tag):
        c = Cursor(self.b, a, end)
        flags = c.u8()
        more = c.u8() if tag == 70 else 0
        depth = c.u16()
        if tag == 70 and (more & 8 or (more & 16 and flags & 2)):
            c.cstr()
        sid = c.u16() if flags & 2 else None

        def bitfield(matrix):
            bit = c.p * 8

            def bits(n):
                nonlocal bit
                if bit + n > end * 8:
                    raise BadMovie("truncated placement transform")
                v = 0
                for _ in range(n):
                    v = v * 2 + ((self.b[bit // 8] >> (7 - bit % 8)) & 1)
                    bit += 1
                return v

            if matrix:
                for _ in range(2):
                    if bits(1):
                        bits(2 * bits(5))
                bits(2 * bits(5))
            else:
                add, mul, n = bits(1), bits(1), bits(4)
                bits(4 * n * (add + mul))
            c.p = (bit + 7) // 8

        if flags & 4:
            bitfield(True)
        if flags & 8:
            bitfield(False)
        if flags & 16:
            c.u16()
        if flags & 32:
            name = c.cstr()
            if sid is not None and literal(name):
                self.graph.placements[sid].append(
                    {"parent_scope": scope, "instance": name, "depth": depth, "frame": frame}
                )

    def timeline_frame_actions(self, typ, n, a, at, c, scope, depth, frame):
        match typ:
            case 1:
                frame += 1
            case 39:
                if n < 6:
                    raise BadMovie("short sprite")
                sid = int.from_bytes(self.b[a : a + 2], "little")
                self.timeline(a + 4, c.p, f"sprite:{sid}", depth + 1)
            case 12:
                self.actions(a, c.p, f"{scope}/action@{at:X}", frame, 0)
            case 59:
                if n < 2:
                    raise BadMovie("short init action")
                sid = int.from_bytes(self.b[a : a + 2], "little")
                self.actions(a + 2, c.p, f"{scope}/init:{sid}@{at:X}", frame, 0)
        return frame

    def timeline(self, start, end, scope="root", depth=0):
        if depth > MAX_DEPTH:
            raise BadMovie("sprite nesting limit")
        c = Cursor(self.b, start, end)
        frame = 1
        while c.p < end:
            at = c.p
            h = c.u16()
            typ = h >> 6
            n = h & 63
            if n == 63:
                n = int.from_bytes(c.take(4), "little")
            a = c.p
            c.take(n)
            self.tags[typ] += 1
            if typ == 0:
                if n or c.p != end:
                    raise BadMovie("misplaced End tag")
                return
            if typ in (56, 76):
                payload = Cursor(self.b, a, c.p)
                for _ in range(payload.u16()):
                    sid = payload.u16()
                    self.graph.exports[sid] = payload.cstr()
                if payload.p != c.p:
                    raise BadMovie("trailing export names")
            if typ == 43:
                payload = Cursor(self.b, a, c.p)
                self.graph.labels[scope, frame] = payload.cstr()
            elif typ in (26, 70):
                self.placement(a, c.p, scope, frame, typ)
            frame = self.timeline_frame_actions(typ, n, a, at, c, scope, depth, frame)
        raise BadMovie("missing End tag")
