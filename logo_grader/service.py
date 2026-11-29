"""Grading service for the competition evaluator.

Two processes from the same image (see deploy/):

  api     HTTP on the private network. Checks the token, queues the job in the
          spool directory and waits for the result. Never runs student code.
  runner  No network. Takes queued jobs one at a time and grades them. FMSLogo
          runs as an unprivileged sandbox user that can't read the spool or the
          task cache; before every job all its processes are killed and its Wine
          setup is recreated, so nothing a submission does survives into the next.

    python -m logo_grader.service api       (env GRADER_TOKEN, PORT=8100)
    python -m logo_grader.service runner

POST /grade   Authorization: Bearer <GRADER_TOKEN>
  {"task": {"solution": "<official solution>", "setup": ["<checker program>"],
            "time_limit": 10, "weights": {"drawing": 1, "output": 0},
            "tests": [{"command": "CS VATRA 100 0 3", "points": 10,
                       "expected_output": null,
                       "group": null, "ref_command": null}]},
   "source": "<submission>", "report": true}
-> {"score": 70, "points": 80, "tests": [...], "pictures": {"3": {...}}}
   with report: every test has "picture" (what the submission drew, PNG as
   base64) and "printed"; failed tests get SVG pictures (expected, submitted,
   difference) under "pictures".

POST /grade with {"task": {...}, "mode": "reference"} (no source)
-> {"ok": true, "problems": [], "tests": [{"index": 1, "picture": "<PNG base64>",
   "output": "<printed>"}, ...]}: the expected results, and whether the official
   solution passes its own tests.
   or {"error": "...", "problems": [...]} when the task can't be graded
   automatically (e.g. the official solution doesn't pass its own tests); the
   evaluator should then fall back to manual evaluation.
GET /health -> {"ok": true, "queued": n}

A task is identified by the hash of its definition: references are built once
(official solution run on every test) and cached, then checked by grading the
official solution, which must get full marks.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SPOOL = Path(os.environ.get("SPOOL", "/spool"))
CACHE = Path(os.environ.get("CACHE", "/cache"))
JOB_TIMEOUT = float(os.environ.get("JOB_TIMEOUT", "900"))
MAX_BODY = 4 * 1024 * 1024

SANDBOX_UID = int(os.environ.get("SANDBOX_UID", "10002"))
SANDBOX_HOME = Path(os.environ.get("SANDBOX_HOME", "/run/sandbox"))
WINE_TEMPLATE = Path(os.environ.get("WINE_TEMPLATE", "/opt/wine-template"))
SHARED = ("windows", "Program Files")      # read-only, owned by root, not copied


# --------------------------------------------------------------------------- api

def _dirs() -> tuple[Path, Path, Path]:
    jobs, work, results = SPOOL / "jobs", SPOOL / "work", SPOOL / "results"
    for d in (jobs, work, results):
        d.mkdir(parents=True, exist_ok=True)
    return jobs, work, results


def _write_atomic(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)


def _validate(req: dict) -> str | None:
    task = req.get("task")
    if not isinstance(task, dict):
        return "expected {task: {...}, source: '...'}"
    if req.get("mode", "grade") not in ("grade", "reference"):
        return "mode must be grade or reference"
    if req.get("mode", "grade") == "grade" and not isinstance(req.get("source"), str):
        return "source missing"
    if not isinstance(task.get("solution"), str) or not task["solution"].strip():
        return "task.solution missing"
    tests = task.get("tests")
    if not isinstance(tests, list) or not tests:
        return "task.tests missing"
    for t in tests:
        if not isinstance(t, dict) or not isinstance(t.get("command"), str) \
                or not isinstance(t.get("points"), (int, float)):
            return "every test needs command (text) and points (number)"
    if not all(isinstance(s, str) for s in task.get("setup") or []):
        return "task.setup must be a list of programs"
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "logo-grader"

    def _send(self, code: int, data: dict) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        token = os.environ.get("GRADER_TOKEN", "")
        got = self.headers.get("Authorization", "")
        return bool(token) and hmac.compare_digest(got.encode(), f"Bearer {token}".encode())

    def do_GET(self):
        if self.path == "/health":
            jobs, _, _ = _dirs()
            return self._send(200, {"ok": True, "queued": len(list(jobs.glob("*.json")))})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/grade":
            return self._send(404, {"error": "not found"})
        if not self._authorized():
            return self._send(401, {"error": "unauthorized"})
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > MAX_BODY:
            return self._send(413, {"error": "request too large"})
        try:
            req = json.loads(self.rfile.read(n).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._send(400, {"error": "invalid JSON"})
        problem = _validate(req)
        if problem:
            return self._send(400, {"error": problem})
        jobs, _, results = _dirs()
        job = uuid.uuid4().hex
        _write_atomic(jobs / f"{job}.json", req)
        out = results / f"{job}.json"
        deadline = time.monotonic() + JOB_TIMEOUT
        while time.monotonic() < deadline:
            if out.exists():
                data = json.loads(out.read_text(encoding="utf-8"))
                out.unlink(missing_ok=True)
                return self._send(200, data)
            time.sleep(0.2)
        return self._send(504, {"error": "grading timed out"})

    def log_message(self, fmt, *args):   # one line per request, no bodies
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))


def serve_api() -> None:
    if not os.environ.get("GRADER_TOKEN"):
        sys.exit("GRADER_TOKEN is not set")
    _dirs()
    port = int(os.environ.get("PORT", "8100"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


# ------------------------------------------------------------------------ runner

def _task_dir(task: dict) -> Path:
    """Task directory in the cache, keyed by the hash of the definition."""
    import yaml
    canon = json.dumps({k: task.get(k) for k in
                        ("solution", "setup", "time_limit", "weights", "tests", "compare")},
                       sort_keys=True)
    key = hashlib.sha256(canon.encode("utf-8")).hexdigest()[:24]
    d = CACHE / key
    if (d / "task.yaml").exists():
        return d
    tmp = Path(tempfile.mkdtemp(dir=CACHE, prefix=".new-"))
    setup = task.get("setup") or []
    for i, text in enumerate(setup):
        (tmp / f"setup{i}.lgo").write_text(text, encoding="utf-8")
    (tmp / "solution.lgo").write_text(task["solution"], encoding="utf-8")
    tests = []
    for t in task["tests"]:
        entry = {"command": t["command"], "points": t["points"]}
        if t.get("expected_output") is not None:
            entry["expected_output"] = str(t["expected_output"])
        for key in ("group", "ref_command"):      # alternatives (best one counts)
            if t.get(key):
                entry[key] = str(t[key])
        tests.append(entry)
    best: dict[str, float] = {}       # alternatives (same group): only the best counts
    for i, t in enumerate(task["tests"]):
        g = str(t.get("group") or f"#{i}")
        best[g] = max(best.get(g, 0.0), float(t["points"]))
    data = {
        "id": f"evaluator-{key}",
        "points": sum(best.values()),
        "time_limit": float(task.get("time_limit") or 10),
        "weights": task.get("weights") or {"drawing": 1, "output": 0},
        "errors_fail": True,
        "setup": [f"setup{i}.lgo" for i in range(len(setup))],
        "compare": task.get("compare") or {},
        "tests": tests,
    }
    (tmp / "task.yaml").write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                                   encoding="utf-8", newline="\n")
    if d.exists():
        shutil.rmtree(d)
    tmp.rename(d)
    return d


def _checked(d: Path) -> dict:
    """Build references once and check that the official solution gets full marks."""
    from .grade import build_refs, grade, load_task
    f = d / "check.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    task = load_task(d)
    _reset_sandbox()
    problems = build_refs(task, workers=2)
    _reset_sandbox()
    res = grade(task, task.solution.read_text(encoding="utf-8"), workers=2)
    if res["score"] < task.points - 1e-6:
        problems.append(f"official solution scores {res['score']} of {task.points}")
        # a failed alternative is expected when another one of its group passed
        passed = {t["group"] for t in res["tests"] if t["status"] == "ok"}
        problems += [f"test {t['index']}: {t['status']}" for t in res["tests"]
                     if t["status"] != "ok" and t["group"] not in passed]
    check = {"ok": not problems, "problems": problems}
    f.write_text(json.dumps(check), encoding="utf-8")
    return check


def _reset_sandbox() -> None:
    """Kill everything the sandbox user runs and recreate its Wine setup."""
    if os.geteuid() != 0:          # e.g. local development: no sandbox user
        return
    for _ in range(50):
        subprocess.run(["pkill", "-KILL", "-u", str(SANDBOX_UID)], check=False)
        if subprocess.run(["pgrep", "-u", str(SANDBOX_UID)], capture_output=True).returncode:
            break
        time.sleep(0.1)
    shutil.rmtree(SANDBOX_HOME, ignore_errors=True)
    shutil.rmtree(f"/tmp/.wine-{SANDBOX_UID}", ignore_errors=True)
    for p in Path("/tmp").glob("logorun-*"):
        shutil.rmtree(p, ignore_errors=True)
    prefix = SANDBOX_HOME / ".wine"
    shutil.copytree(WINE_TEMPLATE, prefix, symlinks=True,
                    ignore=lambda d, names: [n for n in names if n in SHARED]
                    if Path(d) == WINE_TEMPLATE / "drive_c" else [])
    for name in SHARED:
        (prefix / "drive_c" / name).symlink_to(WINE_TEMPLATE / "drive_c" / name)
    for root, dirs, files in os.walk(SANDBOX_HOME):
        for n in [root, *(os.path.join(root, x) for x in dirs + files)]:
            os.lchown(n, SANDBOX_UID, SANDBOX_UID)


def _b64(path: Path) -> str | None:
    import base64
    return base64.b64encode(path.read_bytes()).decode("ascii") if path.exists() else None


def _pictures(report: Path, results: dict) -> dict:
    out = {}
    for t in results["tests"]:
        t["picture"] = _b64(report / f"test{t['index']}_sub.png")
        if t["status"] == "ok":
            continue
        pics = {}
        for kind, name in (("expected", "ref"), ("submitted", "sub"), ("difference", "diff")):
            f = report / f"test{t['index']}_{name}.svg"
            if f.exists():
                pics[kind] = f.read_text(encoding="utf-8")
        if pics:
            out[str(t["index"])] = pics
    return out


def _reference_job(req: dict) -> dict:
    from .grade import load_task, reference_pictures
    d = _task_dir(req["task"])
    check = _checked(d)
    task = load_task(d)
    tests = []
    with tempfile.TemporaryDirectory() as tmp:
        try:
            reference_pictures(task, Path(tmp))
        except FileNotFoundError as e:
            return {"ok": False, "problems": check["problems"] + [str(e)], "tests": []}
        for t in task.gradable_tests:
            out = Path(tmp) / f"test{t.index}_ref.txt"
            tests.append({"index": t.index, "picture": _b64(Path(tmp) / f"test{t.index}_ref.png"),
                          "output": out.read_text(encoding="utf-8") if out.exists() else ""})
    return {"ok": check["ok"], "problems": check["problems"], "tests": tests}


def _grade_job(req: dict) -> dict:
    from .grade import grade, load_task
    if req.get("mode") == "reference":
        return _reference_job(req)
    d = _task_dir(req["task"])
    check = _checked(d)
    if not check["ok"]:
        return {"error": "the task can't be graded automatically", "problems": check["problems"]}
    task = load_task(d)
    _reset_sandbox()
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) if req.get("report") else None
        res = grade(task, req["source"], report, workers=2)
        if report is not None:
            res["pictures"] = _pictures(report, res)
    return res


def run_runner() -> None:
    jobs, work, results = _dirs()
    CACHE.mkdir(parents=True, exist_ok=True)
    for f in work.glob("*.json"):            # interrupted by a restart: run again
        f.replace(jobs / f.name)
    while True:
        queued = sorted(jobs.glob("*.json"), key=lambda p: p.stat().st_mtime)
        if not queued:
            time.sleep(0.3)
            continue
        claimed = work / queued[0].name
        try:
            queued[0].replace(claimed)
        except FileNotFoundError:
            continue
        t0 = time.monotonic()
        try:
            res = _grade_job(json.loads(claimed.read_text(encoding="utf-8")))
        except Exception as e:                # never leave the API waiting
            traceback.print_exc()
            res = {"error": f"grader failure: {e!r}"[:500]}
        res["grading_seconds"] = round(time.monotonic() - t0, 2)
        _write_atomic(results / claimed.name, res)
        claimed.unlink(missing_ok=True)
        _reset_sandbox()
        print(f"job {claimed.stem}: {res.get('score', res.get('error'))} "
              f"in {res['grading_seconds']}s", flush=True)
        for old in results.glob("*.json"):   # results nobody collected
            if time.time() - old.stat().st_mtime > 2 * JOB_TIMEOUT:
                old.unlink(missing_ok=True)


if __name__ == "__main__":
    role = sys.argv[1] if len(sys.argv) > 1 else ""
    if role == "api":
        serve_api()
    elif role == "runner":
        run_runner()
    else:
        sys.exit("usage: python -m logo_grader.service api|runner")
