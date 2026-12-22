"""Stands in for the converter inside the REAL conversion child (same start-up, cap check and result channel): what it
does is written in the input file. Run by ChildProcessConverter(child_module=...), never imported by the tests."""
import os
import sys
import time

from knowledge_assistant.infrastructure.parsing import conversion_child


def convert(path: str, extension: str) -> str:
    with open(path, encoding="utf-8") as handle:
        action, _, argument = handle.read().strip().partition(" ")
    if action == "hang":
        with open(path + ".pid", "w") as handle:
            handle.write(str(os.getpid()))
        time.sleep(60)
    if action == "allocate":
        return str(len(bytearray(int(argument) * 1024 * 1024)))
    if action == "crash":
        os._exit(7)
    if action == "print":
        os.write(1, b"noise from a C library\n")
        print("noise from Python")
        return "clean text\n"
    if action == "environment":
        return " ".join(sorted(os.environ))
    if action == "modules":
        return " ".join(sorted(sys.modules))
    raise AssertionError(action)


if __name__ == "__main__":
    sys.exit(conversion_child.main(convert=convert))
