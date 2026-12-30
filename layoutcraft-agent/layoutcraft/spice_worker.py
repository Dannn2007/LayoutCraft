"""Private child process for KiCad's ngspice. Only run inside a fresh bench directory."""
import ctypes as c
from pathlib import Path
import sys

SIM = Path("/Applications/KiCad/KiCad.app/Contents/PlugIns/sim")
LIB = SIM / "libngspice.dylib"


def execute():
    lib = c.CDLL(str(LIB))
    log = []
    stopped = []

    @c.CFUNCTYPE(c.c_int, c.c_char_p, c.c_int, c.c_void_p)
    def output(line, ident, ctx):
        if len(log) < 2000:
            log.append(line.decode(errors="replace"))
        return 0

    @c.CFUNCTYPE(c.c_int, c.c_int, c.c_bool, c.c_bool, c.c_int, c.c_void_p)
    def terminate(code, immediate, requested, ident, ctx):
        stopped.append(code)
        return 0

    lib.ngSpice_Init.argtypes = [c.c_void_p]*7
    lib.ngSpice_Command.argtypes = [c.c_char_p]
    if lib.ngSpice_Init(output, None, terminate, None, None, None, None):
        raise RuntimeError("ngspice initialization")
    commands = ["version", "set noaskquit", "set nomoremode"]
    if Path("ti.lib").is_file():
        commands += ["set ngbehavior=psa"]
        commands += ["codemodel " + str(p) for p in sorted((SIM/"ngspice").glob("*.cm"))]
    commands.append("source bench.cir")
    for cmd in commands:
        if lib.ngSpice_Command(cmd.encode()) or stopped:
            print("\n".join(log))
            return 1
    print("\n".join(log))
    return 0


if __name__ == "__main__":
    sys.exit(execute())
