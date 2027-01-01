"""A tool can read only the files it is given, where the system can enforce it.

    .venv/bin/python -m unittest tests.test_file_limit -v
"""
import importlib.util
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


RUNTIME = _load("file_limit_runtime", "runtimes/runtime-venv/src/machine.py")
EXECUTOR = _load("file_limit_executor", "modules/executor-local/src/machine.py")
STORE = _load("file_limit_store", "modules/store-cas-fs/src/machine.py")

# Tries to read every path in `try`, itself and through a child process, and reports the input and settings it got.
TOOL = """
import json, os, subprocess, sys, tempfile, time
def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError as exc:
        return type(exc).__name__
CHILD = "import sys; print(open(sys.argv[1], encoding='utf-8').read(), end='')"
for line in sys.stdin:
    request = json.loads(line)
    params = request["params"]
    settings = params["settings"]
    report = {"input": read(params["inputs"]["file"]["path"]), "input_path": params["inputs"]["file"]["path"],
              "extra": [read(p) for p in settings.get("extra_images", "").split(",") if p], "tried": {}, "child": {}, "brought": []}
    for path in settings.get("try", []):
        report["tried"][path] = read(path)
        child = subprocess.run([sys.executable, "-c", CHILD, path], capture_output=True, text=True)
        report["child"][path] = child.stdout
        for bring in (os.link, os.rename):          # into a folder that it may read
            try:
                bring(path, os.path.join(params["output_dir"], "brought"))
                report["brought"].append(path)
                break
            except OSError:
                pass
    given = [params["inputs"]["file"]["path"], *(p for p in settings.get("extra_images", "").split(",") if p)]
    own = os.path.dirname(os.path.dirname(params["output_dir"]))
    report["inventory"] = sorted(name for folder, _, names in os.walk(own) for name in names)
    if settings.get("spoil"):
        for path in given:
            with open(path, "w", encoding="utf-8") as f:
                f.write("spoiled")
    if settings.get("wait"):
        open(os.path.join(params["output_dir"], "started"), "w").close()
        time.sleep(60)
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "a"), "w") as f:
            f.write("temporary")
        os.mkdir(os.path.join(tmp, "sub"))
        os.replace(os.path.join(tmp, "a"), os.path.join(tmp, "sub", "a"))
        report["temporary"] = read(os.path.join(tmp, "sub", "a"))
    out = os.path.join(params["output_dir"], "out.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(report, f)
    reply = {"outputs": {"out": {"path": out, "props": report}}}
    print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": reply}), flush=True)
"""


class Choice(unittest.TestCase):
    def choose(self, mode, possible):
        with mock.patch.object(RUNTIME, "_can_limit_reads", lambda: possible), \
                mock.patch.dict(os.environ, {"CW_FILE_SANDBOX": mode}):
            return RUNTIME._limits_reads("tool")

    def test_setting(self):
        for mode, possible, expected in (("", True, True), ("auto", True, True), ("require", True, True),
                                         ("off", True, False), ("", False, False), ("off", False, False)):
            with self.subTest(mode=mode, possible=possible):
                self.assertEqual(self.choose(mode, possible), expected)

    def test_refusals(self):
        for mode, code in (("require", "runtime.no-sandbox"), ("yes", "runtime.invalid-sandbox")):
            with self.subTest(mode=mode), self.assertRaises(RuntimeError) as caught:
                self.choose(mode, False)
            self.assertEqual(caught.exception.error["code"], code)


class Placing(unittest.TestCase):
    def test_inputs_and_files_in_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("a", "b"):
                Path(tmp, name).mkdir()
                Path(tmp, name, "same.txt").write_text(name, encoding="utf-8")
            a, b = (os.path.join(tmp, name, "same.txt") for name in ("a", "b"))
            settings = {"extra_images": f"{a},{b}", "extra_files": [b], "mask_path": a, "width": 3}
            inputs, moved = EXECUTOR._place(os.path.join(tmp, "in"), {"file": {"path": a, "format": "txt"}}, settings,
                                            {"extra_images": [a, b], "extra_files": [b], "mask_path": [a]})
            self.assertEqual(moved["extra_images"].split(","), [inputs["file"]["path"], *moved["extra_files"]])
            self.assertEqual((moved["mask_path"], moved["width"]), (inputs["file"]["path"], 3))
            self.assertEqual(Path(moved["extra_files"][0]).read_text(encoding="utf-8"), "b")
            self.assertEqual(settings["mask_path"], a)          # the step keeps its own settings


class RunningTool(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = os.path.realpath(folder.name)
        self.tool = os.path.join(self.tmp, "tool")
        os.makedirs(self.tool)
        Path(self.tool, "adapter.py").write_text(TOOL, encoding="utf-8")
        state = os.path.join(self.tmp, "state")
        self.store = STORE.Store(state)
        self.runtime = RUNTIME.VenvRuntime(state)
        env = os.path.join(self.tmp, "env")
        os.makedirs(env)
        for patch in (mock.patch.object(self.runtime, "ensure", lambda _: env),
                      mock.patch.object(RUNTIME, "_python", lambda _: sys.executable)):
            patch.start()
            self.addCleanup(patch.stop)
        self.executor = EXECUTOR.Executor(self.store, self.runtime)
        self.addCleanup(self.executor.close)

    def file(self, name, text):
        path = os.path.join(self.tmp, name)
        Path(path).write_text(text, encoding="utf-8")
        return path

    def run_tool(self, path, mode="auto", **settings):
        impl = {"machine": "probe", "version": "1", "dir": self.tool,
                "manifest": {"machine": "probe", "entry": "adapter.py"}}
        extra = [self.store.put(p, "Any")["path"] for p in settings.pop("extra", [])]
        if extra:
            settings["extra_images"] = ",".join(extra)
        step = {"impl": impl, "block_id": "x", "version": "1.0", "settings": settings, "deterministic": False,
                "in_port": "file", "outputs": {"out": {"type": "Data"}}, "where": "x",
                "setting_files": {"extra_images": extra} if extra else {}}
        with mock.patch.dict(os.environ, {"CW_FILE_SANDBOX": mode}):
            done = self.executor.execute(step, {"file": self.store.put(path, "Any")})
        return done["outputs"]["out"]["props"]

    def test_a_tool_gets_its_files_with_or_without_the_limit(self):
        photo, second, third = self.file("a.txt", "one"), self.file("b.txt", "two"), self.file("c.txt", "three")
        for mode in ("off", "auto"):
            with self.subTest(mode=mode):
                report = self.run_tool(photo, mode, extra=[second, third])
                self.assertEqual((report["input"], report["extra"], report["temporary"]),
                                 ("one", ["two", "three"], "temporary"))
            self.executor.close()
        self.assertEqual(os.listdir(self.store.work), [])

    def test_without_the_limit_a_tool_reads_everything(self):
        secret = self.file("secret.txt", "private")
        report = self.run_tool(self.file("a.txt", "one"), "off", **{"try": [secret]})
        self.assertEqual((report["tried"][secret], report["child"][secret]), ("private", "private"))

    @unittest.skipUnless(RUNTIME._can_limit_reads(), "this system cannot limit what a program reads")
    def test_a_tool_reads_nothing_else(self):
        secret, photo = self.file("secret.txt", "private"), self.file("a.txt", "one")
        stored = self.store.put(secret, "Any")["path"]
        link = os.path.join(self.tool, "link.txt")
        os.symlink(secret, link)
        first = self.run_tool(self.file("first.txt", "earlier"), "require")
        paths = [secret, stored, link, self.store.put(photo, "Any")["path"], first["input_path"], "/etc/passwd",
                 f"/proc/{os.getpid()}/environ"]
        report = self.run_tool(photo, "require", **{"try": paths})
        self.assertEqual(report["input"], "one")
        self.assertEqual({p: text for p, text in report["child"].items() if text}, {})
        self.assertEqual(set(report["tried"].values()), {"PermissionError", "FileNotFoundError"})
        self.assertEqual(report["tried"][secret], "PermissionError")
        self.assertLessEqual(set(report["brought"]), {link})       # its own link may move, but still leads nowhere
        self.assertEqual(Path(secret).read_text(encoding="utf-8"), "private")

    def cancel(self, path, mode, **settings):
        """Run the tool and interrupt it, as Ctrl+C does, once it is at work."""
        work = Path(self.store.work)

        def interrupt(_session):
            until = time.monotonic() + 30
            while not any(work.rglob("started")):
                self.assertLess(time.monotonic(), until, "the tool did not start")
                time.sleep(0.05)
            raise KeyboardInterrupt

        with mock.patch.object(RUNTIME.Session, "_reply", interrupt), self.assertRaises(KeyboardInterrupt):
            self.run_tool(path, mode, wait=True, **settings)

    def test_a_cancelled_call_leaves_nothing_for_the_next_one(self):
        for mode in ("off", "require") if RUNTIME._can_limit_reads() else ("off",):
            with self.subTest(mode=mode):
                photo, second, third = self.file("a.txt", "one"), self.file("b.txt", "two"), self.file("c.txt", "three")
                limited = mode == "require"
                self.cancel(photo, mode, extra=[second, third], **({"spoil": True} if limited else {}))
                self.assertEqual([p for p in Path(self.store.work).rglob("*") if p.is_file()], [])
                report = self.run_tool(photo, mode, extra=[second])
                self.assertEqual((report["input"], report["extra"]), ("one", ["two"]))
                if limited:
                    self.assertEqual(report["inventory"], sorted(
                        os.path.basename(self.store.put(path, "Any")["path"]) for path in (photo, second)))
                self.assertEqual([Path(path).read_text(encoding="utf-8") for path in (photo, second, third)],
                                 ["one", "two", "three"])
                for path in (photo, second, third):
                    self.assertEqual(Path(self.store.put(path, "Any")["path"]).read_bytes(), Path(path).read_bytes())
            self.executor.close()

    @unittest.skipUnless(RUNTIME._can_limit_reads(), "this system cannot limit what a program reads")
    def test_files_that_cannot_be_removed_stay_out_of_reach(self):
        photo, second = self.file("a.txt", "one"), self.file("b.txt", "two")
        remove = EXECUTOR.shutil.rmtree

        def stuck(path, *args, **kwargs):
            if "tool-" not in str(path):
                remove(path, *args, **kwargs)

        with mock.patch.object(EXECUTOR.shutil, "rmtree", stuck):
            first = self.run_tool(photo, "require")
        self.assertEqual(first["input"], "one")                 # the call itself still counts
        self.assertEqual(Path(first["input_path"]).read_text(encoding="utf-8"), "one")
        report = self.run_tool(second, "require", **{"try": [first["input_path"]]})
        self.assertEqual((report["input"], report["tried"][first["input_path"]]), ("two", "PermissionError"))
        self.assertEqual(report["inventory"], [os.path.basename(report["input_path"])])


if __name__ == "__main__":
    unittest.main()
