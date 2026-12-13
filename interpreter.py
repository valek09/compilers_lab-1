import argparse
import json
import sys

import values as runtime
import patterns
from source_parser import parse_values


output = []

apply_binop = runtime.binary


class Interpreter:
    def __init__(self, values, strict_variables):
        self.frames = [{}]
        self.results = []
        self.input_values = runtime.normalize_inputs(values)
        self.input_position = 0
        self.output = []
        self.strict_variables = strict_variables

    def execute_in_frame(self, frame, body):
        self.frames.append(frame)
        try:
            self.execute(body)
        finally:
            self.frames.pop()

    def call(self, call):
        args = call["args"]
        function = runtime.prepare_call(self.frames, call["fun"], len(args))
        values = [self.eval_expr(arg) for arg in args]
        caller = self.frames
        self.frames = list(function.environment)
        self.results.append(0)
        try:
            self.execute_in_frame(dict(zip(function.args, values)), function.body)
            return self.results[-1]
        finally:
            self.results.pop()
            self.frames = caller

    def read_value(self):
        if self.input_position >= len(self.input_values):
            raise RuntimeError("L0.Stmt.No_input")
        value = self.input_values[self.input_position]
        self.input_position += 1
        return value

    def eval_expr(self, node):
        if node == {"read": None}:
            return self.read_value()
        if not isinstance(node, dict):
            raise ValueError("Выражение должно быть JSON-объектом")
        if set(node) == {"const"}:
            if type(node["const"]) is not int:
                raise ValueError("Константа должна быть целым числом")
            return node["const"]
        if set(node) == {"string"}:
            if not isinstance(node["string"], str):
                raise ValueError("Строковый литерал должен быть строкой")
            return bytearray(node["string"], "utf-8")
        if set(node) == {"array"}:
            if not isinstance(node["array"], list):
                raise ValueError("array должен содержать список выражений")
            return [self.eval_expr(item) for item in node["array"]]
        if set(node) == {"sexp", "args"}:
            if not isinstance(node["sexp"], str) or not isinstance(node["args"], list):
                raise ValueError("sexp требует строковый тег и список args")
            return runtime.Sexp(node["sexp"], [self.eval_expr(item) for item in node["args"]])
        if set(node) == {"length"}:
            return runtime.length(self.eval_expr(node["length"]))
        if set(node) == {"elem", "index"}:
            if self.strict_variables:
                return runtime.element(self.eval_expr(node["elem"]), self.eval_expr(node["index"]))
            index = self.eval_expr(node["index"])
            return runtime.element(self.eval_expr(node["elem"]), index)
        if set(node) == {"var"}:
            name = node["var"]
            if not isinstance(name, str):
                raise ValueError("Имя переменной должно быть строкой")
            return runtime.load(self.frames, name)
        if set(node) == {"call"}:
            return self.call(node["call"])
        if set(node) == {"binop", "left", "right"}:
            if self.strict_variables:
                left = self.eval_expr(node["left"])
                right = self.eval_expr(node["right"])
            else:
                right = self.eval_expr(node["right"])
                left = self.eval_expr(node["left"])
            return apply_binop(node["binop"], left, right)
        raise ValueError("Неизвестный узел выражения")


    def execute(self, node):
        if node == "skip":
            return
        if not isinstance(node, dict) or len(node) != 1:
            raise ValueError("Оператор должен содержать ровно один ключ")

        if "seq" in node:
            self.execute(node["seq"]["left"])
            self.execute(node["seq"]["right"])
        elif "assn" in node:
            assignment = node["assn"]
            if not isinstance(assignment["dst"], str):
                raise ValueError("Имя переменной должно быть строкой")
            runtime.store(self.frames, assignment["dst"], self.eval_expr(assignment["src"]),
                          required=self.strict_variables)
        elif "set" in node:
            assignment = node["set"]
            if self.strict_variables:
                container = self.eval_expr(assignment["dst"])
                index = self.eval_expr(assignment["idx"])
                value = self.eval_expr(assignment["value"])
            else:
                value = self.eval_expr(assignment["value"])
                index = self.eval_expr(assignment["idx"])
                container = self.eval_expr(assignment["dst"])
            runtime.set_element(container, index, value)
        elif "read" in node:
            if not isinstance(node["read"], str):
                raise ValueError("Имя переменной должно быть строкой")
            value = self.read_value()
            runtime.store(self.frames, node["read"], value, required=self.strict_variables)
        elif "write" in node:
            self.output.append(self.eval_expr(node["write"]))
        elif "scope" in node:
            scope = node["scope"]
            frame = {}
            for decl in scope["decls"]:
                spec = decl["spec"]
                if spec == "var":
                    value = 0
                else:
                    function = spec["fun"]
                    value = runtime.FunctionDeclaration(
                        runtime.Function(tuple(function["args"]), function["body"], (*self.frames, frame)))
                frame[decl["name"]] = value
            self.execute_in_frame(frame, scope["body"])
        elif "call" in node:
            self.call(node["call"])
        elif "return" in node:
            if node["return"] != "":
                result = self.eval_expr(node["return"]["expr"])
                if not self.results:
                    raise RuntimeError('L0.State.Undefined_variable("_ret_")')
                self.results[-1] = result
        elif "if" in node:
            branch = node["if"]
            if runtime.number(self.eval_expr(branch["cond"])) != 0:
                self.execute(branch["then"])
            else:
                self.execute(branch["else"])
        elif "switch" in node:
            switch = node["switch"]
            value = self.eval_expr(switch["scrutinee"])
            for branch in switch["branches"]:
                bindings = patterns.match(branch["pattern"], value)
                if bindings is None:
                    continue
                self.execute_in_frame(bindings, branch["branch"])
                return
            raise RuntimeError(f"match failure on {runtime.format_value(value)}")
        elif "while" in node:
            loop = node["while"]
            while runtime.number(self.eval_expr(loop["cond"])) != 0:
                self.execute(loop["body"])
        elif "do" in node:
            loop = node["do"]
            while True:
                self.execute(loop["body"])
                if runtime.number(self.eval_expr(loop["cond"])) == 0:
                    break
        else:
            raise ValueError("Неизвестный узел оператора")


def run(ast, values=(), *, strict_variables=False):
    global output
    output = []
    interpreter = Interpreter(values, strict_variables)
    output = interpreter.output
    interpreter.execute(ast)
    return interpreter.output.copy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ast", help="путь к JSON-AST; '-' — прочитать AST из stdin")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--input", nargs="*", type=int, metavar="N",
                        help="целые значения для read в порядке чтения")
    inputs.add_argument("--values", help="значения read: числа, строки, массивы, S-выражения")
    args = parser.parse_args()

    try:
        if args.ast == "-":
            ast = json.load(sys.stdin)
        else:
            with open(args.ast, encoding="utf-8") as source:
                ast = json.load(source)
        values = parse_values(args.values) if args.values is not None else args.input
        if values is None:
            values = []
            if args.ast != "-" and not sys.stdin.isatty():
                values = [int(token) for token in sys.stdin.read().split()]
    except (OSError, ValueError, SyntaxError, RecursionError) as error:
        print(f"Ошибка входных данных: {error}", file=sys.stderr)
        return 2

    exit_code = 0
    try:
        run(ast, values)
    except RecursionError:
        print("Ошибка AST: превышена допустимая глубина вложенности", file=sys.stderr)
        exit_code = 2
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        exit_code = 1
    except (ValueError, KeyError, TypeError) as error:
        print(f"Ошибка AST: {error}", file=sys.stderr)
        exit_code = 2
    if output:
        try:
            print("; ".join(map(runtime.format_value, output)))
        except (RuntimeError, ValueError) as error:
            print(str(error), file=sys.stderr)
            return 1
    return exit_code

if __name__ == "__main__":
    sys.exit(main())
