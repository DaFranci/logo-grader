"""Run a Logo program in real FMSLogo (natively on Windows, or under wine) and
capture its drawing as an event log (A1) plus everything it printed."""

from __future__ import annotations

import os
import secrets
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

PRELUDE = Path(__file__).with_name("prelude.lgo")
ROOT = Path(__file__).resolve().parent.parent

# Words a submission may not use: they would let it escape or tamper with the
# capture (file I/O, redefining primitives, shelling out, quitting early).
BANNED = {
    "redefp", "copydef", "erase", "er", "erall", "erps", "ern", "erns", "erpl", "erpls",
    "bury", "unbury", "buryall", "unburyall", "buryname", "unburyname",
    "shell", "dllload", "dllcall", "dllfree",
    "openread", "openwrite", "openappend", "openupdate", "setread", "setwrite",
    "close", "closeall", "erasefile", "erf", "load", "save", "savel", "dribble",
    "nodribble", "bitsave", "gifsave", "bitload", "bitloadsize", "chdir", "mkdir",
    "rmdir", "bye", "halt", "pause",
}


def default_command() -> list[str]:
    """FMSLogo command line. Override with FMSLOGO_CMD, e.g.
    FMSLOGO_CMD="wine /opt/fmslogo/fmslogo.exe" on a Linux server."""
    env = os.environ.get("FMSLOGO_CMD")
    if env:
        return shlex.split(env, posix=os.name != "nt")
    return [str(ROOT / "third_party" / "fmslogo-8.5.0" / "fmslogo.exe")]


@dataclass
class RunResult:
    events: str               # raw event log text
    output: str               # everything the program printed
    finished: bool            # reached the END marker
    timed_out: bool
    seconds: float
    errors: list[str] = field(default_factory=list)   # X / I events, lint problems
    bitmap: Path | None = None
    command_seconds: float | None = None   # the test command alone (without FMSLogo start)


def lint(source: str) -> list[str]:
    """Static check of a submission. Returns a list of problems."""
    problems = []
    for lineno, line in enumerate(source.splitlines(), 1):
        code = line.split(";", 1)[0]
        for tok in _words(code):
            low = tok.lower()
            if low in BANNED:
                problems.append(f"line {lineno}: '{tok}' is not allowed")
            elif "__" in low:
                problems.append(f"line {lineno}: names containing '__' are reserved")
    return problems


def _words(code: str):
    word = []
    for ch in code + " ":
        if ch.isspace() or ch in "[]()":
            if word:
                w = "".join(word).lstrip('"').lstrip(":")
                if w:
                    yield w
                word = []
        else:
            word.append(ch)


def _read(path: Path) -> str:
    if not path.exists():
        return ""
    data = path.read_bytes()
    for enc in ("utf-8-sig", "cp1250"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def run(source: str, command: str, *, timeout: float = 20.0, bitmap: bool = False,
        clear_after_load: bool = True, keep_dir: Path | None = None,
        check_lint: bool = True, setup: list[str] = ()) -> RunResult:
    """Run `source` in FMSLogo, then the Logo instruction line `command`.
    `setup` are trusted helper programs (e.g. one that draws the input picture),
    loaded after the submission so they win over its definitions."""
    if command.count("[") != command.count("]") or command.count("(") != command.count(")"):
        # would swallow the rest of the runner script (including BYE) and hang
        return RunResult("", "", False, False, 0.0,
                         errors=["malformed test command (unbalanced brackets)"])
    if check_lint:
        problems = lint(source)
        if problems:
            return RunResult("", "", False, False, 0.0, errors=problems)

    prefix = "z" + secrets.token_hex(4) + "."
    tag = secrets.token_hex(4)
    ev, out = f"ev{tag}.txt", f"out{tag}.txt"

    work = Path(tempfile.mkdtemp(prefix="logorun-"))
    if os.environ.get("FMSLOGO_SHARED_WORKDIR"):
        # FMSLogo runs as another (unprivileged) user, see deploy/: let it write here
        os.chmod(work, 0o777)
    try:
        prelude = (PRELUDE.read_text(encoding="utf-8")
                   .replace("@P@", prefix).replace("@EV@", ev).replace("@OUT@", out))
        (work / "prelude.lgo").write_text(prelude, encoding="cp1250", errors="replace")
        (work / "submission.lgo").write_bytes(source.encode("cp1250", errors="replace"))
        runner = [
            f'openwrite "{ev}',
            f'openwrite "{out}',
            'load "prelude.lgo',
            f'{prefix}emit (se "S {prefix}rgb screencolor)',
            f'{prefix}emit [M wrap]',
            f'setwrite "{out}',
        ]
        runner += [
            'catch "error [load "submission.lgo]',
            f'{prefix}err "load',
            f'{prefix}check',
        ]
        # setup after the submission: a submission that defines its own version of a
        # test helper (e.g. CRTAJ copied from the statement example) must not replace
        # the test's one, as in the contest system
        for i, text in enumerate(setup):
            (work / f"setup{i}.lgo").write_bytes(text.encode("cp1250", errors="replace"))
            runner += [f'catch "error [load "setup{i}.lgo]', f'{prefix}err "setup']
        if clear_after_load:
            runner.append("cs")
        runner += [
            f'make "{prefix}t0 timemilli',
            f"catch \"error [run [{command}]]",
            # how long the test command itself ran (Q <ms>), as the contest system measures
            f'{prefix}emit (list "Q timemilli - :{prefix}t0)',
            f'{prefix}err "run',
            f"{prefix}emit [END]",
            f"{prefix}flush",
            "setwrite []",
        ]
        if bitmap:
            runner.append('bitsave "screen.bmp')
        runner += [f'close "{ev}', f'close "{out}', "bye", ""]
        (work / "run.lgo").write_text("\n".join(runner), encoding="cp1250")

        cmd = default_command() + ["-L", "run.lgo"]
        start = time.monotonic()
        timed_out = False
        kwargs = {}
        if os.name != "nt":
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, cwd=work, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, **kwargs)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill(proc)
        seconds = time.monotonic() - start

        events = _read(work / ev)
        output = _read(work / out)
        errors = []
        for line in events.splitlines():
            if line.startswith("X "):
                errors.append("error: " + line[2:])
            elif line.startswith("I "):
                errors.append(f"submission redefines primitive {line[2:]}")
        finished = any(l.strip() == "END" for l in events.splitlines())
        command_seconds = next((float(l.split()[1]) / 1000 for l in events.splitlines()
                                if l.startswith("Q ") and len(l.split()) == 2), None)
        bmp = None
        if bitmap and (work / "screen.bmp").exists():
            bmp = work / "screen.bmp"
            if keep_dir is not None:
                bmp = keep_dir / "screen.bmp"
            else:
                # move out of the temp dir before it is deleted
                fd, tmp = tempfile.mkstemp(suffix=".bmp")
                os.close(fd)
                shutil.copy(bmp, tmp)
                bmp = Path(tmp)
        return RunResult(events, output, finished, timed_out, seconds, errors, bmp, command_seconds)
    finally:
        if keep_dir is not None:
            keep_dir.mkdir(parents=True, exist_ok=True)
            for f in work.iterdir():
                shutil.copy(f, keep_dir / f.name)
        shutil.rmtree(work, ignore_errors=True)


def _kill(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        proc.kill()
    proc.wait()
