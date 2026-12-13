"""Генерация ассемблера GNU as для целочисленной SM (Linux x86-64)."""

from machine import decode_program, location
from verifier import stack_levels


ARITHMETIC = {"+": "add", "-": "sub", "*": "imul"}
COMPARISONS = {"==": "e", "!=": "ne", "<": "l", "<=": "le", ">": "g", ">=": "ge"}
BINOPS = {*ARITHMETIC, *COMPARISONS, "/", "%", "&&", "!!"}
JUMPS = {"JMP", "JZ", "JNZ"}
SUPPORTED = {*JUMPS, "BEGIN", "CALL", "CONST", "LD", "ST", "BINOP", "READ", "WRITE", "DROP", "DUP", "END"}
INT_MIN = -(1 << 63)
INT_MAX = (1 << 63) - 1


def _address(offset):
    return f"[rbp - {offset}]"


def _binary(operator, left, right, pc):
    if operator == "%":
        code = [f"mov rax, {left}", f"mov rcx, {right}", "test rcx, rcx", "jz .Lerror",
                "xor edx, edx", "cmp rcx, -1", f"je .Lremainder_{pc}",
                "cqo", "idiv rcx", f".Lremainder_{pc}:", "mov rax, rdx"]
    elif operator == "/":
        code = [f"mov rax, {left}", f"mov rcx, {right}", "test rcx, rcx", "jz .Lerror",
                "cmp rcx, -1", f"jne .Ldivide_{pc}", f"mov rdx, {INT_MIN}",
                "cmp rax, rdx", "je .Lerror", f".Ldivide_{pc}:", "cqo", "idiv rcx"]
    elif operator in ARITHMETIC:
        code = [f"mov rax, {left}", f"{ARITHMETIC[operator]} rax, {right}", "jo .Lerror"]
    elif operator in COMPARISONS:
        code = [f"mov rax, {left}", f"cmp rax, {right}",
                f"set{COMPARISONS[operator]} al", "movzx eax, al"]
    else:
        operation = "and" if operator == "&&" else "or"
        code = [f"cmp QWORD PTR {left}, 0", "setne al", f"cmp QWORD PTR {right}, 0",
                "setne cl", f"{operation} al, cl", "movzx eax, al"]
    return [*code, f"mov {left}, rax"]


def emit_assembly(program):
    """Преобразует JSON-совместимый список инструкций SM в текст ассемблера."""
    instructions, labels = decode_program(program)
    variables = {}
    for pc, (op, arg) in enumerate(instructions):
        if op not in SUPPORTED:
            raise ValueError(f"SM[{pc}]: x86-64 не поддерживает {op}")
        if op in ("LD", "ST"):
            kind, name = location(arg)
            if kind == "Glob":
                variables.setdefault(name, len(variables))
        if op == "BINOP" and arg not in BINOPS:
            raise ValueError(f"SM[{pc}]: x86-64 не поддерживает BINOP {arg!r}")
        if op == "CONST" and not INT_MIN <= arg <= INT_MAX:
            raise ValueError(f"SM[{pc}]: CONST вне диапазона знакового int64")

    levels = stack_levels(instructions, labels)
    depths = {}
    routine = None
    for pc, ((op, _), level) in enumerate(zip(instructions, levels)):
        if op == "BEGIN":
            routine = pc
        depths[routine] = max(depths.get(routine, 0), level or 0)
    targets = set(labels.values())
    output = [".intel_syntax noprefix", ".text", ".globl main", ".type main, @function", "main:"]

    def emit(*lines):
        output.extend(line if line.endswith(":") else "    " + line for line in lines)

    def slot(index):
        return _address(8 * (index + 1))

    def prologue(slots):
        emit("push rbp", "mov rbp, rsp")
        if slots:
            emit(f"sub rsp, {(slots * 8 + 15) // 16 * 16}")

    routine = None
    depth = depths.get(None, 0)
    prologue(depth)

    for pc, ((op, arg), after) in enumerate(zip(instructions, levels)):
        if pc in targets:
            emit(f".Lsm_{pc}:")
        if after is None:
            continue
        if op == "BEGIN":
            routine = pc
            depth = depths[pc]
            arity, locals_count = arg
            prologue(depth + arity + locals_count)
            # rdi points to argument zero in the caller's descending operand slots.
            for index in range(arity):
                emit(f"mov rax, [rdi - {8 * index}]", f"mov {slot(depth + index)}, rax")
            for index in range(locals_count):
                emit(f"mov QWORD PTR {slot(depth + arity + index)}, 0")
        elif op == "CALL":
            target = labels[arg]
            if instructions[target][1][0]:
                emit(f"lea rdi, {slot(after - 1)}")
            emit(f"call .Lsm_{target}", f"mov {slot(after - 1)}, rax")
        elif op == "CONST":
            emit(f"mov rax, {arg}", f"mov {slot(after - 1)}, rax")
        elif op in ("LD", "ST"):
            kind, index = location(arg)
            if kind == "Glob":
                number = variables[index]
                variable = f"[rip + .Lglobal_{number}]"
                flag = f"BYTE PTR [rip + .Linit_{number}]"
            else:
                variable = slot(depth + index + (arity if kind == "Loc" else 0))
            if op == "LD":
                if kind == "Glob":
                    emit(f"cmp {flag}, 0", "je .Lerror")
                emit(f"mov rax, {variable}", f"mov {slot(after - 1)}, rax")
            else:
                emit(f"mov rax, {slot(after)}", f"mov {variable}, rax")
                if kind == "Glob":
                    emit(f"mov {flag}, 1")
        elif op == "BINOP":
            emit(*_binary(arg, slot(after - 1), slot(after), pc))
        elif op == "DUP":
            emit(f"mov rax, {slot(after - 2)}", f"mov {slot(after - 1)}, rax")
        elif op == "READ":
            emit("lea rdi, [rip + .Linput]", f"lea rsi, {slot(after - 1)}",
                 "xor eax, eax", "call scanf@PLT", "cmp eax, 1", "jne .Lerror")
        elif op == "WRITE":
            emit("lea rdi, [rip + .Loutput]", f"mov rsi, {slot(after)}",
                 "xor eax, eax", "call printf@PLT")
        elif op == "JMP":
            emit(f"jmp .Lsm_{labels[arg]}")
        elif op in ("JZ", "JNZ"):
            jump = "je" if op == "JZ" else "jne"
            emit(f"cmp QWORD PTR {slot(after)}, 0", f"{jump} .Lsm_{labels[arg]}")
        elif op == "END":
            if routine is None:
                emit("jmp .Ldone")
            else:
                emit(f"mov rax, {slot(0)}", "leave", "ret")

    if len(instructions) in targets:
        emit(f".Lsm_{len(instructions)}:")
    emit(".Ldone:", "xor eax, eax", "leave", "ret",
         ".Lerror:", "mov edi, 1", "call exit@PLT")
    output.extend([".size main, .-main", ".section .rodata",
                   '.Linput: .asciz "%lld"', '.Loutput: .asciz "%lld\\n"',
                   '.section .note.GNU-stack,"",@progbits'])
    if variables:
        output.append(".bss")
        for number in variables.values():
            output.extend([".balign 8", f".Lglobal_{number}: .zero 8", f".Linit_{number}: .zero 1"])
    return "\n".join(output) + "\n"
