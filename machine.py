import argparse
import json
import sys

import values as runtime
import patterns
from source_parser import parse_machine, parse_values
from verifier import stack_levels


ARGUMENT_INSTRUCTIONS = {"LD", "ST", "CONST", "BINOP", "LABEL", "JMP", "JZ", "JNZ",
                         "ARRAY", "STRING", "SEXP", "MATCH", "PATT",
                         "VAR", "DEF", "UPDATE", "PRECALL", "CALL"}
NO_ARGUMENT_INSTRUCTIONS = {"READ", "WRITE", "LENGTH", "ELEM", "SET", "UNBIND", "FAILMATCH",
                            "DUP", "DROP", "SCOPE", "ENTER", "LEAVE", "MF", "SETRET", "RET"}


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
            if opcode in ("CONST", "ARRAY", "CALL") and type(operand) is not int:
                raise ValueError(f"Операнд {opcode} должен быть целым числом")
            if opcode in ("ARRAY", "CALL") and operand < 0:
                raise ValueError(f"Операнд {opcode} не может быть отрицательным")
            if opcode == "PATT" and isinstance(operand, str):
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
            elif opcode == "DEF":
                if (not isinstance(operand, list) or len(operand) != 3
                        or not all(isinstance(item, str) for item in operand[:2])
                        or not isinstance(operand[2], list)
                        or not all(isinstance(arg, str) for arg in operand[2])):
                    raise ValueError("DEF требует [имя, метка, параметры]")
            elif opcode == "PRECALL":
                if (not isinstance(operand, list) or len(operand) != 2
                        or not isinstance(operand[0], str) or type(operand[1]) is not int
                        or operand[1] < 0):
                    raise ValueError("PRECALL требует [имя, число аргументов]")
            elif opcode not in ("CONST", "ARRAY", "CALL") and not isinstance(operand, str):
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
        target = operand[1] if opcode in ("MATCH", "DEF") else operand
        if opcode in {"JMP", "JZ", "JNZ", "MATCH", "DEF"} and target not in labels:
            raise ValueError(f"Неизвестная метка: {target}")
        if opcode == "DEF" and labels[target] == len(instructions):
            raise ValueError(f"Пустое тело функции: {target}")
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
        elif op == "DEF":
            name, label, parameters = arg
            command += f" {name} {label} (" + ", ".join(parameters) + ")"
        elif op == "PRECALL":
            command += f" {arg[0]} {arg[1]}"
        elif arg is not None:
            command += " " + str(arg)
        level = next(levels)
        lines.append(f"  {command:<30} -- {level if level is not None else 'недостижимо'}")
    return "\n".join(lines)


def run(program, values=(), *, stats=None):

    if stats is not None:
        stats["steps"] = 0
    instructions, labels = decode_program(program)
    frames, suspended = [{}], []
    stack, output = [], []
    calls = []
    base, result = 0, 0
    input_values, input_position, pc = runtime.normalize_inputs(values), 0, 0

    def pop():
        if len(stack) == base:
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
            stack.append(runtime.load(frames, operand))
        elif opcode in ("ST", "UPDATE"):
            runtime.store(frames, operand, pop(), required=opcode == "UPDATE")
        elif opcode == "VAR":
            frames[-1][operand] = 0
        elif opcode == "DEF":
            name, label, parameters = operand
            function = runtime.Function(tuple(parameters), labels[label])
            frames[-1][name] = runtime.FunctionDeclaration(function)
        elif opcode == "PRECALL":
            name, arity = operand
            stack.append(runtime.prepare_call(frames, name, arity))
        elif opcode == "CALL":
            args = pop_many(operand)
            function = pop()
            if not isinstance(function, runtime.Function) or len(function.args) != operand:
                raise RuntimeError("CALL: требуется функция подходящей арности")
            calls.append((pc, frames, suspended, base, result))
            frames = [*frames, dict(zip(function.args, args))]
            suspended = []
            pc, base, result = function.body, len(stack), 0
        elif opcode == "SETRET":
            value = pop()
            if not calls:
                raise RuntimeError('L0.State.Undefined_variable("_ret_")')
            result = value
        elif opcode == "RET":
            if not calls or len(stack) != base or suspended or len(frames) != len(calls[-1][1]) + 1:
                raise RuntimeError("RET: несбалансированный возврат из функции")
            value = result
            pc, frames, suspended, base, result = calls.pop()
            stack.append(value)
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
            base_frames = len(calls[-1][1]) + 1 if calls and not suspended else 1
            if len(frames) <= base_frames:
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
    if calls:
        raise RuntimeError("Функция завершилась без RET")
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
