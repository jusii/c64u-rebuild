#!/usr/bin/env python3
"""Compare a locally built ultimate.app with the one inside an official update file.

Usage: compare.py <official.ue2> <ultimate.bin | ultimate.app> <ultimate.map> [options]

The update file carries the app as built into ultimate.app, so that is the file
to compare for the last byte: ultimate.bin holds the same image, but objcopy
fills the gap between .rodata and .data with zeros where hex2bin writes 0xFF.

  --updater         compare the updater program itself: the official file as a
                    whole against our update.ue2 or update.cfw, with
                    target/u64ii/riscv/update/output/update.map
  --list N          rows in the per-object table (default 25)
  --object NAME.o   list the differing functions of one object file
  --strict          also check the fields that "moved" ignores: call targets,
                    constants, and the data that address operands point at
  --gaps            the second direction: official code between two aligned
                    functions that none of our functions accounts for
  --diff NAME       disassemble our function(s) matching NAME and the official
                    code at the aligned place, as a unified diff
  --order NAME.o    our functions of one object file in the official order,
                    marking where our link order differs
  --dis ADDR LEN    disassemble LEN bytes of the official app at ADDR (hex)
  --context N       context lines for --diff (default 4; 0 = whole function)

The official file has no symbols. Our build has a linker map with one section
per function, so every function of our build is looked up in the official app:

  exact    its bytes occur unchanged in the official app
  moved    same instructions; only address-dependent fields differ
  const    (--strict) same instructions, but a constant, a call target or the
           data behind an address differs
  differs  not found: changed by Commodore, or not in their build at all

Both images are linked in the same object order, so matched functions also
align the two images. Everything between two aligned functions is a gap: our
unmatched functions on one side, the official bytes on the other.
"""
import difflib
import os
import re
import struct
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rv  # noqa: E402

LOAD = 0x30000
APP_START = bytes.fromhex("73700430")  # first instruction of the app
ANCHOR_WINDOW = 0x3000                 # how far an aligned function may drift from its expected place


def find_official_app(blob):
    """Return the app image embedded in the updater (hex2bin record: load, len, start)."""
    pos = 0
    while True:
        pos = blob.find(APP_START, pos)
        if pos < 0:
            raise SystemExit("no embedded app found in the official file")
        if pos >= 12:
            load, length, start = struct.unpack_from("<III", blob, pos - 12)
            if load == LOAD and start == LOAD and 0 < length <= len(blob) - pos:
                return blob[pos:pos + length], pos
        pos += 4


CFW_MAGIC = bytes.fromhex("dead1541")


def whole_image(blob):
    """An update file is one record: load address, length, start address and the
    updater image. A .cfw has a 36-byte product header in front of that."""
    if blob[:4] == CFW_MAGIC:
        blob = blob[36:]
    load, length, start = struct.unpack_from("<III", blob)
    if length != len(blob) - 12:
        raise SystemExit("not a single-record update file")
    return blob[12:], load


def mask_word(w):
    """Blank the fields of an RV32 instruction that change when code or data moves."""
    op = w & 0x7F
    if op in (0x37, 0x17, 0x6F):          # lui, auipc, jal
        return w & 0x00000FFF
    if op in (0x13, 0x03, 0x67):          # op-imm, load, jalr
        if op == 0x13 and (w >> 12) & 7 in (1, 5):   # shifts: keep the amount
            return w
        return w & 0x000FFFFF
    if op == 0x23:                        # store
        return w & 0x01FFF07F
    return w


def mask(data):
    n = len(data) // 4
    words = struct.unpack("<%dI" % n, data[:n * 4])
    return struct.pack("<%dI" % n, *(mask_word(w) for w in words))


def find_all_aligned(hay, needle, near=None, limit=64):
    """Aligned occurrences of needle. Some small functions exist in hundreds of
    identical copies, so the neighbourhood of the expected place is searched
    first and the rest of the image only when nothing is there."""
    out = []
    if near is not None:
        lo = max(near - ANCHOR_WINDOW, 0)
        pos = hay.find(needle, lo, near + ANCHOR_WINDOW + len(needle))
        while pos >= 0:
            if pos % 4 == 0:
                out.append(pos)
            pos = hay.find(needle, pos + 1, near + ANCHOR_WINDOW + len(needle))
        if out:
            return out
    pos = hay.find(needle)
    while pos >= 0 and len(out) < limit:
        if pos % 4 == 0:
            out.append(pos)
        pos = hay.find(needle, pos + 1)
    return out


def parse_map(path):
    """Return (functions, data): lists of (section, address, size, object).

    functions are the placed .text.* input sections, data the .rodata/.data ones.
    """
    out = {".text": [], ".rodata": [], ".data": []}
    cur = None
    name = None
    line_re = re.compile(r"^\s+0x([0-9a-f]+)\s+0x([0-9a-f]+)\s+(\S+)")
    full_re = re.compile(r"^ (\.\S+)\s+0x([0-9a-f]+)\s+0x([0-9a-f]+)\s+(\S+)")
    with open(path, errors="replace") as f:
        for line in f:
            m = re.match(r"^(\.[a-z]\S*)", line)
            if m:
                cur = out.get(m.group(1))
                if m.group(1) == ".bss":
                    break
                continue
            if cur is None:
                continue
            m = full_re.match(line)
            if m:
                cur.append((m.group(1), int(m.group(2), 16), int(m.group(3), 16), m.group(4)))
                name = None
                continue
            m = re.match(r"^ (\.\S+)\s*$", line)
            if m:
                name = m.group(1)
                continue
            m = line_re.match(line)
            if m and name:
                cur.append((name, int(m.group(1), 16), int(m.group(2), 16), m.group(3)))
            name = None
    funcs = [f for f in out[".text"] if f[2] > 0 and f[1] >= LOAD]
    data = [f for f in out[".rodata"] + out[".data"] if f[2] > 0 and f[1] >= LOAD]
    return sorted(funcs, key=lambda f: f[1]), sorted(data, key=lambda f: f[1])


def short_obj(obj):
    return obj.split("/")[-1].split("(")[-1].rstrip(")")


class Image:
    def __init__(self, data):
        self.data = data
        self.end = LOAD + len(data)
        self.gp = self._find_gp()

    def has(self, addr, n=1):
        return LOAD <= addr and addr + n <= self.end

    def word(self, addr):
        return struct.unpack_from("<I", self.data, addr - LOAD)[0]

    def bytes(self, addr, n):
        return self.data[addr - LOAD:addr - LOAD + n]

    def cstring(self, addr, minlen=3, maxlen=200):
        """The printable C string at addr, or None."""
        if not self.has(addr):
            return None
        end = self.data.find(b"\0", addr - LOAD, addr - LOAD + maxlen)
        if end < 0:
            return None
        s = self.data[addr - LOAD:end]
        if len(s) < minlen or any((c < 0x20 and c not in (9, 10, 13, 27)) or c > 0x7E for c in s):
            return None
        return s.decode("latin-1")

    def _find_gp(self):
        """gp is set by a lui/addi (or auipc/addi) pair in the startup code."""
        hi = None
        for pc in range(LOAD, LOAD + 0x400, 4):
            _, kind, val = rv.decode(self.word(pc), pc)
            if kind in ("lui", "auipc") and val[0] == 3:
                hi = val[1]
            elif kind == "lo" and hi is not None and val[0] == 3 and val[1] == 3:
                return (hi + val[2]) & 0xFFFFFFFF
        return None


def walk(img, start, size):
    """Decode a code range. Yields (pc, text, kind, value, absolute).

    absolute is the address an operand refers to when it can be worked out:
    jump and branch targets, lui/auipc pairs completed by addi/load/store, and
    gp-relative operands. For a constant that is no address it is None.
    """
    regs = {}
    for pc in range(start, start + size, 4):
        w = img.word(pc)
        text, kind, val = rv.decode(w, pc)
        absolute = None
        rd = (w >> 7) & 31
        writes = (w & 0x7F) not in (0x63, 0x23)
        if kind in ("jal", "branch"):
            absolute = val
            if kind == "jal" and rd:
                regs.pop(rd, None)
                if rd == 1:      # a call clobbers the temporaries
                    for r in (5, 6, 7, 10, 11, 12, 13, 14, 15, 16, 17, 28, 29, 30, 31):
                        regs.pop(r, None)
        elif kind in ("lui", "auipc"):
            regs[val[0]] = val[1]
            absolute = val[1]
        elif kind == "lo":
            rd, rs1, imm = val
            base = img.gp if rs1 == 3 else regs.get(rs1)
            is_addi = (w & 0x7F) == 0x13
            is_jalr = (w & 0x7F) == 0x67
            if base is not None:
                absolute = (base + imm) & 0xFFFFFFFF
            if is_jalr:
                for r in (1, 5, 6, 7, 10, 11, 12, 13, 14, 15, 16, 17, 28, 29, 30, 31):
                    regs.pop(r, None)
            elif is_addi and absolute is not None and rd:
                regs[rd] = absolute
            elif rd and not (rs1 == 2 and (rd in (8, 9) or 18 <= rd <= 27)):
                # a callee-saved register reloaded from the stack is an epilogue
                # in the middle of the function; the code after it still sees
                # the value set up at the top
                regs.pop(rd, None)
        elif kind == "slo":
            rs1, imm = val
            base = img.gp if rs1 == 3 else regs.get(rs1)
            if base is not None:
                absolute = (base + imm) & 0xFFFFFFFF
        elif writes and rd:
            regs.pop(rd, None)
        yield pc, text, kind, val, absolute


class Aligner:
    """Places every function of our build in the official image."""

    def __init__(self, ours, official, funcs):
        self.ours = ours
        self.off = official
        self.funcs = funcs
        self.off_masked = mask(official.data)
        self.where = {}     # our address -> official address
        self.kind = {}      # our address -> 0 exact, 1 moved, 2 differs
        self.anchors = []   # (our address, size, official address), both ascending
        self.text_end = funcs[-1][1] + funcs[-1][2]
        self._align()

    def _align(self):
        delta = 0
        last_end = LOAD
        pending = []
        for name, addr, size, obj in self.funcs:
            code = self.ours.bytes(addr, size)
            if len(code) < size:
                continue
            expected = addr + delta
            near = expected - LOAD
            cands = find_all_aligned(self.off.data, code, near)
            kind = 0
            if size >= 16 and (not cands or abs(min(cands, key=lambda p: abs(p - near)) - near) > ANCHOR_WINDOW):
                more = find_all_aligned(self.off_masked, mask(code), near)
                if more and (not cands or abs(min(more, key=lambda p: abs(p - near)) - near) <= ANCHOR_WINDOW):
                    cands = more
                    kind = 1
            if not cands:
                self.kind[addr] = 2
                pending.append((name, addr, size, obj))
                continue
            pos = min(cands, key=lambda p: abs(LOAD + p - expected)) + LOAD
            self.kind[addr] = kind
            self.where[addr] = pos
            if size >= 16 and pos >= last_end and abs(pos - expected) <= ANCHOR_WINDOW:
                self._settle(pending, last_end, addr, pos)
                pending = []
                self.anchors.append((addr, size, pos))
                delta = pos - addr
                last_end = pos + size
        self._settle(pending, last_end, None, None)

    def _settle(self, pending, off_from, next_addr, next_pos):
        """Short functions cannot be searched for. Between two aligned functions
        they are compared in place instead, from both ends of the gap."""
        if not pending:
            return
        prev = self.anchors[-1] if self.anchors else None
        for name, addr, size, obj in pending:
            places = []
            if prev:
                places.append(prev[2] + (addr - prev[0]))
            if next_addr is not None:
                places.append(next_pos - (next_addr - addr))
            code = self.ours.bytes(addr, size)
            for pos in places:
                if not self.off.has(pos, size) or pos % 4:
                    continue
                there = self.off.bytes(pos, size)
                if there == code:
                    self.kind[addr], self.where[addr] = 0, pos
                    break
                if mask(there) == mask(code) and self._same_shape(addr, pos, size):
                    self.kind[addr], self.where[addr] = 1, pos
                    break

    def _same_shape(self, addr, pos, size):
        """A masked match of a few instructions means little; require the
        plain constants to agree as well."""
        return not strict_check(self, addr, pos, size, data_syms=None, light=True)

    def to_official(self, addr):
        """Map an address inside one of our placed functions to the official image."""
        lo, hi = 0, len(self._starts())
        starts = self._starts()
        while lo < hi:
            mid = (lo + hi) // 2
            if starts[mid][0] <= addr:
                lo = mid + 1
            else:
                hi = mid
        if lo == 0:
            return None
        a, size, pos = starts[lo - 1]
        if addr < a + size:
            return pos + (addr - a)
        return None

    def _starts(self):
        if not hasattr(self, "_s") or len(self._s) != len(self.where):
            sizes = {f[1]: f[2] for f in self.funcs}
            self._s = sorted((a, sizes[a], p) for a, p in self.where.items())
            self._rev = sorted((p, sizes[a], a) for a, p in self.where.items())
            self._names = {f[1]: f[0] for f in self.funcs}
        return self._s

    def code_equiv(self, a, b):
        """Is official address b the counterpart of our code address a?
        True / False, or None when our side is a function that is not placed."""
        if self.to_official(a) == b:
            return True
        if not hasattr(self, "_all"):
            self._all = sorted((f[1], f[2], f[0]) for f in self.funcs)
        al = self._all
        lo, hi = 0, len(al)
        while lo < hi:
            mid = (lo + hi) // 2
            if al[mid][0] <= a:
                lo = mid + 1
            else:
                hi = mid
        if lo == 0:
            return None
        start, size, _ = al[lo - 1]
        if a >= start + size or self.kind.get(start, 2) == 2:
            return None
        n = start + size - a
        if not self.off.has(b, n):
            return False
        # an identical copy elsewhere (the linker keeps several of some small functions)
        return mask(self.ours.bytes(a, n)) == mask(self.off.bytes(b, n))

    def official_name(self, addr):
        """Name an official code address through the alignment, or None."""
        self._starts()
        rev = self._rev
        lo, hi = 0, len(rev)
        while lo < hi:
            mid = (lo + hi) // 2
            if rev[mid][0] <= addr:
                lo = mid + 1
            else:
                hi = mid
        if lo == 0:
            return None
        p, size, a = rev[lo - 1]
        if addr < p + size:
            off = addr - p
            n = self._names[a].replace(".text.", "")
            return n if off == 0 else "%s+0x%x" % (n, off)
        return None

    def our_name(self, addr):
        self._starts()
        s = self._s
        lo, hi = 0, len(s)
        while lo < hi:
            mid = (lo + hi) // 2
            if s[mid][0] <= addr:
                lo = mid + 1
            else:
                hi = mid
        cands = [f for f in self.funcs if f[1] <= addr < f[1] + f[2]] if lo == 0 else None
        if lo:
            a, size, _ = s[lo - 1]
            if addr < a + size:
                n = self._names[a].replace(".text.", "")
                return n if addr == a else "%s+0x%x" % (n, addr - a)
        if not hasattr(self, "_all"):
            self._all = sorted((f[1], f[2], f[0]) for f in self.funcs)
        al = self._all
        lo, hi = 0, len(al)
        while lo < hi:
            mid = (lo + hi) // 2
            if al[mid][0] <= addr:
                lo = mid + 1
            else:
                hi = mid
        if lo:
            a, size, n = al[lo - 1]
            if addr < a + size:
                n = n.replace(".text.", "")
                return n if addr == a else "%s+0x%x" % (n, addr - a)
        return None


def data_equal(al, a, b, n, depth=2):
    """Compare n bytes of data at a (ours) and b (official). Words that are
    pointers into both images are followed for strings and otherwise accepted."""
    ours, off = al.ours, al.off
    if not ours.has(a, n) or not off.has(b, n):
        return ours.has(a, n) == off.has(b, n)
    i = 0
    while i < n:
        if n - i >= 4 and (a + i) % 4 == 0:
            wa, wb = ours.word(a + i), off.word(b + i)
            if wa != wb:
                if (wa - wb) & 0xFFFFFFFF == (a - b) & 0xFFFFFFFF:
                    pass        # an offset relative to the table itself (switch tables)
                elif ours.end <= wa < 0x10000000 and off.end <= wb < 0x10000000:
                    pass        # a pointer into bss
                elif not (ours.has(wa) and off.has(wb)):
                    return False
                if not ours.has(wa):
                    pass
                elif wa < al.text_end:
                    if al.code_equiv(wa, wb) is False:
                        return False
                else:
                    # a pointer to data: only text can be judged from here
                    sa, sb = ours.cstring(wa, 4), off.cstring(wb, 4)
                    if sa is not None and sb is not None and sa != sb:
                        return False
                    if wb < al.text_end + (LOAD - LOAD):
                        pass
            i += 4
        else:
            if ours.data[a - LOAD + i] != off.data[b - LOAD + i]:
                return False
            i += 1
    return True


def strict_check(al, addr, pos, size, data_syms, light=False):
    """Compare one of our functions with the official code at pos, operand by
    operand. Returns a list of (offset, ours, official) for what differs."""
    out = []
    ours, off = al.ours, al.off
    for (pa, ta, ka, va, aa), (pb, tb, kb, vb, ab) in zip(walk(ours, addr, size), walk(off, pos, size)):
        o = pa - addr
        if ta != tb:
            out.append((o, ta, tb))
            continue
        if ka is None:
            continue
        if ka == "branch":
            if aa - pa != ab - pb:
                out.append((o, ta.format("%+d" % (aa - pa)), tb.format("%+d" % (ab - pb))))
            continue
        if ka == "jal":
            if aa - addr < size and aa >= addr:        # jump inside the function
                if aa - pa != ab - pb:
                    out.append((o, ta.format("%+d" % (aa - pa)), tb.format("%+d" % (ab - pb))))
                continue
            if light:
                continue
            if al.code_equiv(aa, ab) is False:
                out.append((o, ta.format(al.our_name(aa) or hex(aa)), tb.format(al.official_name(ab) or hex(ab))))
            continue
        if ka in ("lui", "auipc"):
            continue                                   # judged where the pair completes
        imm_a = va[2] if ka == "lo" else va[1]
        imm_b = vb[2] if kb == "lo" else vb[1]
        if aa is None and ab is None:                  # a plain constant
            if imm_a != imm_b:
                out.append((o, ta.format(imm_a), tb.format(imm_b)))
            continue
        if aa is None or ab is None:
            out.append((o, ta.format(imm_a), tb.format(imm_b)))
            continue
        if light:
            continue
        if aa == ab and imm_a == imm_b:                # a large constant, not an address
            continue
        in_a, in_b = ours.has(aa), off.has(ab)
        if in_a != in_b:
            out.append((o, ta.format(hex(aa)), tb.format(hex(ab))))
            continue
        if not in_a:                                   # registers, bss: only fixed addresses can be judged
            if (aa < LOAD or aa >= 0x10000000) and aa != ab:
                out.append((o, ta.format(hex(aa)), tb.format(hex(ab))))
            continue
        eq = al.code_equiv(aa, ab)
        if eq is not None or aa < al.text_end:
            if eq is False:
                out.append((o, ta.format(al.our_name(aa)), tb.format(al.official_name(ab) or hex(ab))))
            continue
        sa, sb = ours.cstring(aa, 1), off.cstring(ab, 1)
        if sa is not None and sb is not None and (sa == sb or (len(sa) > 3 and len(sb) > 3)):
            if sa != sb:
                out.append((o, ta.format(repr(sa)), tb.format(repr(sb))))
            continue
        n = 1 if aa & 1 else 2 if aa & 2 else 4   # size unknown: no more than its alignment allows
        if data_syms:
            sym = data_syms.get(aa)
            if sym:
                n = min(sym, 8192)
        if not data_equal(al, aa, ab, n):
            out.append((o, ta.format("data@%x[%d]" % (aa, n)), tb.format("data@%x" % ab)))
    return out


def symbolize(al, img, start, size, is_official, raw=False):
    """Disassemble a range into lines whose operands are names, not addresses."""
    lines = []
    for pc, text, kind, val, absolute in walk(img, start, size):
        if kind is None:
            lines.append((pc, text))
            continue
        if kind == "branch":
            lines.append((pc, text.format(".%+d" % (absolute - pc))))
            continue
        if kind in ("lui", "auipc"):
            lines.append((pc, text.format("%hi")))
            continue
        imm = val[2] if kind == "lo" else (val[1] if kind == "slo" else None)
        if absolute is None:
            lines.append((pc, text.format(imm)))
            continue
        if kind == "jal" and start <= absolute < start + size:
            lines.append((pc, text.format(".%+d" % (absolute - pc))))
            continue
        name = None
        if img.has(absolute):
            name = al.official_name(absolute) if is_official else al.our_name(absolute)
            if name is None:
                s = img.cstring(absolute)
                if s is not None:
                    name = repr(s)
                elif kind == "jal":
                    name = "<code:%x>" % absolute if raw else "<code>"
                else:
                    name = "<data:%x>" % absolute if raw else "<data>"
        elif absolute >= 0x10000000 or absolute < LOAD:
            name = "0x%x" % absolute
        else:
            name = "<bss:%x>" % absolute if raw else "<bss>"
        lines.append((pc, text.format(name)))
    return lines


def gaps(al, text_end_ours):
    """Yield (our_start, our_size, official_start, official_size, our functions)
    for every stretch between two aligned functions."""
    funcs = al.funcs
    by_addr = {f[1]: f for f in funcs}
    anchors = al.anchors
    for i in range(len(anchors) - 1):
        a, size, pos = anchors[i]
        b, _, pos2 = anchors[i + 1]
        ours_n = b - (a + size)
        off_n = pos2 - (pos + size)
        if ours_n == 0 and off_n == 0:
            continue
        between = [f for f in funcs if a + size <= f[1] < b]
        unplaced = [f for f in between if al.kind.get(f[1]) == 2]
        if not unplaced and ours_n == off_n:
            continue
        yield a + size, ours_n, pos + size, off_n, between


def main():
    args = []
    top = 25
    only = None
    strict = False
    show_gaps = False
    diff = None
    dis = None
    updater = False
    context = 4
    order = None
    argv = sys.argv[1:]
    while argv:
        a = argv.pop(0)
        if a == "--list":
            top = int(argv.pop(0))
        elif a == "--object":
            only = argv.pop(0)
        elif a == "--strict":
            strict = True
        elif a == "--updater":
            updater = True
        elif a == "--gaps":
            show_gaps = True
        elif a == "--diff":
            diff = argv.pop(0)
        elif a == "--order":
            order = argv.pop(0)
        elif a == "--context":
            context = int(argv.pop(0))
        elif a == "--dis":
            dis = (int(argv.pop(0), 16), int(argv.pop(0), 0))
        else:
            args.append(a)
    if len(args) != 3:
        raise SystemExit(__doc__)
    official_blob = open(args[0], "rb").read()
    our_data = open(args[1], "rb").read()
    if updater:
        global LOAD
        official_data, LOAD = whole_image(official_blob)
        where = len(official_blob) - len(official_data)
        our_data, our_load = whole_image(our_data)
        if our_load != LOAD:
            raise SystemExit("load addresses differ: ours 0x%x, official 0x%x" % (our_load, LOAD))
    else:
        if len(our_data) > 12 and struct.unpack_from("<III", our_data) == (LOAD, len(our_data) - 12, LOAD):
            our_data = our_data[12:]      # ultimate.app: the image behind a load/length/start record
        official_data, where = find_official_app(official_blob)
    ours = Image(our_data)
    official = Image(official_data)
    funcs, data = parse_map(args[2])
    al = Aligner(ours, official, funcs)
    data_syms = {d[1]: d[2] for d in data}

    if dis:
        for pc, text in symbolize(al, official, dis[0], dis[1], True, raw=True):
            print("%06x  %s" % (pc, text))
        return

    if order:
        mine = [f for f in funcs if short_obj(f[3]) == order]
        rank = {f[1]: i for i, f in enumerate(mine)}
        placed = sorted((al.where[f[1]], f) for f in mine if al.kind.get(f[1]) != 2)
        prev = -1
        end = None
        for pos, f in placed:
            flag = "" if rank[f[1]] == prev + 1 else "  <-- ours #%d follows #%d" % (rank[f[1]], prev)
            hole = "" if end is None or pos == end else "  (%+d bytes before)" % (pos - end)
            print("0x%06x %5d #%-3d %s%s%s" % (pos, f[2], rank[f[1]], f[0].replace(".text.", ""), hole, flag))
            prev = rank[f[1]]
            end = pos + f[2]
        for f in mine:
            if al.kind.get(f[1]) == 2:
                print("unplaced %5d #%-3d %s" % (f[2], rank[f[1]], f[0].replace(".text.", "")))
        return

    if diff:
        hits = [f for f in funcs if diff in f[0]]
        if not hits:
            raise SystemExit("no function matches %r" % diff)
        for name, addr, size, obj in hits:
            if al.kind[addr] != 2:
                pos = al.where[addr]
                n_off = size
                label = "placed"
            else:
                g = [x for x in gaps(al, None) if x[0] <= addr < x[0] + x[1]]
                if not g:
                    print("%s: not between two aligned functions" % name)
                    continue
                our_start, ours_n, pos, n_off, between = g[0]
                # line the function up inside its gap: same distance from the nearer end
                head = addr - our_start
                tail = our_start + ours_n - (addr + size)
                others = [f for f in between if f[1] != addr and al.kind.get(f[1]) == 2]
                if not others:
                    label = "whole gap"
                elif head <= tail:
                    pos, n_off = pos + head, n_off - head - tail
                    label = "gap, lined up from the front"
                else:
                    label = "gap, lined up from the back"
                    pos, n_off = pos + head + (n_off - ours_n), size
                n_off = max(n_off, 0)
            print("=== %s (%s, %d bytes at 0x%x) vs official 0x%x (%d bytes, %s)" %
                  (name, short_obj(obj), size, addr, pos, n_off, label))
            la = symbolize(al, ours, addr, size, False)
            lb = symbolize(al, official, pos, n_off, True)
            ta = [t for _, t in la]
            tb = [t for _, t in lb]
            sm = difflib.SequenceMatcher(None, ta, tb, autojunk=False)
            for group in (sm.get_grouped_opcodes(context) if context else [sm.get_opcodes()]):
                print("@@ ours +0x%x / official 0x%x" % (la[group[0][1]][0] - addr if group[0][1] < len(la) else size,
                                                         lb[group[0][3]][0] if group[0][3] < len(lb) else pos + n_off))
                for tag, i1, i2, j1, j2 in group:
                    if tag == "equal":
                        for k in range(i1, i2):
                            print("   %s" % ta[k])
                    else:
                        for k in range(i1, i2):
                            print(" - %s" % ta[k])
                        for k in range(j1, j2):
                            print(" + %s" % tb[k])
        return

    stats = defaultdict(lambda: [0, 0, 0, 0])     # object -> exact, moved, const, differs (bytes)
    differing = []
    consts = []
    total = [0, 0, 0, 0]
    for name, addr, size, obj in funcs:
        if addr not in al.kind:
            continue
        obj = short_obj(obj)
        kind = al.kind[addr]
        col = (0, 1, 3)[kind]
        if kind == 2:
            differing.append((size, obj, name))
        elif strict and kind == 1:
            bad = strict_check(al, addr, al.where[addr], size, data_syms)
            if bad:
                col = 2
                consts.append((size, obj, name, addr, bad))
        stats[obj][col] += size
        total[col] += size

    print("official app: %d bytes at offset 0x%x of the update file" % (len(official.data), where))
    print("our app:      %d bytes (difference %+d)" % (len(ours.data), len(official.data) - len(ours.data)))
    all_bytes = sum(total)
    if len(ours.data) == len(official.data):
        bad = [i for i in range(len(ours.data)) if ours.data[i] != official.data[i]]
        if not bad:
            print("bytes:        identical")
            if updater:
                same = open(args[1], "rb").read() == official_blob
                print("files:        %s" % ("identical" if same else "differ in the header"))
        else:
            print("bytes:        %d differ, the first at 0x%x (ours %02x, official %02x)" %
                  (len(bad), LOAD + bad[0], ours.data[bad[0]], official.data[bad[0]]))
            if all(ours.data[i] == 0 and official.data[i] == 0xFF for i in bad):
                print("              all of them fill bytes (00 against FF): compare ultimate.app instead of ultimate.bin")
    print("our code:     %d bytes in functions" % all_bytes)
    labels = ("exact", "moved", "const", "differs")
    for i, label in enumerate(labels):
        if label == "const" and not strict:
            continue
        print("  %-8s %8d bytes  %5.1f%%" % (label, total[i], 100.0 * total[i] / all_bytes))
    print()
    key = (lambda kv: -(kv[1][3] + kv[1][2])) if strict else (lambda kv: -kv[1][3])
    rows = sorted(stats.items(), key=key)
    if strict:
        print("%-34s %8s %8s %8s %8s" % (("object file",) + labels))
    else:
        print("%-34s %8s %8s %8s" % ("object file", "exact", "moved", "differs"))
    for obj, (e, m, c, d) in rows[:top]:
        if d == 0 and c == 0:
            break
        if strict:
            print("%-34s %8d %8d %8d %8d" % (obj, e, m, c, d))
        else:
            print("%-34s %8d %8d %8d" % (obj, e, m, d))
    clean = sum(1 for _, v in stats.items() if v[3] == 0 and v[2] == 0)
    print("\n%d of %d object files have no differing function" % (clean, len(stats)))

    if only:
        print("\nDiffering functions in %s:" % only)
        for size, obj, name in sorted(differing, reverse=True):
            if obj == only:
                print("  %6d  %s" % (size, name))
    if strict:
        shown = [c for c in consts if only is None or c[1] == only]
        print("\nSame instructions, different operand (%d functions):" % len(consts))
        for size, obj, name, addr, bad in sorted(shown, key=lambda c: (c[1], c[3]))[:top if only is None else None]:
            print("  %s  %s  (%d bytes, %d places)" % (obj, name, size, len(bad)))
            for o, x, y in bad[:6 if only is None else None]:
                print("      +0x%-4x ours: %-40s official: %s" % (o, x, y))

    if show_gaps:
        print("\nGaps between aligned functions (ours -> official):")
        by_obj = {f[1] + f[2]: f[3] for f in funcs}   # an empty gap belongs with the function before it
        net = 0
        for our_start, ours_n, pos, off_n, between in gaps(al, None):
            names = ["%s[%d]" % (f[0].replace(".text.", ""), f[2]) for f in between if al.kind.get(f[1]) == 2]
            objs = sorted(set(short_obj(f[3]) for f in between)) or [short_obj(by_obj[our_start])]
            if only and only not in objs:
                continue
            net += off_n - ours_n
            tag = "official only" if not names else ""
            print("  0x%06x %6d -> 0x%06x %6d  (%+d) %s %s %s" %
                  (our_start, ours_n, pos, off_n, off_n - ours_n, ",".join(objs), tag, " ".join(names)))
        print("  net: official has %+d bytes of code in these gaps" % net)


if __name__ == "__main__":
    main()
