#!/usr/bin/env python3
"""e-means against Lloyd across vector lengths (Phase 11 item 2; docs/e-means-vs-lloyd.md, "Across dimensions").

Desktop study under the CLAUDE.md §2.1 exception: SH bands 2 and 3 are read here, nothing of it ships.
The same comparison as Phase 8 B (scripts/palette_trainers.py), on the d-generic trainers of
tools/palettebench/palette_nd.h, for the vectors of SH band 1 (d = 9), band 2 (15), band 3 (21) and
bands 1-3 together (45), taken from the same splats of each scene. At d = 9 those trainers return
splatcore's palettes bit for bit (palettebench --self-test).

  dump     degree-3 scene (PLY/SPZ; RDF -> RUB and Morton order as an import) -> <work>/<name>.sh3
  run      per scene, k, seed and band list: one Lloyd run (its per-epoch trace gives Lloyd-1 .. 24,
           the run row Lloyd-25) and e-means at the given epochs. Appends to --csv; combinations
           already in the CSV are skipped, so an interrupted run resumes where it stopped.
           --low-priority: idle priority, inherited by palettebench.
  summary  per scene, d and k: loss relative to Lloyd-25 (seed mean and worst), work relative to
           Lloyd-25, unused entries, and the loss as a share of the vectors' variance; --markdown
           prints the tables for the doc.

Losses, unused entries and pairs do not depend on the machine. Laptop wall times are indicative only
(CLAUDE.md §7). Lloyd-e for e < 25 comes from the trace of the 25-epoch run: its loss matches a run
stopped at e to within 0.02 % (hornedlizard, e = 3 and 10, d = 9 and 45), its unused-entry count
does not (entries refilled after step e already hold points), so unused entries are reported for
Lloyd-25 and e-means only.

Usage:
  python scripts/palette_dims.py dump --palettebench build/tools/palettebench/Release/palettebench.exe \\
      --scene hornedlizard=data/raw/hornedlizard.ply --work bench-out/palette-dims/sh3
  python scripts/palette_dims.py run --palettebench build/tools/palettebench/Release/palettebench.exe --work bench-out/palette-dims/sh3 \\
      --scenes hornedlizard,beetle --k 4096 --seed 1,2,3 --threads 4 --low-priority \\
      --csv docs/benchmarks/palette-dims-<hash>-<date>.csv
  python scripts/palette_dims.py summary docs/benchmarks/palette-dims-<hash>-<date>.csv [--markdown]

stdlib only.
"""
import argparse
import csv
import math
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from palette_ab import build_hash, lower_priority  # noqa: E402

DIMS = {"1": 9, "2": 15, "3": 21, "123": 45}


def levels(sq: float) -> float:
    """Squared SH coefficient distance -> RMS colour change over all directions, per channel, in
    8-bit levels: Parseval with the orthonormal basis (mean over the sphere = sum c^2 / 4 pi), the
    three channels averaged (scripts/sh_energy.py, docs/sh23-feasibility.md use the same unit)."""
    return 255.0 * math.sqrt(max(sq, 0.0) / (4.0 * math.pi * 3.0))


def dump(args) -> int:
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    for spec in args.scene:
        name, _, src = spec.partition("=")
        out = work / f"{name}.sh3"
        if out.exists() and not args.force:
            print(f"{name}: {out} exists")
            continue
        subprocess.run([str(Path(args.palettebench).resolve()), src, "--write-sh3", str(out)], check=True)
    return 0


def read_rows(path: Path) -> list[dict]:
    if not path.exists() or path.stat().st_size == 0:
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def append_rows(path: Path, fields: list[str], rows: list[dict]) -> None:
    fresh = not path.exists() or path.stat().st_size == 0
    with open(path, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        if fresh:
            writer.writeheader()
        writer.writerows(rows)


def run(args) -> int:
    if args.low_priority:
        lower_priority()
    build = args.build or build_hash()
    csv_path = Path(args.csv)
    done = {(r["input"], r["bands"], r["k"], r["seed"], r["trainer"], r["batch_law"], r["epochs"])
            for r in read_rows(csv_path) if r["source"] == "run"}
    work = Path(args.work)
    for scene in args.scenes.split(","):
        sh3 = work / f"{scene}.sh3"
        if not sh3.exists():
            print(f"missing {sh3}", file=sys.stderr)
            return 1
        for k in args.k.split(","):
            for seed in args.seed.split(","):
                for bands in args.bands.split(","):
                    d = DIMS[bands]
                    jobs = []
                    if "lloyd" in args.trainers.split(","):
                        if (sh3.name, bands, k, seed, "lloyd", "-", str(args.lloyd_epochs)) not in done:
                            jobs.append(("lloyd", "auto", str(args.lloyd_epochs)))
                    if "emeans" in args.trainers.split(","):
                        for law in args.batch_law.split(","):
                            resolved = ("knee8" if d <= 16 else "knee") if law == "auto" else law
                            todo = [e for e in args.emeans_epochs.split(",")
                                    if (sh3.name, bands, k, seed, "emeans", resolved, e) not in done]
                            if todo:
                                jobs.append(("emeans", law, ",".join(todo)))
                    for trainer, law, epochs in jobs:
                        command = [str(Path(args.palettebench).resolve()), str(sh3), "--bands", bands, "--trainer", trainer, "--k", k,
                                   "--seed", seed, "--epochs", epochs, "--batch-law", law,
                                   "--threads", str(args.threads), "--label", args.label]
                        started = time.monotonic()
                        proc = subprocess.run(command, capture_output=True, text=True)
                        if proc.returncode != 0:
                            print(proc.stderr, file=sys.stderr)
                            return 1
                        reader = csv.DictReader(proc.stdout.splitlines())
                        rows = list(reader)
                        for row in rows:
                            row["build"] = build
                        append_rows(csv_path, list(reader.fieldnames or []) + ["build"], rows)
                        print(f"{scene:>16} d {d:>2} k {k:>5} seed {seed} {trainer:>6} {law:>5} e {epochs:<8}: "
                              f"{time.monotonic() - started:7.1f} s", flush=True)
    return 0


def mean(values) -> float:
    values = list(values)
    return sum(values) / len(values) if values else float("nan")


def summary(args) -> int:
    rows = read_rows(Path(args.csv))
    # Last row wins for any duplicate (a Lloyd call that was interrupted and rerun repeats its trace).
    runs: dict[tuple, dict] = {}
    for r in rows:
        key = (r["input"], r["bands"], int(r["k"]), int(r["seed"]), r["trainer"], r["batch_law"], r["source"],
               int(r["epochs"] if r["source"] == "run" else r["epochs_run"]))
        runs[key] = r

    def get(scene, bands, k, seed, trainer, law, source, epochs):
        return runs.get((scene, bands, k, seed, trainer, law, source, epochs))

    cases = sorted({(key[0], key[1], key[2]) for key in runs}, key=lambda c: (c[0], DIMS[c[1]], c[2]))
    table: list[dict] = []
    for scene, bands, k in cases:
        seeds = sorted({key[3] for key in runs if key[:3] == (scene, bands, k) and key[4] == "lloyd"
                        and key[6] == "run"})
        if not seeds:
            continue
        ref = {s: get(scene, bands, k, s, "lloyd", "-", "run", 25) for s in seeds}
        ref = {s: r for s, r in ref.items() if r is not None}
        if not ref:
            continue
        loss_ref = {s: float(r["mse"]) for s, r in ref.items()}
        count = int(next(iter(ref.values()))["count"])
        lloyd_pairs = 25 * count * k
        variance = float(next(iter(ref.values()))["variance"])
        energy = float(next(iter(ref.values()))["energy"])
        line = {"scene": scene.removesuffix(".sh3"), "d": DIMS[bands], "k": k, "seeds": len(ref),
                "count": count, "fvu_l25": mean(loss_ref.values()) / variance,
                "signal_levels": levels(energy), "err_l25_levels": levels(mean(loss_ref.values())),
                "dead_l25": mean(int(r["dead"]) for r in ref.values())}
        for e in (3, 10):
            ratios = [float(t["mse"]) / loss_ref[s] for s in ref
                      if (t := get(scene, bands, k, s, "lloyd", "-", "trace", e)) is not None]
            line[f"lloyd{e}"] = mean(ratios)
        laws = sorted({key[5] for key in runs if key[:3] == (scene, bands, k) and key[4] == "emeans"})
        for law in laws:
            for e in (1, 2, 3, 5):
                rs = [(s, get(scene, bands, k, s, "emeans", law, "run", e)) for s in ref]
                ratios = [float(r["mse"]) / loss_ref[s] for s, r in rs if r is not None]
                if not ratios:
                    continue
                tag = f"em{e}" + ("" if law == ("knee8" if DIMS[bands] <= 16 else "knee") else f"_{law}")
                line[tag] = mean(ratios)
                line[tag + "_worst"] = max(ratios)
                line[tag + "_work"] = mean(int(r["pairs"]) for _, r in rs if r is not None) / lloyd_pairs
                line[tag + "_dead"] = mean(int(r["dead"]) for _, r in rs if r is not None)
                line[tag + "_batch"] = int(next(r for _, r in rs if r is not None)["batch"])
                line[tag + "_levels"] = levels(mean(float(r["mse"]) for _, r in rs if r is not None))
                if e == 3:
                    eq = [float(r["mse"]) / float(t["mse"]) for s, r in rs if r is not None
                          and (t := get(scene, bands, k, s, "lloyd", "-", "trace", 3)) is not None]
                    line[tag + "_vs_lloyd3"] = mean(eq)
        table.append(line)

    def f(v, fmt="{:.3f}"):
        return "-" if v is None or v != v else fmt.format(v)

    if args.markdown:
        print("| Scene | d | k | Lloyd-3 | Lloyd-10 | e-means-1 | e-means-2 | **e-means-3** | e-means-5 | "
              "e-means-3 / Lloyd-3 | Unused L-25 / e-3 | Lloyd-25 loss / variance | "
              "Band RMS / palette error L-25, e-3 (levels) |")
        print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for t in table:
            print(f"| {t['scene']} | {t['d']} | {t['k']:,} | {f(t.get('lloyd3'))} | {f(t.get('lloyd10'))} | "
                  f"{f(t.get('em1'))} | {f(t.get('em2'))} | **{f(t.get('em3'))}** | {f(t.get('em5'))} | "
                  f"{f(t.get('em3_vs_lloyd3'))} | {f(t['dead_l25'], '{:.0f}')} / {f(t.get('em3_dead'), '{:.0f}')} | "
                  f"{f(t['fvu_l25'], '{:.4f}')} | {f(t['signal_levels'], '{:.1f}')} / "
                  f"{f(t['err_l25_levels'], '{:.2f}')}, {f(t.get('em3_levels'), '{:.2f}')} |")
        extra = [t for t in table if any(key.startswith("em3_knee") for key in t)]
        if extra:
            print("\n| Scene | d | k | e-means-3, reference law (batch) | e-means-3, other law (batch) |")
            print("|---|---|---|---|---|")
            for t in extra:
                other = next(key for key in t if key.startswith("em3_knee") and key.count("_") == 1)
                print(f"| {t['scene']} | {t['d']} | {t['k']:,} | {f(t.get('em3'))} ({t.get('em3_batch')}) | "
                      f"{f(t[other])} ({t.get(other + '_batch')}, {other.split('_')[1]}) |")
        return 0
    for t in table:
        print(f"\n{t['scene']} d {t['d']} k {t['k']} ({t['seeds']} seeds, {t['count']:,} vectors): "
              f"Lloyd-25 loss / variance {t['fvu_l25']:.4f}, unused {t['dead_l25']:.0f}; band RMS "
              f"{t['signal_levels']:.1f} levels, Lloyd-25 palette error {t['err_l25_levels']:.2f} levels")
        print(f"  Lloyd-3 {f(t.get('lloyd3'))}  Lloyd-10 {f(t.get('lloyd10'))}")
        for key in sorted(k for k in t if k.startswith("em") and k.count("_") <= 1 and not k.endswith(
                ("_worst", "_work", "_dead", "_batch", "_levels"))):
            if key.endswith("_vs_lloyd3"):
                continue
            print(f"  {key:>12} {f(t[key])} worst {f(t.get(key + '_worst'))} work {f(t.get(key + '_work'))} "
                  f"unused {f(t.get(key + '_dead'), '{:.0f}')} batch {t.get(key + '_batch')} "
                  f"error {f(t.get(key + '_levels'), '{:.2f}')} lv"
                  + (f"  vs Lloyd-3 {f(t.get(key + '_vs_lloyd3'))}" if key + "_vs_lloyd3" in t else ""))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("dump")
    p.add_argument("--palettebench", required=True)
    p.add_argument("--scene", action="append", required=True, help="name=path (repeatable)")
    p.add_argument("--work", required=True)
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=dump)
    p = sub.add_parser("run")
    p.add_argument("--palettebench", required=True)
    p.add_argument("--work", required=True)
    p.add_argument("--scenes", required=True, help="comma-separated names of <work>/<name>.sh3, run in this order")
    p.add_argument("--k", default="4096")
    p.add_argument("--seed", default="1,2,3")
    p.add_argument("--bands", default="1,2,3,123")
    p.add_argument("--trainers", default="lloyd,emeans")
    p.add_argument("--lloyd-epochs", type=int, default=25)
    p.add_argument("--emeans-epochs", default="1,2,3,5")
    p.add_argument("--batch-law", default="auto", help="auto,knee,knee8 (e-means only)")
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--label", default="laptop-4t-idle")
    p.add_argument("--low-priority", action="store_true")
    p.add_argument("--build", default="")
    p.add_argument("--csv", required=True)
    p.set_defaults(fn=run)
    p = sub.add_parser("summary")
    p.add_argument("csv")
    p.add_argument("--markdown", action="store_true")
    p.set_defaults(fn=summary)
    args = parser.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
