from pathlib import Path
import unittest

import compiler
import interpreter
import machine
from source_parser import parse_machine, parse_source, parse_values
from values import Sexp, format_value


EXAMPLE = Path(__file__).resolve().parents[1] / "examples/lab9_switch.sil"


class VerificationTests(unittest.TestCase):
    def test_post_instruction_levels_from_board(self):
        code = parse_machine('READ ST x LD x CONST 2 BINOP "+" WRITE')
        self.assertEqual(machine.verify(code), [1, 0, 1, 2, 1, 0])

    def test_back_edges_unreachable_and_terminal(self):
        self.assertEqual(machine.verify(parse_machine(
            'JMP cond LABEL body READ WRITE LABEL cond READ JNZ body')), [0, 1, 0, 1, 0])
        self.assertEqual(machine.verify(parse_machine('LABEL L JMP L WRITE')), [0, None])
        self.assertEqual(machine.verify(parse_machine('CONST 5 MF DROP')), [1, 0, None])

    def test_unsafe_paths_rejected_without_input(self):
        for source in ['READ JZ L JMP end LABEL L DROP LABEL end',
                       'CONST 1 DUP JNZ L LABEL L DROP', 'LABEL L CONST 7 JMP L',
                       'CONST 0', 'CONST 7 BINOP +', 'ARRAY 1', 'SEXP "A" 1',
                       'ENTER', 'LEAVE', 'SCOPE', 'SCOPE ENTER',
                       'LABEL L SCOPE JMP L',
                       'READ JZ L SCOPE ENTER LABEL L READ WRITE']:
            with self.subTest(source=source), self.assertRaises(ValueError):
                machine.verify(parse_machine(source))

    def test_primitive_instructions_and_scopes(self):
        code = parse_machine('CONST 1 ST x CONST 2 DUP DROP SCOPE ST x ENTER '
                             'LD x WRITE LEAVE LD x WRITE')
        self.assertEqual(machine.verify(code)[-1], 0)
        self.assertEqual(machine.run(code), [2, 1])
        for test, value, expected in [('#int', 0, 1), ('#string', 's', 1),
                                      ('#array', [], 1), ('#sexp', [], 0),
                                      ('Tag "A" 0', Sexp("A", []), 1),
                                      ('Tag "A" 1', Sexp("A", []), 0)]:
            with self.subTest(test=test):
                code = parse_machine('READ PATT ' + test + ' WRITE')
                self.assertEqual(machine.verify(code), [1, 1, 0])
                self.assertEqual(machine.run(code, [value]), [expected])
        for operand in ['#unknown', ['Tag', -1], [1, 2], None]:
            with self.subTest(operand=operand), self.assertRaises(ValueError):
                machine.verify([{'PATT': operand}])


class SwitchTests(unittest.TestCase):
    def test_practice_example_and_each_depth_of_failure(self):
        ast = parse_source(EXAMPLE.read_text())
        code = compiler.compile_program(ast)
        ops = {next(iter(item)) if isinstance(item, dict) else item for item in code}
        self.assertTrue({'DUP', 'DROP', 'PATT', 'SCOPE', 'ENTER', 'LEAVE', 'MF'} <= ops)
        self.assertFalse({'MATCH', 'UNBIND', 'FAILMATCH'} & ops)
        self.assertEqual(parse_machine(machine.listing(code)), code)
        for value, expected in [([1, 2, [3, 4, [5, 7, [42], 9], 6]], [42]),
                                (2, [bytearray(b'two')])]:
            self.assertEqual(machine.run(code, [value]), expected)
        for value in [5, [], [1, 2, 3], [1, 2, [3, 4, [5, 7, [], 9], 6]],
                      [1, 2, [3, 4, [5, 7, [42], 8], 6]]]:
            with self.subTest(value=value), self.assertRaisesRegex(RuntimeError, 'match failure on'):
                machine.run(code, [value])

    def test_reverse_and_format_examples(self):
        examples = {
            "lab9_reverse.sil": [
                ("{}", "{}"), ("{1, 2, 3}", "{3, 2, 1}"),
            ],
            "lab9_format.sil": [
                ("42", '"[42]"'), ('"текст"', '"[текст]"'),
                ("[]", '"[array []]"'), ("Box", '"[sexp []]"'),
                ('[1, Pair("x", -2)]', '"[array [1, sexp [x, -2]]]"'),
            ],
        }
        for filename, cases in examples.items():
            ast = parse_source(EXAMPLE.with_name(filename).read_text())
            code = compiler.compile_program(ast)
            self.assertEqual(machine.verify(code)[-1], 0)
            for source, expected in cases:
                with self.subTest(example=filename, source=source):
                    inputs = parse_values(source)
                    for result in (interpreter.run(ast, inputs), machine.run(code, inputs)):
                        self.assertEqual(list(map(format_value, result)), [expected])

    def test_string_addition_preserves_bytes_and_original_strings(self):
        ast = parse_source('{ s="abc"; s[0]=255; a=s+(-2); b=12+s; s[0]=98; '
                           'write(a); write(b); write(s); }')
        expected = [bytearray([255]) + b"bc-2", bytearray(b"12") + bytes([255]) + b"bc",
                    bytearray(b"bbc")]
        self.assertEqual(interpreter.run(ast), expected)
        self.assertEqual(machine.run(compiler.compile_program(ast)), expected)

    def test_late_mismatch_retries_from_original_subject(self):
        source = '''{ x=99; switch (A([2,3])) {
            case A([x, 4]) -> write(0)
          | case A([2, x]) -> write(x)
          | case _ -> write(0) } write(x) }'''
        self.assertEqual(machine.run(compiler.compile_program(parse_source(source))), [3, 99])

    def test_nested_scopes_repeated_names_and_loop(self):
        source = '''{ subject=2; part1=7; x=9;
          while(subject) { switch(Box(subject, [0])) {
            case Box(x, [x]) -> switch(x) { case x -> write(part1); write(x); subject-=1 }
          } } write(x) }'''
        ast = parse_source(source)
        self.assertEqual(interpreter.run(ast), [7, 0, 7, 0, 9])
        self.assertEqual(machine.run(compiler.compile_program(ast)), interpreter.run(ast))

    def test_literal_named_like_a_type(self):
        ast = parse_source('{ read(v); switch(v) { case "#int" -> write(1) | case #int -> write(2) } }')
        for value, expected in [('#int', [1]), (3, [2])]:
            self.assertEqual(interpreter.run(ast, [value]), expected)
            self.assertEqual(machine.run(compiler.compile_program(ast), [value]), expected)


if __name__ == '__main__':
    unittest.main()
