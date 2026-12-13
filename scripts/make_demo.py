#!/usr/bin/env python3
"""Make the bundled demo logs (pulllog/demo/*.csv) from one real SimosTools log.

Usage: python3 scripts/make_demo.py <source.csv>

The source is about 40 s of a third-gear pull from a Simos18 car (engine readings only, no GPS or
speed, clock starting at 0). It is shipped as it was logged ("as-logged", which already trips a few
checks). A "healthy" copy has those faults smoothed out (knock zeroed, lambda on target, MAP and
low-pressure fuel held to target), and two copies of that have one fault each written into the
pull: knock held on cylinder 3, and lambda running lean. Everything but as-logged is made up, and
the filenames say so.
"""
import csv
import io
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "pulllog" / "demo"
# three logs 5 minutes apart on one day, so they form one session
NAMES = ["simostools-2026_01_10-14_00_00-demo-as-logged.csv",
         "simostools-2026_01_10-14_05_00-demo-healthy.csv",
         "simostools-2026_01_10-14_10_00-demo-knock.csv",
         "simostools-2026_01_10-14_15_00-demo-lean.csv"]


def col(header, name):
    return next(i for i, h in enumerate(header) if h.split(" (")[0] == name)


def main(src):
    rows = list(csv.reader(open(src, newline="", encoding="utf-8-sig")))
    header, data = rows[0], rows[1:]
    rpm, pedal = col(header, "Engine Speed"), col(header, "Pedal Pos")
    k3, lam, lam_sp = col(header, "Knock Cyl 3"), col(header, "Lambda"), col(header, "Lambda SP")
    knocks = [col(header, f"Knock Cyl {c}") for c in range(1, 5)]
    mp, mp_sp = col(header, "MAP"), col(header, "MAP SP")
    fp, fp_sp = col(header, "FP MPI"), col(header, "FP MPI SP")
    in_pull = [float(r[pedal] or 0) >= 80 and float(r[rpm] or 0) >= 2000 for r in data]
    first = in_pull.index(True)
    last = len(in_pull) - 1 - in_pull[::-1].index(True)
    mid = (first + last) // 2

    def write(name, rows_out):
        buf = io.StringIO()
        csv.writer(buf, lineterminator="\n").writerows([header] + rows_out)
        (OUT / name).write_text(buf.getvalue())
        print(name, len(rows_out), "rows")

    OUT.mkdir(parents=True, exist_ok=True)
    write(NAMES[0], data)
    healthy = [list(r) for r in data]
    for r in healthy:
        for k in knocks:
            r[k] = "0"
        if r[lam_sp]:
            r[lam] = r[lam_sp]
        if r[mp] and r[mp_sp] and float(r[mp]) > float(r[mp_sp]) + 3:
            r[mp] = f"{float(r[mp_sp]) + 3:.1f}"
        if r[fp] and r[fp_sp] and float(r[fp]) < 0.97 * float(r[fp_sp]):
            r[fp] = f"{0.97 * float(r[fp_sp]):.2f}"
    write(NAMES[1], healthy)
    knock = [list(r) for r in healthy]
    for i in range(mid, min(mid + 25, last)):        # about 1 s held at -4.5 deg on cylinder 3
        knock[i][k3] = "-4.5"
    write(NAMES[2], knock)
    lean = [list(r) for r in healthy]
    for i in range(first + 10, last):                  # lambda 0.06 above target through the pull
        lean[i][lam] = f"{float(lean[i][lam_sp] or 1) + 0.06:.3f}"
    write(NAMES[3], lean)


if __name__ == "__main__":
    main(sys.argv[1])
