import ast
import re

from patterns import TYPES
from values import Sexp


TOKEN = re.compile(
    r'"(?:[^"]|"")*"|'
    r"''''|'(?:\\.|[^'\\])'|"
    r"[A-Za-z][A-Za-z_0-9']*|[0-9]+|->|==|!=|<=|>=|&&|!!|[+*/%<>=;:(),{}\[\].@#_|-]"
)
IDENT = re.compile(r"[a-z][a-zA-Z_0-9']*\Z")
PRECEDENCE = {"!!": 1, "&&": 2, "==": 3, "!=": 3, "<": 3, "<=": 3,
              ">": 3, ">=": 3, ":": 4, "+": 5, "-": 5, "*": 6, "/": 6, "%": 6}


def tokenize(source):
    result, position = [], 0
    while position < len(source):
        if source[position].isspace():
            position += 1
            continue
        if source.startswith("--", position):
            end = source.find("\n", position)
            position = len(source) if end == -1 else end + 1
            continue
        if source.startswith("(*", position):
            depth = 1
            position += 2
            while depth and position < len(source):
                if source.startswith("(*", position):
                    depth += 1
                    position += 2
                elif source.startswith("*)", position):
                    depth -= 1
                    position += 2
                else:
                    position += 1
            if depth:
                raise SyntaxError("Незакрытый комментарий")
            continue
        match = TOKEN.match(source, position)
        if match is None:
            raise SyntaxError(f"Недопустимый символ в позиции {position}: {source[position]!r}")
        result.append(match.group())
        position = match.end()
    return result + ["<EOF>"]


def sequence(statements):
    if not statements:
        raise SyntaxError("Блок должен содержать хотя бы один оператор")
    result = statements[-1]
    for statement in reversed(statements[:-1]):
        result = {"seq": {"left": statement, "right": result}}
    return result


class Parser:
    def __init__(self, source):
        self.tokens = tokenize(source)
        self.position = 0

    def peek(self):
        return self.tokens[self.position]

    def take(self):
        token = self.peek()
        if token == "<EOF>":
            raise SyntaxError("Неожиданный конец ввода")
        self.position += 1
        return token

    def accept(self, token):
        if self.peek() == token:
            self.position += 1
            return True
        return False

    def expect(self, token):
        if not self.accept(token):
            raise SyntaxError(f"Ожидалось {token!r}, получено {self.peek()!r}")

    def arguments(self, closing):
        args = []
        if not self.accept(closing):
            args.append(self.expression())
            while self.accept(","):
                args.append(self.expression())
            self.expect(closing)
        return args

    def pattern_arguments(self, closing):
        args = []
        if not self.accept(closing):
            args.append(self.pattern())
            while self.accept(","):
                args.append(self.pattern())
            self.expect(closing)
        return args

    def pattern(self):
        token = self.take()
        if token == "_":
            left = {"wildcard": []}
        elif token == "[":
            left = {"array": self.pattern_arguments("]")}
        elif token == "{":
            items = self.pattern_arguments("}")
            left = {"sexp": "nil", "args": []}
            for item in reversed(items):
                left = {"sexp": "cons", "args": [item, left]}
        elif token == "(":
            left = self.pattern()
            self.expect(")")
        elif token == "#":
            kind = self.take()
            if kind not in ("array", "int", "string", "sexp"):
                raise SyntaxError("Неизвестный тип образца")
            left = "#" + kind
        elif token.startswith('"'):
            left = token[1:-1].replace('""', '"')
            if left in TYPES:
                left = {"string": left}
        elif token.startswith("'"):
            try:
                char = "'" if token == "''''" else ast.literal_eval(token)
            except (SyntaxError, ValueError) as error:
                raise SyntaxError("Некорректный символьный образец") from error
            if len(char) != 1 or ord(char) > 255:
                raise SyntaxError("CHAR должен задавать один байт")
            left = ord(char)
        elif token.isdigit():
            left = int(token)
        elif token == "-" and self.peek().isdigit():
            left = -int(self.take())
        elif token[0].isupper() and token.isascii():
            left = {"sexp": token, "args": self.pattern_arguments(")") if self.accept("(") else []}
        elif IDENT.fullmatch(token):
            nested = self.pattern() if self.accept("@") else {"wildcard": []}
            left = {"bind": {"pattern": nested, "name": token}}
        else:
            raise SyntaxError(f"Ожидался образец, получено {token!r}")
        if self.accept(":"):
            return {"sexp": "cons", "args": [left, self.pattern()]}
        return left

    def expression(self, minimum=0):
        token = self.take()
        if token == "(":
            left = self.expression()
            self.expect(")")
        elif token == "[":
            left = {"array": self.arguments("]")}
        elif token == "{":
            items = self.arguments("}")
            left = {"sexp": "nil", "args": []}
            for item in reversed(items):
                left = {"sexp": "cons", "args": [item, left]}
        elif token.startswith('"'):
            left = {"string": token[1:-1].replace('""', '"')}
        elif token.startswith("'"):
            try:
                char = "'" if token == "''''" else ast.literal_eval(token)
            except (SyntaxError, ValueError) as error:
                raise SyntaxError("Некорректный символьный литерал") from error
            if len(char) != 1 or ord(char) > 255:
                raise SyntaxError("CHAR должен задавать один байт")
            left = {"const": ord(char)}
        elif token.isdigit():
            left = {"const": int(token)}
        elif token == "-" and self.peek().isdigit():
            left = {"const": -int(self.take())}
        elif token[0].isupper() and token.isascii():
            left = {"sexp": token, "args": self.arguments(")") if self.accept("(") else []}
        elif IDENT.fullmatch(token):
            if self.accept("("):
                left = {"call": {"fun": token, "args": self.arguments(")")}}
            else:
                left = {"var": token}
        else:
            raise SyntaxError(f"Ожидалось выражение, получено {token!r}")

        compared = False
        while True:
            if minimum <= 7 and self.accept("["):
                index = self.expression()
                self.expect("]")
                left = {"elem": left, "index": index}
            elif minimum <= 7 and self.accept("."):
                self.expect("length")
                left = {"length": left}
            elif self.peek() in PRECEDENCE and PRECEDENCE[self.peek()] >= minimum:
                if self.tokens[self.position + 1] == "=":
                    break
                op = self.take()
                priority = PRECEDENCE[op]
                if priority == 3:
                    if compared:
                        raise SyntaxError("Сравнения нельзя объединять в цепочку без скобок")
                    compared = True
                right = self.expression(priority if op == ":" else priority + 1)
                left = ({"sexp": "cons", "args": [left, right]} if op == ":" else
                        {"binop": op, "left": left, "right": right})
            else:
                return left

    def condition(self):
        self.expect("(")
        result = self.expression()
        self.expect(")")
        return result

    def branch(self):
        condition = self.condition()
        then = self.statement()
        otherwise = "skip"
        if self.accept("else"):
            otherwise = self.statement()
        elif self.accept("elif"):
            otherwise = self.branch()
        return {"if": {"cond": condition, "then": then, "else": otherwise}}

    def identifier(self):
        name = self.take()
        if not IDENT.fullmatch(name):
            raise SyntaxError(f"Ожидалось имя, получено {name!r}")
        return name

    def scope(self):
        self.expect("{")
        declarations, initializers = [], []
        while self.peek() in ("var", "fun"):
            if self.accept("var"):
                while True:
                    name = self.identifier()
                    declarations.append({"name": name, "spec": "var"})
                    if self.accept("="):
                        initializers.append({"assn": {"dst": name, "src": self.expression()}})
                    if not self.accept(","):
                        break
                self.expect(";")
            else:
                self.expect("fun")
                name = self.identifier()
                self.expect("(")
                args = []
                if not self.accept(")"):
                    args.append(self.identifier())
                    while self.accept(","):
                        args.append(self.identifier())
                    self.expect(")")
                declarations.append({"name": name, "spec": {
                    "fun": {"args": args, "body": self.scope()}
                }})
        body = []
        while not self.accept("}"):
            body.append(self.statement())
        if not body:
            raise SyntaxError("Блок должен содержать хотя бы один оператор")
        if not declarations:
            return sequence(body)
        return {"scope": {"decls": declarations, "body": sequence([*reversed(initializers), *body])}}

    def statement(self):
        if self.peek() == "{":
            return self.scope()
        if self.accept("if"):
            return self.branch()
        if self.accept("switch"):
            scrutinee = self.condition()
            self.expect("{")
            branches = []
            while True:
                self.expect("case")
                pattern = self.pattern()
                self.expect("->")
                body = []
                while self.peek() not in ("|", "}"):
                    body.append(self.statement())
                branches.append({"pattern": pattern, "branch": sequence(body)})
                if not self.accept("|"):
                    break
            self.expect("}")
            self.accept(";")
            return {"switch": {"scrutinee": scrutinee, "branches": branches}}
        if self.accept("while"):
            condition = self.condition()
            return {"while": {"cond": condition, "body": self.statement()}}
        if self.accept("do"):
            body = self.statement()
            self.expect("while")
            condition = self.condition()
            self.accept(";")
            return {"do": {"body": body, "cond": condition}}
        if self.accept("for"):
            self.expect("(")
            init = self.statement()
            condition = self.expression()
            self.expect(";")
            step = self.statement()
            self.expect(")")
            body = self.statement()
            return sequence([init, {"while": {"cond": condition, "body": sequence([body, step])}}])
        if self.accept("skip"):
            self.accept(";")
            return "skip"
        if self.accept("return"):
            if self.peek() in (";", "}", "|", "else", "elif", "<EOF>"):
                self.accept(";")
                return {"return": ""}
            value = self.expression()
            self.accept(";")
            return {"return": {"expr": value}}
        if self.peek() in ("read", "write"):
            name = self.take()
            self.expect("(")
            if name == "read":
                value = self.take()
                if not IDENT.fullmatch(value):
                    raise SyntaxError("read принимает имя переменной")
            else:
                value = self.expression()
            self.expect(")")
            self.accept(";")
            return {name: value}
        target = self.expression(7)
        if set(target) == {"call"}:
            self.accept(";")
            return target
        if set(target) not in ({"var"}, {"elem", "index"}):
            raise SyntaxError("Присваивание требует переменную или элемент")
        op = self.take() if self.peek() in PRECEDENCE else None
        self.expect("=")
        value = self.expression()
        self.accept(";")
        if op is not None:
            value = {"binop": op, "left": target, "right": value}
        if "var" in target:
            return {"assn": {"dst": target["var"], "src": value}}
        return {"set": {"dst": target["elem"], "idx": target["index"], "value": value}}


def parse_source(source):
    parser = Parser(source)
    if parser.peek() != "{":
        raise SyntaxError("Программа должна быть заключена в { ... }")
    result = parser.statement()
    parser.expect("<EOF>")
    return result


def parse_values(source):
    def literal(node):
        if "const" in node:
            return node["const"]
        if "string" in node:
            return bytearray(node["string"], "utf-8")
        if "array" in node:
            return [literal(item) for item in node["array"]]
        if "sexp" in node:
            return Sexp(node["sexp"], [literal(item) for item in node["args"]])
        raise ValueError("Во входе разрешены только литералы значений")

    parser = Parser(source)
    result = []
    while parser.peek() != "<EOF>":
        result.append(literal(parser.expression(7)))
        if parser.accept(",") and parser.peek() == "<EOF>":
            raise SyntaxError("После запятой ожидается значение")
    return result


def parse_machine(source):
    parser = Parser(source)
    code = []
    no_args = {"READ", "WRITE", "LENGTH", "ELEM", "SET", "DUP", "DROP", "MF",
               "SCOPE", "ENTER", "LEAVE", "UNBIND", "FAILMATCH", "SETRET", "RET"}
    names = {"LD", "ST", "LABEL", "JMP", "JZ", "JNZ", "VAR", "UPDATE"}

    def name():
        token = parser.take()
        if token != "_" and not re.fullmatch(r"[A-Za-z][A-Za-z_0-9']*", token):
            raise SyntaxError("Ожидалось имя переменной или метки")
        return token

    def integer():
        sign = -1 if parser.accept("-") else 1
        token = parser.take()
        if not token.isdigit():
            raise SyntaxError("Ожидался целочисленный операнд")
        return sign * int(token)

    def string():
        token = parser.take()
        if not token.startswith('"'):
            raise SyntaxError("Ожидалась строка в кавычках")
        return token[1:-1].replace('""', '"')

    while parser.peek() != "<EOF>":
        op = parser.take()
        if op in no_args:
            code.append(op)
        elif op in names:
            code.append({op: name()})
        elif op in ("CONST", "ARRAY", "CALL"):
            code.append({op: integer()})
        elif op == "PRECALL":
            code.append({op: [name(), integer()]})
        elif op == "DEF":
            function, label = name(), name()
            parser.expect("(")
            args = []
            if not parser.accept(")"):
                args.append(name())
                while parser.accept(","):
                    args.append(name())
                parser.expect(")")
            code.append({op: [function, label, args]})
        elif op == "STRING":
            code.append({op: string()})
        elif op == "PATT":
            if parser.accept("Tag"):
                test = [string(), integer()]
            else:
                parser.expect("#")
                test = "#" + parser.take()
                if test not in TYPES:
                    raise SyntaxError("Неизвестный тип PATT")
            code.append({op: test})
        elif op == "SEXP":
            tag = string()
            code.append({op: [tag, integer()]})
        elif op == "BINOP":
            operator = string() if parser.peek().startswith('"') else parser.take()
            if operator not in PRECEDENCE:
                raise SyntaxError("Неизвестный BINOP")
            code.append({op: operator})
        else:
            raise SyntaxError(f"Неизвестная инструкция: {op}")
    return code
