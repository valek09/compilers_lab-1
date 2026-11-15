"""Статический обход достижимых команд SM. Адрес LABEL совпадает с адресом следующей команды."""

# Сколько операндов команда снимает и сколько кладёт.
EFFECTS = {
    "READ": (0, 1), "CONST": (0, 1), "STRING": (0, 1), "LD": (0, 1),
    "WRITE": (1, 0), "ST": (1, 0), "DROP": (1, 0), "DUP": (1, 2),
    "PATT": (1, 1), "LENGTH": (1, 1), "ELEM": (2, 1), "BINOP": (2, 1),
    "SET": (3, 0), "JMP": (0, 0), "JZ": (1, 0), "JNZ": (1, 0),
    "SCOPE": (0, 0), "ENTER": (0, 0), "LEAVE": (0, 0), "MF": (1, 0),
    "MATCH": (1, 0), "UNBIND": (0, 0), "FAILMATCH": (1, 0),
}


def stack_levels(instructions, labels):
    """Уровень ПОСЛЕ каждой команды; None означает недостижимую команду."""
    levels = [None] * len(instructions)
    # По одному числу на телескоп: сколько в нём открытых локальных областей.
    entry = (0, (0,))
    incoming = {0: entry}
    pending = [0]

    def visit(target, height, scopes):
        state = (height, scopes)
        if target not in incoming:
            incoming[target] = state
            pending.append(target)
        elif incoming[target] != state:
            raise ValueError(f"SM[{target}]: пути приходят с разными уровнями стека или областей")

    while pending:
        pc = pending.pop()
        height, scopes = incoming[pc]
        if pc == len(instructions):
            if (height, scopes) != entry:
                raise ValueError(f"Конец программы: уровень {height}, области {scopes}, ожидалось {entry}")
            continue
        op, arg = instructions[pc]
        if op == "ARRAY":
            take, put = arg, 1
        elif op == "SEXP":
            take, put = arg[1], 1
        else:
            take, put = EFFECTS[op]
        if height < take:
            raise ValueError(f"SM[{pc}] {op}: требуется {take} значений, на стеке {height}")
        height += put - take
        levels[pc] = height
        if op in ("JMP", "JZ", "JNZ", "MATCH") and height:
            raise ValueError(f"SM[{pc}] {op}: после перехода уровень {height}, ожидался 0")
        if op in ("MF", "FAILMATCH"):
            continue
        if op == "SCOPE":
            scopes += (0,)
        elif op == "ENTER":
            if len(scopes) < 2 or scopes[-1] != 0:
                raise ValueError(f"SM[{pc}] ENTER: нет подготовленной области")
            scopes = scopes[:-2] + (scopes[-2] + 1,)
        elif op in ("LEAVE", "UNBIND"):
            if scopes[-1] == 0:
                raise ValueError(f"SM[{pc}] {op}: нет открытой области")
            scopes = scopes[:-1] + (scopes[-1] - 1,)
        if op == "MATCH":
            visit(labels[arg[1]], height, scopes)
            scopes = scopes[:-1] + (scopes[-1] + 1,)
        if op in ("JMP", "JZ", "JNZ"):
            visit(labels[arg], height, scopes)
        if op != "JMP":
            visit(pc + 1, height, scopes)
    return levels
