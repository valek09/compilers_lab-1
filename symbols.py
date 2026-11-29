"""Размещение переменных и анализ внешних ссылок до генерации кода SM."""

from dataclasses import dataclass, field
import json


@dataclass(eq=False)
class Variable:
    name: str
    owner: object
    address: object
    order: int
    captured: bool = False


@dataclass(eq=False)
class Function:
    name: str
    label: str
    body: object
    parameters: list = field(default_factory=list)
    local_count: int = 1  # Loc 0 — результат, изначально 0, как в №10.
    captures: set = field(default_factory=set)
    calls: set = field(default_factory=set)

    def capture_list(self):
        return sorted(self.captures, key=lambda variable: variable.order)


class Symbols:
    def __init__(self, ast, strict_variables):
        self.strict = strict_variables
        self.functions = []
        self.references = {}
        self.declarations = {}
        self.pattern_bindings = {}
        self.implicit = {}
        self.variable_count = 0
        self.statement(ast, {}, None)
        # Вызов внешней функции может потребовать окружение, даже если
        # вызывающее тело само не читает эти переменные. Неподвижная точка
        # нужна для взаимной рекурсии и цепочек вложенных вызовов.
        changed = True
        while changed:
            changed = False
            for function in self.functions:
                for callee in function.calls:
                    for variable in callee.captures:
                        if variable.owner not in (None, function) and variable not in function.captures:
                            function.captures.add(variable)
                            changed = True
        for function in self.functions:
            for variable in function.captures:
                variable.captured = True

    def variable(self, name, function, *, argument=None, implicit=False):
        order = self.variable_count
        self.variable_count += 1
        if implicit:
            address = name  # Совместимость с JSON-AST прежних лабораторных.
        elif function is None:
            address = {"Glob": f"G{order}_{name}"}
        elif argument is not None:
            address = {"Arg": argument}
        else:
            address = {"Loc": function.local_count}
            function.local_count += 1
        return Variable(name, function, address, order)

    def resolve(self, name, environment, function):
        symbol = environment.get(name)
        if symbol is None:
            if self.strict:
                raise RuntimeError(f"L0.State.Undefined_variable({json.dumps(name)})")
            if name not in self.implicit:
                self.implicit[name] = self.variable(name, None, implicit=True)
            symbol = self.implicit[name]
        if isinstance(symbol, Variable) and function is not None and symbol.owner not in (None, function):
            function.captures.add(symbol)
        return symbol

    def target(self, node, name, environment, function):
        symbol = self.resolve(name, environment, function)
        if isinstance(symbol, Function):
            raise RuntimeError(f'ERROR: "{name}" does not designate a variable')
        self.references[id(node)] = symbol

    def call(self, node, call, environment, function):
        symbol = self.resolve(call["fun"], environment, function)
        if not isinstance(symbol, Function):
            raise ValueError(f"{call['fun']}: CALL требует имя объявленной функции")
        if len(call["args"]) != len(symbol.parameters):
            raise RuntimeError(f'ERROR: function "{symbol.name}" is called with {len(call["args"])} '
                               f"arguments while expecting {len(symbol.parameters)}")
        self.references[id(node)] = symbol
        if function is not None:
            function.calls.add(symbol)
        for argument in call["args"]:
            self.expression(argument, environment, function)

    def expression(self, node, environment, function):
        if not isinstance(node, dict):
            raise ValueError("Выражение должно быть JSON-объектом")
        if "var" in node:
            symbol = self.resolve(node["var"], environment, function)
            if isinstance(symbol, Function):
                raise ValueError("CALL f — прямой вызов; значения-замыкания требуют отдельного представления")
            self.references[id(node)] = symbol
        elif "call" in node:
            self.call(node, node["call"], environment, function)
        elif "binop" in node:
            self.expression(node["left"], environment, function)
            self.expression(node["right"], environment, function)
        elif "elem" in node:
            self.expression(node["elem"], environment, function)
            self.expression(node["index"], environment, function)
        elif "length" in node:
            self.expression(node["length"], environment, function)
        elif "array" in node or "args" in node:
            children = node.get("array", node.get("args", []))
            if not isinstance(children, list):
                raise ValueError("Элементы массива или конструктора должны быть списком")
            for child in children:
                self.expression(child, environment, function)

    @staticmethod
    def names(pattern):
        if not isinstance(pattern, dict):
            return []
        if "bind" in pattern:
            return [*Symbols.names(pattern["bind"]["pattern"]), pattern["bind"]["name"]]
        return [name for child in pattern.get("array", pattern.get("args", []))
                for name in Symbols.names(child)]

    def statement(self, node, environment, function):
        if node == "skip":
            return
        if not isinstance(node, dict) or len(node) != 1:
            raise ValueError("Оператор должен содержать ровно один ключ")
        op, value = next(iter(node.items()))
        if op == "seq":
            self.statement(value["left"], environment, function)
            self.statement(value["right"], environment, function)
        elif op == "scope":
            local = environment.copy()
            declarations = []
            bodies = []
            for declaration in value["decls"]:
                name, spec = declaration["name"], declaration["spec"]
                if spec == "var":
                    symbol = self.variable(name, function)
                    declarations.append(symbol)
                else:
                    spec = spec["fun"]
                    symbol = Function(name, f"F{len(self.functions)}", spec["body"])
                    self.functions.append(symbol)
                    if len(set(spec["args"])) != len(spec["args"]):
                        raise ValueError(f"Повторные параметры функции {name}")
                    symbol.parameters = [self.variable(arg, symbol, argument=index)
                                         for index, arg in enumerate(spec["args"])]
                    bodies.append(symbol)
                local[name] = symbol
            self.declarations[id(node)] = declarations
            for body in bodies:
                arguments = {parameter.name: parameter for parameter in body.parameters}
                self.statement(body.body, {**local, **arguments}, body)
            self.statement(value["body"], local, function)
        elif op in ("assn", "read"):
            self.target(node, value["dst"] if op == "assn" else value, environment, function)
            if op == "assn":
                self.expression(value["src"], environment, function)
        elif op == "write":
            self.expression(value, environment, function)
        elif op == "set":
            for key in ("dst", "idx", "value"):
                self.expression(value[key], environment, function)
        elif op == "call":
            self.call(node, value, environment, function)
        elif op == "return":
            if value != "":
                if function is None:
                    raise RuntimeError('L0.State.Undefined_variable("_ret_")')
                self.expression(value["expr"], environment, function)
        elif op == "if":
            self.expression(value["cond"], environment, function)
            self.statement(value["then"], environment, function)
            self.statement(value["else"], environment, function)
        elif op in ("while", "do"):
            self.expression(value["cond"], environment, function)
            self.statement(value["body"], environment, function)
        elif op == "switch":
            self.expression(value["scrutinee"], environment, function)
            for branch in value["branches"]:
                bindings = {name: self.variable(name, function) for name in dict.fromkeys(self.names(branch["pattern"]))}
                self.pattern_bindings[id(branch)] = bindings
                self.statement(branch["branch"], {**environment, **bindings}, function)
