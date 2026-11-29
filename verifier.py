"""Статический обход достижимых команд SM. Адрес LABEL совпадает с адресом следующей команды."""

# Сколько операндов команда снимает и сколько кладёт.
EFFECTS = {
    "READ": (0, 1), "CONST": (0, 1), "STRING": (0, 1), "LD": (0, 1),
    "WRITE": (1, 0), "ST": (1, 0), "DROP": (1, 0), "DUP": (1, 2),
    "PATT": (1, 1), "LENGTH": (1, 1), "ELEM": (2, 1), "BINOP": (2, 1),
    "SET": (3, 0), "JMP": (0, 0), "JZ": (1, 0), "JNZ": (1, 0),
    "SCOPE": (0, 0), "ENTER": (0, 0), "LEAVE": (0, 0), "MF": (1, 0),
    "MATCH": (1, 0), "UNBIND": (0, 0), "FAILMATCH": (1, 0),
    "BEGIN": (0, 0), "END": (1, 0),
}


def stack_levels(instructions, labels):
    """Уровень ПОСЛЕ каждой команды; None означает недостижимую команду."""
    levels = [None] * len(instructions)
    # BEGIN задаёт начало тела функции. CALL проверяется по сигнатуре,
    # поэтому рекурсия не разворачивается в бесконечный статический стек.
    owners, owner = [], None
    for pc, (op, _) in enumerate(instructions):
        if op == "BEGIN":
            owner = pc
        owners.append(owner)
    # По одному числу на телескоп: сколько в нём открытых локальных областей.
    entry = (0, (0,))
    incoming = {}
    pending = []

    def visit(routine, target, height, scopes):
        if target == len(instructions):
            if routine is not None:
                raise ValueError("Конец функции без END")
        elif owners[target] != routine:
            raise ValueError(f"SM[{target}]: вход в функцию без CALL или выход без END")
        key = (routine, target)
        state = (height, scopes)
        if key not in incoming:
            incoming[key] = state
            pending.append(key)
        elif incoming[key] != state:
            raise ValueError(f"SM[{target}]: пути приходят с разными уровнями стека или областей")

    visit(None, 0, *entry)
    for address, (op, _) in enumerate(instructions):
        if op == "BEGIN":
            visit(address, address, *entry)
    while pending:
        routine, pc = pending.pop()
        height, scopes = incoming[routine, pc]
        if pc == len(instructions):
            if (height, scopes) != entry:
                raise ValueError(f"Конец программы: уровень {height}, области {scopes}, ожидалось {entry}")
            continue
        op, arg = instructions[pc]
        if op == "END" and routine is None:
            if (height, scopes) != entry:
                raise ValueError(f"SM[{pc}] END: основная программа должна завершиться с пустым стеком и без открытых областей")
            levels[pc] = 0
            continue
        if op == "BEGIN" and (pc != routine or (height, scopes) != entry):
            raise ValueError(f"SM[{pc}] BEGIN: повторный вход в кадр")
        if op in ("LD", "ST") and isinstance(arg, dict):
            kind, index = next(iter(arg.items()))
            if kind in ("Loc", "Arg"):
                if routine is None:
                    raise ValueError(f"SM[{pc}]: {kind} вне функции")
                arity, locals_count = instructions[routine][1]
                if index >= (arity if kind == "Arg" else locals_count):
                    raise ValueError(f"SM[{pc}]: {kind} {index} вне кадра BEGIN")
        if op == "ARRAY":
            take, put = arg, 1
        elif op == "SEXP":
            take, put = arg[1], 1
        elif op == "CALL":
            address = labels[arg]
            take, put = instructions[address][1][0], 1
            visit(address, address, *entry)
        else:
            take, put = EFFECTS[op]
        if height < take:
            raise ValueError(f"SM[{pc}] {op}: требуется {take} значений, на стеке {height}")
        height += put - take
        levels[pc] = height
        if op == "END":
            if height != 0:
                raise ValueError(f"SM[{pc}] END: функция должна оставить ровно один результат")
            continue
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
            if labels[arg[1]] < len(instructions) and instructions[labels[arg[1]]][0] == "BEGIN":
                raise ValueError(f"SM[{pc}]: переход на BEGIN без CALL")
            visit(routine, labels[arg[1]], height, scopes)
            scopes = scopes[:-1] + (scopes[-1] + 1,)
        if op in ("JMP", "JZ", "JNZ"):
            if labels[arg] < len(instructions) and instructions[labels[arg]][0] == "BEGIN":
                raise ValueError(f"SM[{pc}]: переход на BEGIN без CALL")
            visit(routine, labels[arg], height, scopes)
        if op != "JMP":
            visit(routine, pc + 1, height, scopes)
    return levels
