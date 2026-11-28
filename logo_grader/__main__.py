"""Command line:

  python -m logo_grader run FILE.lgo "CS VATRA 100 0 3" [--png out.png]
  python -m logo_grader build-refs TASKDIR...
  python -m logo_grader grade TASKDIR SUBMISSION.lgo [--report DIR]
  python -m logo_grader validate TASKDIR... [--out DIR]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="logo_grader")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run a program and show what it drew/printed")
    r.add_argument("file")
    r.add_argument("command")
    r.add_argument("--png")
    r.add_argument("--events", action="store_true")

    b = sub.add_parser("build-refs", help="run official solutions to make references")
    b.add_argument("tasks", nargs="+")

    g = sub.add_parser("grade", help="grade a submission")
    g.add_argument("task")
    g.add_argument("submission")
    g.add_argument("--report")
    g.add_argument("--json", action="store_true")

    v = sub.add_parser("validate", help="compare our renderer with FMSLogo's bitmaps")
    v.add_argument("tasks", nargs="+")
    v.add_argument("--out")

    a = p.parse_args(argv)
    from . import fmslogo, grade
    from .render import render
    from .scene import parse

    if a.cmd == "run":
        src = grade._read_source(Path(a.file))
        res = fmslogo.run(src, a.command, check_lint=False)
        print(f"finished={res.finished} timeout={res.timed_out} {res.seconds:.2f}s")
        for e in res.errors:
            print("  ", e)
        if a.events:
            print(res.events)
        print("output:", res.output.strip())
        if a.png:
            Image.fromarray(grade._crop(render(parse(res.events)))).save(a.png)
        return 0

    if a.cmd == "build-refs":
        bad = 0
        for t in a.tasks:
            task = grade.load_task(t)
            problems = grade.build_refs(task)
            print(f"{task.id}: {len(task.tests)} references" + ("" if not problems else ""))
            for m in problems:
                print("   !", m)
            bad += bool(problems)
        return 1 if bad else 0

    if a.cmd == "grade":
        task = grade.load_task(a.task)
        src = grade._read_source(Path(a.submission))
        res = grade.grade(task, src, Path(a.report) if a.report else None)
        if a.json:
            print(json.dumps(res, indent=2))
        else:
            print(f"{res['task']}: {res['score']:g} / {res['points']:g}")
            for t in res["tests"]:
                d = t["drawing"] or {}
                extra = ""
                if d:
                    extra = f"drawing={'ok' if d['ok'] else 'WRONG'} ({d['score']:.3f})"
                if t["output"]:
                    extra += f" output={'ok' if t['output']['ok'] else 'WRONG'}"
                print(f"  #{t['index']:<2} [{t['group']}] {t['earned']:>6g}/{t['points']:<4g} "
                      f"{t['status']:<8} {extra}  {t['seconds']}s  {t['command']}")
                for m in t["messages"]:
                    print("        ", m)
        return 0

    if a.cmd == "validate":
        for t in a.tasks:
            task = grade.load_task(t)
            for row in grade.validate(task, Path(a.out) if a.out else None):
                print(task.id, row)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
