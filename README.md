# Logo grader

Grades FMSLogo programs deterministically: a submission runs in **real FMSLogo**
and its drawing is compared with the official solution's drawing as **vectors**,
with a pixel comparison as a safety net. Used by the Logo task database / practice
judge and by the competition evaluator.

## How grading works

1. **Capture** – `logo_grader/prelude.lgo` is loaded before the submission. It
   wraps the drawing primitives (`FD BK SETPOS SETXY SETX SETY HOME ELLIPSEARC FILL
   BITBLOCK CS CLEAN LABEL WRAP WINDOW FENCE SETSC`) so each call is logged as a
   vector event (colours always as RGB); everything printed goes to an output file.
   Each test case runs in a fresh FMSLogo process: the submission is loaded, then
   the task's setup files (so a submission can't replace a test helper), then the
   test command runs without clearing the screen. The official solution's events
   are stored once as the reference.
2. **Visible geometry** (`vector.py`, `regions.py`) – the events are replayed in
   order into what is visible at the end: filled areas per colour (FILL floods the
   colour under the turtle up to anything of another colour; later fills paint
   over earlier ones; a FILL started on a line recolours that line and everything
   of its colour connected to it; BITBLOCK; erasing; dots) and visible lines per
   colour (lines painted over, also by later lines of another colour, are removed).
3. **Alignment** – if the task allows it (`translate`), the submission's picture is
   moved onto the reference first (a correct picture drawn elsewhere counts).
4. **Comparison** – the drawing passes when all of these pass:
   - **lines** (vector): per colour, reference lines farther than 0.99 steps from
     the submission's lines (missing) plus the reverse (extra) must stay within
     max(3 steps, 0.2% of the total length). One step off fails.
   - **fills** (vector): per colour, area differences beyond 1.5 steps of slack,
     and the fill edges compared like lines.
   - **labels**: text and position.
   - **pixels** (safety net): our deterministic rendering compared per colour with
     a 2-pixel tolerance - catches what only shows on screen.
   Renderings identical up to 3 pixels pass. If the shape model can't reproduce a
   drawing (checked against the renderer), the pixel check alone decides.
5. **Output** – printed text, whitespace-normalised, numbers compared by value.

Calibrated on the 3,932 submissions of the 2025/26 Hrvatska Logo Liga season.

## Use

```
python -m venv .venv && .venv/Scripts/pip install -e .[test]
# FMSLogo: unzip fmslogo-8.5.0.zip into third_party/fmslogo-8.5.0/,
# or set FMSLOGO_CMD, e.g. FMSLOGO_CMD="wine /opt/fmslogo/fmslogo.exe" on Linux
python -m logo_grader build-refs TASKDIR...
python -m logo_grader grade TASKDIR my_solution.lgo --report out/
python -m logo_grader run my.lgo "CS VATRA 100 0 3" --png out.png --events
python -m pytest
```

A task is a directory with `task.yaml`, `solution.lgo` and `ref/` (generated
references); `tests/tasks/` has examples.

## Licence

The code is under the MIT licence (see `LICENSE`).

The example tasks in `tests/tasks/` (statements, official solutions and test
data of the 2026/27 Hrvatska Logo liga, round 1) belong to HSIN (Hrvatski savez
informatičara) and are used here with permission; they are not covered by the
MIT licence. FMSLogo is not part of this repository (GPL; see `third_party/`).
