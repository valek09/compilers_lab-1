import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest

from compiler import compile_program
from machine import run
from source_parser import parse_machine, parse_source
from x86 import emit_assembly, INT_MIN


ROOT = Path(__file__).resolve().parents[1]
CC = shutil.which("cc")


def compile_source(source):
    return compile_program(parse_source(source), strict_variables=True)


class BackendValidationTests(unittest.TestCase):
    def test_refuses_unsupported_instructions_and_unverified_stacks(self):
        for code, error in (
            (parse_machine('END STRING "text" DROP'), "не поддерживает STRING"),
            (parse_machine("LD Loc 0 DROP"), "Loc вне функции"),
            (parse_machine("CONST 1 CONST 2 BINOP : DROP"), "не поддерживает BINOP"),
            ([{"CONST": 1 << 63}, "DROP"], "вне диапазона"),
            (parse_machine("BINOP +"), "требуется 2"),
            (parse_machine("JMP missing"), "Неизвестная метка"),
        ):
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, error):
                emit_assembly(code)

    def test_cli_accepts_source_and_both_machine_formats(self):
        source = (ROOT / "examples/lab12_arithmetic.l0").read_text(encoding="utf-8")
        code = compile_source(source)
        legacy = "{ x = 3; write(x) }"
        for text, args, expected in (
            (source, [], code),
            (legacy, [], compile_program(parse_source(legacy))),
            (json.dumps(code), ["--input-format", "sm-json"], code),
            ("CONST 42 WRITE", ["--input-format", "sm-text"], parse_machine("CONST 42 WRITE")),
        ):
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, str(ROOT / "lab12.py"), "-", *args],
                                        input=text, capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, emit_assembly(expected))


@unittest.skipUnless(CC and sys.platform == "linux" and platform.machine() == "x86_64",
                     "нужен cc на Linux x86-64")
class NativeTests(unittest.TestCase):
    def execute(self, code, input_text=""):
        with tempfile.TemporaryDirectory() as directory:
            assembly = Path(directory) / "program.s"
            executable = Path(directory) / "program"
            assembly.write_text(emit_assembly(code), encoding="utf-8")
            linked = subprocess.run([CC, str(assembly), "-o", str(executable)],
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(linked.returncode, 0, linked.stderr)
            return subprocess.run([str(executable)], input=input_text, capture_output=True,
                                  text=True, timeout=5)

    def check_vm(self, code, inputs=()):
        result = self.execute(code, " ".join(map(str, inputs)))
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual([int(line) for line in result.stdout.splitlines()], run(code, list(inputs)))
        return result.stdout

    def test_recursive_calls_with_numeric_input(self):
        source = (ROOT / "examples/lab13_calls.l0").read_text(encoding="utf-8")
        self.assertEqual(self.check_vm(compile_source(source), [-2, 5]), "-32\n")

    def test_calls_share_globals_and_isolate_parameters(self):
        source = """{
          var total = 0;
          fun add(x) { x += 1; total += x; return total; }
          fun twice() { return add(2) + add(3); }
          write(twice()); write(total)
        }"""
        self.assertEqual(self.check_vm(compile_source(source)), "10\n7\n")

    def test_assignment_example(self):
        source = (ROOT / "examples/lab12_arithmetic.l0").read_text(encoding="utf-8")
        self.assertEqual(self.check_vm(compile_source(source)), "42\n")
        self.assertEqual(self.check_vm(compile_source(source.replace("write(z)", ""))), "")
        self.assertEqual(self.check_vm(compile_program(parse_source("{ x = 3; write(x) }"))), "3\n")

    def test_control_flow_and_scoped_variables(self):
        code = compile_source('''{
          var x, total
          read(x)
          while (x > 0) { total += x; x -= 1 }
          if (total == 10) { var total = 100; write(total) } else write(0)
          do { total -= 1 } while (total > 8)
          if (x != 0) write(99)
          write(total)
        }''')
        self.assertEqual(self.check_vm(code, [4]), "100\n8\n")
        self.assertEqual(self.check_vm(code, [0]), "0\n-1\n")

    def test_integer_operators_and_operand_order(self):
        code = compile_source(f'''{{
          write(4 - 9); write(-7 / 3); write(-7 % 3); write(7 % -3)
          write({INT_MIN} % -1); write(4294967296 * 2)
          write(-2 < 1); write(2 <= 1); write(2 > 2); write(-1 >= -1)
          write(3 == 3); write(3 != 3); write(-2 && 1); write(0 && 2); write(0 !! -1)
        }}''')
        self.check_vm(code)

    def test_live_operands_across_native_calls_and_end_label(self):
        code = parse_machine('''CONST 20 DUP WRITE READ BINOP - ST x
            LD Glob x WRITE JMP stop CONST 9 WRITE LABEL stop''')
        self.assertEqual(self.check_vm(code, [3]), "20\n17\n")

    def test_native_failures_return_nonzero(self):
        for source in ("READ DROP", "LD x DROP", "CONST 7 CONST 0 BINOP / DROP",
                       f"CONST {INT_MIN} CONST -1 BINOP / DROP",
                       f"CONST {INT_MIN} CONST 1 BINOP - DROP"):
            with self.subTest(source=source):
                self.assertEqual(self.execute(parse_machine(source)).returncode, 1)


if __name__ == "__main__":
    unittest.main()
