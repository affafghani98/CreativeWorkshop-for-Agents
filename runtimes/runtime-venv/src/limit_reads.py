"""Start a program that can read only the given files and folders (Linux Landlock).

    python limit_reads.py FOLDER... -- COMMAND...
    python limit_reads.py --check       exits with 0 if this system can do it

The limit holds for the program and everything it starts, and cannot be lifted again. It needs no root.
"""
import ctypes
import os
import stat
import sys

CREATE_RULESET, ADD_RULE, RESTRICT_SELF = 444, 445, 446      # the same numbers on every architecture
VERSION_FLAG = 1
RULE_PATH = 1
SET_NO_NEW_PRIVS = 38
READ_FILE, READ_DIR, MOVE = 1 << 2, 1 << 3, 1 << 13
OLDEST = 2          # Linux 5.19. Version 1 forbids moving a file between folders, which tools do.


class Ruleset(ctypes.Structure):
    _fields_ = [("access", ctypes.c_uint64)]


class PathRule(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("access", ctypes.c_uint64), ("folder", ctypes.c_int32)]


def _syscall(number, *args):
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    result = libc.syscall(ctypes.c_long(number), *args)
    if result < 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))
    return result


def limit(paths):
    version = _syscall(CREATE_RULESET, None, ctypes.c_size_t(0), ctypes.c_uint32(VERSION_FLAG))
    if version < OLDEST:
        raise OSError(f"Landlock version {version} is too old")
    rules = Ruleset(READ_FILE | READ_DIR | MOVE)
    ruleset = _syscall(CREATE_RULESET, ctypes.byref(rules), ctypes.c_size_t(ctypes.sizeof(rules)), ctypes.c_uint32(0))
    for path in paths:
        try:
            fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
        except (FileNotFoundError, NotADirectoryError, PermissionError):
            continue                # not every system has every folder
        try:
            folder = stat.S_ISDIR(os.fstat(fd).st_mode)
            rule = PathRule(rules.access if folder else READ_FILE, fd)
            _syscall(ADD_RULE, ctypes.c_int(ruleset), ctypes.c_int(RULE_PATH), ctypes.byref(rule), ctypes.c_uint32(0))
        finally:
            os.close(fd)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(SET_NO_NEW_PRIVS, *(ctypes.c_ulong(n) for n in (1, 0, 0, 0))):
        raise OSError(ctypes.get_errno(), "could not set no_new_privs")
    _syscall(RESTRICT_SELF, ctypes.c_int(ruleset), ctypes.c_uint32(0))
    os.close(ruleset)


def main(args):
    if args == ["--check"]:
        try:
            limit([])
        except (OSError, AttributeError):
            return 1
        return 0
    split = args.index("--")
    limit(args[:split])
    command = args[split + 1:]
    os.execv(command[0], command)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
