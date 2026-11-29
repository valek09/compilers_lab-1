import argparse
import json
import sys

import values as runtime
import patterns
from source_parser import parse_machine, parse_values
from verifier import stack_levels


ARGUMENT_INSTRUCTIONS = {"LD", "ST", "CONST", "BINOP", "LABEL", "JMP", "JZ", "JNZ",
                         "ARRAY", "STRING", "SEXP", "MATCH", "PATT", "CALL", "BEGIN"}
NO_ARGUMENT_INSTRUCTIONS = {"READ", "WRITE", "LENGTH", "ELEM", "SET", "UNBIND", "FAILMATCH",
                            "DUP", "DROP", "SCOPE", "ENTER", "LEAVE", "MF", "END"}


def location(operand):
    """Старое имя переменной — сокращение Glob; явные адреса не ищутся по областям."""
    if isinstance(operand, str):
        return "Glob", operand
    if isinstance(operand, dict) and len(operand) == 1:
        kind, index = next(iter(operand.items()))
        if kind == "Glob" and isinstance(index, str):
            return kind, index
        if kind in ("Loc", "Arg") and type(index) is int and index >= 0:
            return kind, index
    raise ValueError("LD/ST требуют имя или адрес Glob имя / Loc индекс / Arg индекс")


def decode_program(program):
    if not isinstance(program, list):
        raise ValueError("Программа должна быть JSON-массивом")

    instructions = []
    labels = {}
    for position, item in enumerate(program):
        if isinstance(item, str):
            opcode, operand = item, None
        elif isinstance(item, dict) and len(item) == 1:
            opcode, operand = next(iter(item.items()))
        else:
            raise ValueError(f"Некорректная инструкция #{position}")
        if opcode in NO_ARGUMENT_INSTRUCTIONS:
            if operand is not None:
                raise ValueError(f"Инструкция {opcode} не принимает операнд")
        elif opcode in ARGUMENT_INSTRUCTIONS:
            if opcode in ("CONST", "ARRAY") and type(operand) is not int:
                raise ValueError(f"Операнд {opcode} должен быть целым числом")
            if opcode == "ARRAY" and operand < 0:
                raise ValueError("Размер ARRAY не может быть отрицательным")
            if opcode in ("LD", "ST"):
                location(operand)
            elif opcode == "BEGIN":
                if (not isinstance(operand, list) or len(operand) != 2
                        or type(operand[1]) is not int or operand[1] < 0
                        or type(operand[0]) is not int or operand[0] < 0):
                    raise ValueError("BEGIN требует [число аргументов, число локальных переменных]")
            elif opcode == "PATT" and isinstance(operand, str):
                if operand not in patterns.TYPES:
                    raise ValueError(f"Неизвестный тип PATT: {operand}")
            elif opcode in ("PATT", "SEXP"):
                if (not isinstance(operand, list) or len(operand) != 2
                        or not isinstance(operand[0], str) or type(operand[1]) is not int
                        or operand[1] < 0):
                    raise ValueError(f"{opcode} требует [строковый тег, неотрицательное число полей]")
            elif opcode == "MATCH":
                if (not isinstance(operand, list) or len(operand) != 2
                        or not isinstance(operand[1], str)):
                    raise ValueError("MATCH требует [образец, метка неуспеха]")
            elif opcode not in ("CONST", "ARRAY") and not isinstance(operand, str):
                raise ValueError(f"Операнд {opcode} должен быть строкой")
        else:
            raise ValueError(f"Неизвестная инструкция: {opcode}")
        if opcode == "LABEL":
            if operand in labels:
                raise ValueError(f"Повторная метка: {operand}")
            labels[operand] = len(instructions)
        else:
            instructions.append((opcode, operand))

    for opcode, operand in instructions:
        target = operand[1] if opcode == "MATCH" else operand
        if opcode in {"JMP", "JZ", "JNZ", "MATCH"} and target not in labels:
            raise ValueError(f"Неизвестная метка: {target}")
        if opcode == "CALL":
            target = operand
            if target not in labels:
                raise ValueError(f"Неизвестная метка: {target}")
            address = labels[target]
            if address == len(instructions) or instructions[address][0] != "BEGIN":
                raise ValueError(f"CALL {target}: метка должна указывать на BEGIN")
    return instructions, labels


def verify(program):
    return stack_levels(*decode_program(program))


def listing(program):
    """Текст с метками и уровнями после инструкций."""
    levels = iter(verify(program))
    lines = []
    for item in program:
        op, arg = (item, None) if isinstance(item, str) else next(iter(item.items()))
        if op == "LABEL":
            lines.append(f"LABEL {arg}")
            continue
        command = op
        if op == "STRING":
            command += ' "' + arg.replace('"', '""') + '"'
        elif op in ("PATT", "SEXP") and isinstance(arg, list):
            tag, arity = arg
            prefix = " Tag" if op == "PATT" else ""
            command += prefix + ' "' + tag.replace('"', '""') + f'" {arity}'
        elif op == "BEGIN":
            command += " " + " ".join(map(str, arg))
        elif op in ("LD", "ST") and isinstance(arg, dict):
            kind, index = location(arg)
            command += f" {kind} {index}"
        elif arg is not None:
            command += " " + str(arg)
        level = next(levels)
        lines.append(f"  {command:<30} -- {level if level is not None else 'недостижимо'}")
    return "\n".join(lines)


def run(program, values=(), *, stats=None):

    if stats is not None:
        stats["steps"] = 0
    instructions, labels = decode_program(program)
    globals_ = {}
    frames, suspended = [globals_], []
    control = []
    activation, base = None, 0
    stack, output = [], []
    input_values, input_position, pc = runtime.normalize_inputs(values), 0, 0

    def pop():
        if len(stack) <= base:
            raise RuntimeError("Stack_underflow")
        return stack.pop()

    def pop_many(count):
        if count > len(stack) - base:
            raise RuntimeError("Stack_underflow")
        if count == 0:
            return []
        result = stack[-count:]
        del stack[-count:]
        return result

    def slots(kind, index):
        if activation is None or activation[1] is None:
            raise RuntimeError(f"{kind} {index}: нет активного кадра BEGIN")
        cells = activation[0 if kind == "Arg" else 1]
        if index >= len(cells):
            raise RuntimeError(f"{kind} {index}: адрес вне кадра")
        return cells

    while pc < len(instructions):
        opcode, operand = instructions[pc]
        pc += 1
        if stats is not None:
            stats["steps"] += 1
        if opcode == "READ":
            if input_position >= len(input_values):
                raise RuntimeError("L0.Stmt.No_input")
            stack.append(input_values[input_position])
            input_position += 1
        elif opcode == "WRITE":
            output.append(pop())
        elif opcode == "LD":
            kind, index = location(operand)
            if kind != "Glob":
                value = slots(kind, index)[index]
                stack.append(value)
            else:
                search = reversed(frames) if isinstance(operand, str) else (globals_,)
                for frame in search:
                    if index in frame:
                        stack.append(frame[index])
                        break
                else:
                    raise RuntimeError(f"L0.State.Undefined_variable({json.dumps(index)})")
        elif opcode == "ST":
            kind, index = location(operand)
            if kind != "Glob":
                slots(kind, index)[index] = pop()
            else:
                frame = (next((f for f in reversed(frames) if index in f), frames[0])
                         if isinstance(operand, str) else globals_)
                frame[index] = pop()
        elif opcode == "CALL":
            control.append((pc, activation, base, frames, suspended))
            # CALL сохраняет продолжение; аргументы снимает следующий BEGIN.
            activation = [None, None]
            frames, suspended = [globals_], []
            pc = labels[operand]
        elif opcode == "BEGIN":
            if activation is None or activation[1] is not None:
                raise RuntimeError("BEGIN: вход в функцию без CALL")
            arguments = pop_many(operand[0])
            activation, base = [arguments, [0] * operand[1]], len(stack)
        elif opcode == "END":
            if not control:
                if stack or suspended or len(frames) != 1:
                    raise RuntimeError("END: основная программа должна завершиться с пустым стеком и без открытых областей")
                break
            if len(stack) != base + 1:
                raise RuntimeError("END: функция должна оставить ровно один результат")
            pc, activation, base, frames, suspended = control.pop()
        elif opcode == "CONST":
            stack.append(operand)
        elif opcode == "STRING":
            stack.append(bytearray(operand, "utf-8"))
        elif opcode == "ARRAY":
            stack.append(pop_many(operand))
        elif opcode == "SEXP":
            tag, count = operand
            stack.append(runtime.Sexp(tag, pop_many(count)))
        elif opcode == "LENGTH":
            stack.append(runtime.length(pop()))
        elif opcode == "ELEM":
            index, container = pop(), pop()
            stack.append(runtime.element(container, index))
        elif opcode == "SET":
            value, index, container = pop(), pop(), pop()
            runtime.set_element(container, index, value)
        elif opcode == "BINOP":
            right, left = pop(), pop()
            stack.append(runtime.binary(operand, left, right))
        elif opcode == "MATCH":
            pattern, failed = operand
            bindings = patterns.match(pattern, pop())
            if bindings is None:
                pc = labels[failed]
            else:
                frames.append(bindings)
        elif opcode == "DUP":
            value = pop()
            stack.extend((value, value))
        elif opcode == "DROP":
            pop()
        elif opcode == "PATT":
            stack.append(int(patterns.predicate(operand, pop())))
        elif opcode == "SCOPE":
            suspended.append(frames)
            frames = [{}]
        elif opcode == "ENTER":
            if not suspended or len(frames) != 1:
                raise RuntimeError("ENTER: нет подготовленной области")
            local = frames[0]
            frames = suspended.pop()
            frames.append(local)
        elif opcode in ("LEAVE", "UNBIND"):
            if len(frames) < 2:
                raise RuntimeError("Stack_underflow")
            frames.pop()
        elif opcode in ("MF", "FAILMATCH"):
            raise RuntimeError(f"match failure on {runtime.format_value(pop())}")
        elif opcode == "JMP":
            pc = labels[operand]
        elif opcode == "JZ":
            if runtime.number(pop()) == 0:
                pc = labels[operand]
        elif opcode == "JNZ":
            if runtime.number(pop()) != 0:
                pc = labels[operand]
    if control:
        raise RuntimeError("Конец функции без END")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("program", help="путь к JSON-программе; '-' — прочитать из stdin")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--input", nargs="*", type=int, metavar="N", default=[],
                        help="целые значения для READ")
    inputs.add_argument("--values", help="значения READ в синтаксисе языка")
    parser.add_argument("--text", action="store_true", help="читать текст команд вместо JSON")
    parser.add_argument("--verify", action="store_true", help="проверить код и вывести уровни без исполнения")
    parser.add_argument("--stats", action="store_true",
                        help="после успешного выполнения вывести число шагов в stderr")
    args = parser.parse_args()
    stats = {} if args.stats else None
    try:
        source = sys.stdin if args.program == "-" else open(args.program, encoding="utf-8")
        with source:
            program = parse_machine(source.read()) if args.text else json.load(source)
        if args.verify:
            print(listing(program))
            return 0
        inputs = parse_values(args.values) if args.values is not None else args.input
        result = run(program, inputs, stats=stats)
        rendered = "; ".join(map(runtime.format_value, result))
    except (OSError, ValueError, SyntaxError, RecursionError) as error:
        print(f"Ошибка входных данных: {error}", file=sys.stderr)
        return 2
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 1
    if result:
        print(rendered)
    if stats is not None:
        print(f"Шагов: {stats['steps']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
