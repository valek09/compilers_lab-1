from pathlib import Path
import json
import subprocess
import sys
import unittest

import compiler
import interpreter
import machine
import program
from source_parser import parse_machine, parse_source, parse_values
from symbols import Symbols
from values import format_value


ROOT = Path(__file__).resolve().parents[1]
OLD_PROTOCOL = {"DEF", "VAR", "UPDATE", "PRECALL", "SETRET", "RET"}


class CompiledFramesTests(unittest.TestCase):
    def check(self, source, expected, inputs=""):
        ast = parse_source(source)
        code = compiler.compile_program(ast, strict_variables=True)
        self.assertEqual(parse_machine(machine.listing(code)), code)
        self.assertFalse(OLD_PROTOCOL & {item if isinstance(item, str) else next(iter(item))
                                        for item in code})
        for run in (interpreter.run, program.run):
            with self.subTest(run=run.__module__):
                result = run(ast, parse_values(inputs), strict_variables=True)
                self.assertEqual(list(map(format_value, result)), expected)
        return code

    def test_source_compiles_to_the_protocol_from_the_notes(self):
        code = self.check('''{ var g = 7;
            fun f(a) { var b = a + g; return b; }
            write(100 + f(2)); }''', ["109"])
        addresses = [arg for item in code if isinstance(item, dict)
                     for op, arg in item.items() if op in ("LD", "ST")]
        kinds = {next(iter(arg)) for arg in addresses if isinstance(arg, dict)}
        self.assertEqual(kinds, {"Arg", "Loc", "Glob"})
        self.assertTrue(any(isinstance(item, dict) and "BEGIN" in item for item in code))
        self.assertTrue(all(isinstance(item["CALL"], str) for item in code
                            if isinstance(item, dict) and "CALL" in item))

    def test_recursive_function_preserves_arguments_and_locals(self):
        self.check('''{ fun sum(n) { var saved = n, rest;
            if(n) { rest=sum(n-1); return saved+rest; } else return 0; }
            write(100 + sum(20)); }''', ["310"])

    def test_deep_recursion_uses_machine_control_stack(self):
        ast = parse_source('''{ fun down(n) {
            if(n) return down(n-1)+1; else return 0;
            } write(down(1500)); }''')
        self.assertEqual(program.run(ast, strict_variables=True), [1500])

    def test_captured_parameter_is_shared_by_siblings(self):
        self.check('''{ fun outer(x) {
            fun increment() { x+=1; return x; }
            fun get() { return x; }
            increment(); increment(); return get(); }
            write(outer(10)); write(outer(20)); }''', ["12", "22"])

    def test_transitive_external_function_dependencies(self):
        source = '''{ fun outer(x) {
            fun first() { x+=1; return x; }
            fun second() { return first(); }
            fun third() { return second(); }
            return third(); } write(outer(7)); }'''
        self.check(source, ["8"])
        symbols = Symbols(parse_source(source), True)
        third = next(function for function in symbols.functions if function.name == "third")
        self.assertEqual([variable.name for variable in third.capture_list()], ["x"])
        self.assertEqual({function.name for function in third.calls}, {"second"})

    def test_mutual_recursion_propagates_environment(self):
        self.check('''{ fun outer(x) {
            fun f(n) { if(n) return g(n-1); else return x; }
            fun g(n) { if(n) return f(n-1); else return x; }
            return g(7); } write(outer(9)); }''', ["9"])

    def test_recursive_owners_have_distinct_capture_cells(self):
        self.check('''{ fun outer(n) {
            fun dec() { n-=1; return n; }
            var result; dec(); if(n) result=outer(n); return n;
            } write(outer(3)); }''', ["2"])

    def test_grandparent_capture_and_shadowed_local(self):
        self.check('''{ fun outer(x) {
            fun middle() { fun inner() { x+=2; return x; } return inner(); }
            middle(); { var x=99; write(x); } return x;
            } write(outer(5)); }''', ["99", "7"])

    def test_captured_read_and_reference_arguments(self):
        self.check('''{ fun outer(a) { var x;
            fun fill() { read(x); a[0]=x; return x; }
            fill(); return a[0]+x; }
            var a=[0]; write(outer(a)); write(a[0]); }''', ["14", "7"], "7")

    def test_pattern_binding_can_be_captured(self):
        self.check('''{ fun outer(v) { switch(v) {
            case Box(x) -> { fun f() { x+=1; return x; } return f(); }
            | case _ -> return 0
            } } write(outer(Box(9))); }''', ["10"])

    def test_each_loop_entry_initializes_its_local_cells(self):
        self.check('''{ fun outer(n) { var sum;
            while(n) { var x=1; fun f() { x+=1; return x; }
              sum+=f(); n-=1; } return sum; } write(outer(3)); }''', ["6"])

    def test_result_slot_keeps_lab10_return_semantics(self):
        self.check('''{ fun nested() { return 99; }
            fun f() { return 1; nested(); write(2); return 3; }
            fun empty() { return; }
            write(f()); write(empty()); }''', ["2", "3", "0"])

    def test_names_resolve_at_declaration_not_call_site(self):
        self.check('''{ var x=1; fun f() { x+=1; return x; }
            { var x=20; write(f()); write(x); } write(x); }''', ["2", "20", "2"])

    def test_indirect_calls_and_function_values_are_not_direct_call_operands(self):
        for source in ('{ var x; x(); }', '{ fun f() { return 1; } write(f); }'):
            with self.subTest(source=source), self.assertRaises(ValueError):
                compiler.compile_program(parse_source(source), strict_variables=True)
        with self.assertRaisesRegex(RuntimeError, "non-functional value 0"):
            interpreter.run(parse_source('{ var x; x(); }'), strict_variables=True)

    def test_cli_compile_verify_and_run_use_the_same_backend(self):
        example = ROOT / "examples/lab11_frames.l0"
        for mode in ("run", "eval"):
            result = subprocess.run([sys.executable, str(ROOT / "lab11.py"), str(example),
                                     "--mode", mode], capture_output=True, text=True)
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (0, "120, 12, 22\n", ""))
        result = subprocess.run([sys.executable, str(ROOT / "lab11.py"), str(example),
                                 "--mode", "verify"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("BEGIN", result.stdout)
        self.assertNotIn("PRECALL", result.stdout)
        compiled = subprocess.run([sys.executable, str(ROOT / "lab11.py"), str(example),
                                   "--mode", "compile"], capture_output=True, text=True)
        self.assertEqual(compiled.returncode, 0, compiled.stderr)
        self.assertIsInstance(json.loads(compiled.stdout), list)
        executed = subprocess.run([sys.executable, str(ROOT / "machine.py"), "-"],
                                  input=compiled.stdout, capture_output=True, text=True)
        self.assertEqual((executed.returncode, executed.stdout, executed.stderr),
                         (0, "120; 12; 22\n", ""))


class MachineFramesTests(unittest.TestCase):
    def check(self, source, expected):
        code = parse_machine(source)
        machine.verify(code)
        self.assertEqual(parse_machine(machine.listing(code)), code)
        self.assertEqual(machine.run(code), expected)

    def test_argument_order_writes_and_zero_initialized_locals(self):
        self.check('''CONST 20 CONST 3 CALL f WRITE END
            LABEL f BEGIN 2 1 LD Loc 0 WRITE
            LD Arg 1 CONST 1 BINOP + ST Arg 1
            LD Arg 0 LD Arg 1 BINOP - END''', [0, 16])

    def test_caller_operands_and_scopes_survive_call(self):
        self.check('''CONST 1 ST x CONST 99 SCOPE ST x
            CONST 100 CALL get BINOP + WRITE ENTER
            LD x WRITE LEAVE LD x WRITE END
            LABEL get BEGIN 0 0 LD Glob x END''', [101, 99, 1])

    def test_main_end_halts_and_function_end_restores_continuation(self):
        self.check('''CALL f WRITE END LABEL f BEGIN 0 0
            CONST 9 SCOPE ST x ENTER LD x END''', [9])

    def test_relative_levels_and_uninvoked_body_verification(self):
        code = parse_machine('CONST 10 CONST 2 CALL id BINOP + WRITE END '
                             'LABEL id BEGIN 1 0 LD Arg 0 END')
        self.assertEqual(machine.verify(code), [1, 2, 2, 1, 0, 0, 0, 1, 0])
        with self.assertRaises(ValueError):
            machine.verify(parse_machine('END LABEL unused BEGIN 0 0 END'))

    def test_unsafe_paths_and_addresses_rejected(self):
        for source in (
            'CONST 1 END', 'SCOPE END', 'BEGIN 0 0 CONST 1 END', 'LD Loc 0 DROP',
            'CALL f DROP END LABEL f BEGIN 1 0 LD Arg 0 END',
            'CALL f DROP END LABEL f BEGIN 0 0 LD Arg 0 END',
            'CALL f DROP END LABEL f BEGIN 0 0 CONST 1 ST Loc 0 CONST 0 END',
            'CALL f DROP END LABEL f BEGIN 0 0 END',
            'CALL f DROP END LABEL f BEGIN 0 0 CONST 1 CONST 2 END',
            'CALL f DROP END LABEL f BEGIN 0 0 CONST 1',
            'CALL f DROP END LABEL f BEGIN 0 0 JMP f',
            'JMP body LABEL f BEGIN 0 0 LABEL body CONST 1 END',
        ):
            with self.subTest(source=source), self.assertRaises(ValueError):
                machine.verify(parse_machine(source))

    def test_bad_operands_and_old_call_protocol_rejected(self):
        for item in ({"BEGIN": [-1, 0]}, {"BEGIN": [0, True]}, {"CALL": 1},
                     {"LD": {"Loc": -1}}, {"ST": {"Arg": True}}, {"CALL": ["f", 1]}):
            with self.subTest(item=item), self.assertRaises(ValueError):
                machine.decode_program([item])
        for op in OLD_PROTOCOL:
            with self.subTest(op=op), self.assertRaises(ValueError):
                machine.decode_program([op])

    def test_runtime_also_guards_unverified_frames(self):
        for source, message in (
            ('BEGIN 0 0', 'без CALL'),
            ('CALL absent', 'Неизвестная метка'),
            ('CALL f LABEL f CONST 1 END', 'BEGIN'),
            ('CALL f LABEL f BEGIN 1 0 LD Arg 0 END', 'Stack_underflow'),
            ('CONST 99 CALL f LABEL f BEGIN 0 0 DROP END', 'Stack_underflow'),
            ('CALL f LABEL f BEGIN 0 0 LD Loc 0 END', 'вне кадра'),
            ('CALL f LABEL f BEGIN 0 0 CONST 1 CONST 2 END', 'ровно один'),
            ('CALL f LABEL f BEGIN 0 0 CONST 1', 'без END'),
        ):
            with self.subTest(source=source), self.assertRaisesRegex((RuntimeError, ValueError), message):
                machine.run(parse_machine(source))


if __name__ == "__main__":
    unittest.main()
