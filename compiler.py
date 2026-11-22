import argparse
import json
import sys

from machine import verify
from patterns import TYPES


class Compiler:
    def __init__(self, strict_variables=False):
        self.code = []
        self.label_number = 0
        self.functions = []
        self.assignment = "UPDATE" if strict_variables else "ST"

    def emit(self, opcode, operand=None):
        self.code.append(opcode if operand is None else {opcode: operand})

    def new_label(self, prefix="L"):
        label = f"{prefix}{self.label_number}"
        self.label_number += 1
        return label

    def call(self, call):
        args = call["args"]
        self.emit("PRECALL", [call["fun"], len(args)])
        for arg in args:
            self.expression(arg)
        self.emit("CALL", len(args))

    def scope(self, scope):
        self.emit("SCOPE")
        for declaration in scope["decls"]:
            name, spec = declaration["name"], declaration["spec"]
            if spec == "var":
                self.emit("VAR", name)
            else:
                function = spec["fun"]
                label = self.new_label("function")
                self.functions.append((label, function["body"]))
                self.emit("DEF", [name, label, function["args"]])
        self.emit("ENTER")
        self.statement(scope["body"])
        self.emit("LEAVE")

    def expression(self, node):
        if not isinstance(node, dict):
            raise ValueError("Выражение должно быть JSON-объектом")
        if set(node) == {"const"} and type(node["const"]) is int:
            self.emit("CONST", node["const"])
        elif set(node) == {"string"} and isinstance(node["string"], str):
            self.emit("STRING", node["string"])
        elif set(node) == {"array"} and isinstance(node["array"], list):
            for item in node["array"]:
                self.expression(item)
            self.emit("ARRAY", len(node["array"]))
        elif (set(node) == {"sexp", "args"} and isinstance(node["sexp"], str)
              and isinstance(node["args"], list)):
            for item in node["args"]:
                self.expression(item)
            self.emit("SEXP", [node["sexp"], len(node["args"])])
        elif set(node) == {"length"}:
            self.expression(node["length"])
            self.emit("LENGTH")
        elif set(node) == {"elem", "index"}:
            self.expression(node["elem"])
            self.expression(node["index"])
            self.emit("ELEM")
        elif set(node) == {"var"} and isinstance(node["var"], str):
            self.emit("LD", node["var"])
        elif set(node) == {"call"}:
            self.call(node["call"])
        elif set(node) == {"binop", "left", "right"} and isinstance(node["binop"], str):
            self.expression(node["left"])
            self.expression(node["right"])
            self.emit("BINOP", node["binop"])
        else:
            raise ValueError("Неизвестный узел выражения")

    def pattern(self, node, path, failed, bindings):
        """Проверяет вершину на пустом основании. Оба исхода оставляют уровень 0."""
        if isinstance(node, dict) and set(node) == {"bind"}:
            binding = node["bind"]
            if (not isinstance(binding, dict) or set(binding) != {"name", "pattern"}
                    or not isinstance(binding["name"], str)):
                raise ValueError("Некорректная привязка образца")
            self.pattern(binding["pattern"], path, failed, bindings)
            bindings[binding["name"]] = path
            return
        if node == {"wildcard": []}:
            self.emit("DROP")
            return
        if isinstance(node, str) and node in TYPES:
            self.emit("PATT", node)
            self.emit("JZ", failed)
            return

        # Корень уже сохранён. Вложенный кандидат переживает JZ в служебной
        # области; соседние элементы одной глубины используют одну ячейку.
        saved = "subject"
        if path:
            saved = f"part{len(path)}"
            self.emit("DUP")
            self.emit("ST", saved)

        if isinstance(node, dict) and set(node) == {"string"}:
            node = node["string"]
        if type(node) is int or isinstance(node, str):
            integer = type(node) is int
            self.emit("PATT", "#int" if integer else "#string")
            self.emit("JZ", failed)
            self.emit("LD", saved)
            self.emit("CONST" if integer else "STRING", node)
            self.emit("BINOP", "==")
            self.emit("JZ", failed)
            return
        if isinstance(node, dict) and set(node) == {"array"}:
            children = node["array"]
            if not isinstance(children, list):
                raise ValueError("Образец массива требует список элементов")
            self.emit("PATT", "#array")
            self.emit("JZ", failed)
            self.emit("LD", saved)
            self.emit("LENGTH")
            self.emit("CONST", len(children))
            self.emit("BINOP", "==")
        elif isinstance(node, dict) and set(node) == {"sexp", "args"}:
            children = node["args"]
            if not isinstance(children, list):
                raise ValueError("Образец S-выражения требует список полей")
            self.emit("PATT", [node["sexp"], len(children)])
        else:
            raise ValueError("Некорректный образец")
        self.emit("JZ", failed)
        for index, child in enumerate(children):
            self.emit("LD", saved)
            self.emit("CONST", index)
            self.emit("ELEM")
            self.pattern(child, path + (index,), failed, bindings)

    def switch(self, value):
        done = self.new_label("endMatch")
        self.expression(value["scrutinee"])
        self.emit("SCOPE")
        self.emit("ST", "subject")
        for branch in value["branches"]:
            failed = self.new_label("nextPattern")
            bindings = {}
            self.emit("LD", "subject")
            self.pattern(branch["pattern"], (), failed, bindings)

            for path in bindings.values():
                self.emit("LD", "subject")
                for index in path:
                    self.emit("CONST", index)
                    self.emit("ELEM")
            # Закрываем служебный телескоп до входа в тело: даже переменные
            # пользователя с именами subject и part1 должны видеть свою среду.
            self.emit("ENTER")
            self.emit("LEAVE")
            self.emit("SCOPE")
            for name in reversed(bindings):
                self.emit("ST", name)
            self.emit("ENTER")
            self.statement(branch["branch"])
            self.emit("LEAVE")
            self.emit("JMP", done)
            self.emit("LABEL", failed)
        self.emit("LD", "subject")
        self.emit("MF")
        self.emit("LABEL", done)

    def statement(self, node):
        if node == "skip":
            return
        if not isinstance(node, dict) or len(node) != 1:
            raise ValueError("Оператор должен содержать ровно один ключ")
        opcode, value = next(iter(node.items()))
        if opcode == "seq":
            self.statement(value["left"])
            self.statement(value["right"])
        elif opcode == "assn" and isinstance(value["dst"], str):
            self.expression(value["src"])
            self.emit(self.assignment, value["dst"])
        elif opcode == "read" and isinstance(value, str):
            self.emit("READ")
            self.emit(self.assignment, value)
        elif opcode == "set":
            self.expression(value["dst"])
            self.expression(value["idx"])
            self.expression(value["value"])
            self.emit("SET")
        elif opcode == "write":
            self.expression(value)
            self.emit("WRITE")
        elif opcode == "scope":
            self.scope(value)
        elif opcode == "call":
            self.call(value)
            self.emit("DROP")
        elif opcode == "return":
            if value != "":
                self.expression(value["expr"])
                self.emit("SETRET")
        elif opcode == "if":
            has_else = value["else"] != "skip"
            otherwise = self.new_label()
            done = self.new_label() if has_else else otherwise
            self.expression(value["cond"])
            self.emit("JZ", otherwise)
            self.statement(value["then"])
            if has_else:
                self.emit("JMP", done)
                self.emit("LABEL", otherwise)
                self.statement(value["else"])
            self.emit("LABEL", done)
        elif opcode == "switch":
            self.switch(value)
        elif opcode == "while":
            start, done = self.new_label(), self.new_label()
            self.emit("LABEL", start)
            self.expression(value["cond"])
            self.emit("JZ", done)
            self.statement(value["body"])
            self.emit("JMP", start)
            self.emit("LABEL", done)
        elif opcode == "do":
            start = self.new_label()
            self.emit("LABEL", start)
            self.statement(value["body"])
            self.expression(value["cond"])
            self.emit("JNZ", start)
        else:
            raise ValueError("Неизвестный узел оператора")


def compile_program(ast, *, strict_variables=False):
    compiler = Compiler(strict_variables)
    compiler.statement(ast)
    if compiler.functions:
        done = compiler.new_label("endProgram")
        compiler.emit("JMP", done)
        index = 0
        while index < len(compiler.functions):
            label, body = compiler.functions[index]
            index += 1
            compiler.emit("LABEL", label)
            compiler.statement(body)
            compiler.emit("RET")
        compiler.emit("LABEL", done)
    verify(compiler.code)
    return compiler.code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ast", help="путь к JSON-AST; '-' — прочитать из stdin")
    args = parser.parse_args()
    try:
        source = sys.stdin if args.ast == "-" else open(args.ast, encoding="utf-8")
        with source:
            ast = json.load(source)
        json.dump(compile_program(ast), sys.stdout, ensure_ascii=False, indent=2)
        print()
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"Ошибка входных данных: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
