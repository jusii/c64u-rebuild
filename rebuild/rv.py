"""Minimal RV32IM decoder used by compare.py (no compressed instructions).

decode(word, pc) returns (text, kind, value):
  kind  None, or one of
        'jal'    value = absolute target
        'branch' value = absolute target
        'lui'    value = (rd, imm << 12)
        'auipc'  value = (rd, pc + (imm << 12))
        'lo'     value = (rd, rs1, imm)   addi / load / jalr: may complete a lui/auipc pair
        'slo'    value = (rs1, imm)       store: may complete a lui/auipc pair
  text  the instruction with every address-dependent immediate replaced by '{}',
        to be filled in by the caller once the target is known
"""

REG = ("zero ra sp gp tp t0 t1 t2 s0 s1 a0 a1 a2 a3 a4 a5 a6 a7 "
       "s2 s3 s4 s5 s6 s7 s8 s9 s10 s11 t3 t4 t5 t6").split()


def sx(v, bits):
    return v - (1 << bits) if v & (1 << (bits - 1)) else v


def decode(w, pc):
    op = w & 0x7F
    rd = (w >> 7) & 31
    f3 = (w >> 12) & 7
    rs1 = (w >> 15) & 31
    rs2 = (w >> 20) & 31
    f7 = w >> 25
    imm_i = sx(w >> 20, 12)
    if op == 0x37:
        return "lui %s,{}" % REG[rd], "lui", (rd, (w & 0xFFFFF000))
    if op == 0x17:
        return "auipc %s,{}" % REG[rd], "auipc", (rd, (pc + sx(w & 0xFFFFF000, 32)) & 0xFFFFFFFF)
    if op == 0x6F:
        imm = sx(((w >> 31) << 20) | (((w >> 12) & 0xFF) << 12) | (((w >> 20) & 1) << 11) | (((w >> 21) & 0x3FF) << 1), 21)
        return "jal %s,{}" % REG[rd], "jal", (pc + imm) & 0xFFFFFFFF
    if op == 0x67 and f3 == 0:
        return "jalr %s,{}(%s)" % (REG[rd], REG[rs1]), "lo", (rd, rs1, imm_i)
    if op == 0x63:
        imm = sx(((w >> 31) << 12) | (((w >> 7) & 1) << 11) | (((w >> 25) & 0x3F) << 5) | (((w >> 8) & 0xF) << 1), 13)
        name = ("beq", "bne", "b?2", "b?3", "blt", "bge", "bltu", "bgeu")[f3]
        return "%s %s,%s,{}" % (name, REG[rs1], REG[rs2]), "branch", (pc + imm) & 0xFFFFFFFF
    if op == 0x03:
        name = ("lb", "lh", "lw", "l?3", "lbu", "lhu", "l?6", "l?7")[f3]
        return "%s %s,{}(%s)" % (name, REG[rd], REG[rs1]), "lo", (rd, rs1, imm_i)
    if op == 0x23:
        imm = sx((f7 << 5) | rd, 12)
        name = ("sb", "sh", "sw", "s?3", "s?4", "s?5", "s?6", "s?7")[f3]
        return "%s %s,{}(%s)" % (name, REG[rs2], REG[rs1]), "slo", (rs1, imm)
    if op == 0x13:
        if f3 == 1:
            return "slli %s,%s,%d" % (REG[rd], REG[rs1], rs2), None, None
        if f3 == 5:
            return "%s %s,%s,%d" % ("srai" if f7 & 0x20 else "srli", REG[rd], REG[rs1], rs2), None, None
        name = ("addi", "", "slti", "sltiu", "xori", "", "ori", "andi")[f3]
        if f3 == 0:
            return "addi %s,%s,{}" % (REG[rd], REG[rs1]), "lo", (rd, rs1, imm_i)
        return "%s %s,%s,%d" % (name, REG[rd], REG[rs1], imm_i), None, None
    if op == 0x33:
        if f7 == 1:
            name = ("mul", "mulh", "mulhsu", "mulhu", "div", "divu", "rem", "remu")[f3]
        elif f7 == 0x20:
            name = {0: "sub", 5: "sra"}.get(f3, "op?")
        else:
            name = ("add", "sll", "slt", "sltu", "xor", "srl", "or", "and")[f3]
        return "%s %s,%s,%s" % (name, REG[rd], REG[rs1], REG[rs2]), None, None
    if op == 0x73:
        if w == 0x00000073:
            return "ecall", None, None
        if w == 0x00100073:
            return "ebreak", None, None
        if w == 0x30200073:
            return "mret", None, None
        if w == 0x10500073:
            return "wfi", None, None
        name = ("", "csrrw", "csrrs", "csrrc", "", "csrrwi", "csrrsi", "csrrci")[f3]
        src = REG[rs1] if f3 < 4 else str(rs1)
        return "%s %s,0x%x,%s" % (name, REG[rd], w >> 20, src), None, None
    if op == 0x0F:
        return "fence", None, None
    return ".word 0x%08x" % w, None, None
