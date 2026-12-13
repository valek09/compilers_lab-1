"""Лабораторная №12: компиляция инструкций SM в ассемблер x86-64."""

import argparse
import json
from pathlib import Path
import sys

from compiler import compile_program
from source_parser import parse_machine, parse_source
from x86 import emit_assembly


def main(description=__doc__):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("source", help="путь к программе; '-' — stdin")
    parser.add_argument("--input-format", choices=("source", "sm-json", "sm-text"),
                        default="source", help="формат входной программы (по умолчанию L0)")
    parser.add_argument("-o", "--output", default="-", help="путь к файлу .s; '-' — stdout")
    args = parser.parse_args()

    try:
        text = sys.stdin.read() if args.source == "-" else Path(args.source).read_text(encoding="utf-8")
        if args.input_format == "source":
            code = compile_program(parse_source(text))
        elif args.input_format == "sm-json":
            code = json.loads(text)
        else:
            code = parse_machine(text)
        assembly = emit_assembly(code)
        if args.output == "-":
            sys.stdout.write(assembly)
        else:
            Path(args.output).write_text(assembly, encoding="utf-8")
    except (OSError, SyntaxError, ValueError, RuntimeError) as error:
        print(f"Ошибка компиляции: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
