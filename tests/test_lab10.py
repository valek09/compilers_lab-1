import unittest
from pathlib import Path

import compiler
import interpreter
import machine
import program
from source_parser import parse_machine, parse_source, parse_values
from values import format_value, reference_error


class FunctionTests(unittest.TestCase):
    def check(self, source, expected, inputs=""):
        ast = parse_source(source)
        for run in (interpreter.run, program.run):
            with self.subTest(run=run.__module__):
                result = run(ast, parse_values(inputs), strict_variables=True)
                self.assertEqual(", ".join(map(format_value, result)), expected)

    def test_nested_recursive_functions_and_patterns(self):
        source = Path(__file__).resolve().parents[1] / "examples/lab10_functions.l0"
        self.check(source.read_text(encoding="utf-8"), "{4, 3, 2, 1}", "{1,2}, {3,4}")

    def test_dynamic_scope_and_shadowing(self):
        self.check("""
            { fun change() { x += 1; return x; }
              var x;
              { var x = 20; write(change()); write(x); }
              write(x);
            }
        """, "21, 21, 0")

    def test_argument_order_and_shared_io(self):
        self.check("""
            { fun next() { var x; read(x); write(x); return x; }
              fun combine(a, b) { return a * 10 + b; }
              write(100 + combine(next(), next()));
            }
        """, "1, 2, 112", "1, 2")

    def test_return_slot_and_discarded_result(self):
        self.check("""
            { fun g() { return 7; }
              fun f() { return 1; g(); write(2); return 3; }
              fun bare() { return; }
              write(f()); write(bare());
            }
        """, "2, 3, 0")

    def test_reference_initializer_order(self):
        self.check("{ var a = 1, b = a; write(a); write(b); }", "1, 0")

    def test_runtime_errors(self):
        cases = [
            ('{ { var y = 30; skip; } write(y); }', 'ERROR: variable "y" is undefined'),
            ('{ x = 1; }', 'ERROR: variable "x" is undefined'),
            ('{ fun f(x) { return x; } f(); }',
             'ERROR: function "f" is called with 0 arguments while expecting 1'),
            ('{ var x; x(); }', 'ERROR: non-functional value 0 is called'),
        ]
        for source, expected in cases:
            for run in (interpreter.run, program.run):
                with self.subTest(source=source, run=run.__module__):
                    with self.assertRaises(RuntimeError) as error:
                        run(parse_source(source), strict_variables=True)
                    self.assertEqual(reference_error(error.exception), expected)

    def test_function_code_verifier_and_text_round_trip(self):
        ast = parse_source("{ fun f(x) { return x + 1; } write(f(4)); }")
        code = compiler.compile_program(ast, strict_variables=True)
        decoded = parse_machine(machine.listing(code))
        self.assertEqual(decoded, code)
        self.assertEqual(machine.run(decoded), [5])
        malformed = parse_machine("DEF f F () JMP End LABEL F CONST 1 RET LABEL End")
        with self.assertRaisesRegex(ValueError, "RET"):
            machine.verify(malformed)
