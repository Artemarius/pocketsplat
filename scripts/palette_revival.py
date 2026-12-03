#!/usr/bin/env python3
"""e-means dead-cluster revival: v1 against v2 against none (Phase 13; docs/sh1-palette-research.md §3.2).

Desktop study on the Phase B SH 1 dumps (<work>/<scene>.sh1, scripts/palette_trainers.py dump). The
d-generic e-means of tools/palettebench/palette_nd.h runs with each revival (--revival v1,v2,off):
v1 is splatcore's trainer bit for bit, v2 the paper's v2 revival, off none. v2 and off share the
initialisation and every shuffle; v1 draws its donors from the shared stream, so its batches differ
after its first revival, and v1-against-v2 differences are read against the seed spread.

  run      per scene, k and seed: e-means (3 epochs) with the three revivals in one palettebench call
           (--lloyd: also one Lloyd-25 per scene and k, first seed). Appends to --csv; combinations
           already there are skipped, so an interrupted run resumes. --low-priority: idle priority.
  summary  per scene and k (shipping k marked *): loss against Lloyd-25, the arms against v1 (seed
           mean and spread) for the loss and the per-splat error tail (p99, p99.9), unused entries,
           near-duplicates, revivals; --markdown prints the tables for the doc.
           Lloyd-25 comes from --lloyd-csv as well: Phase B's Hamerly-25 rows
           (palette-trainers-1cdd4cc-2026-11-19.csv, same dumps, 4 threads, no cap) are Lloyd-25 bit for
           bit, and our v1 arm reproduces Phase B's e-means-3 rows exactly (museum1 k 4,096 seed 1:
           same loss, same 1,164 revivals).

Losses, tails, counts and pairs do not depend on the machine; laptop wall times are indicative only
(CLAUDE.md §7).

Usage:
  python scripts/palette_revival.py run --palettebench build/tools/palettebench/Release/palettebench.exe \\
      --work bench-out/palette/sh1 --scenes museum1,hornedlizard,beetle,truck,giraffes_statue,stump \\
      --k 4096,16384 --seed 1,2,3 --threads 4 --low-priority --csv docs/benchmarks/palette-revival-<hash>-<date>.csv
  python scripts/palette_revival.py summary docs/benchmarks/palette-revival-<hash>-<date>.csv \
      --lloyd-csv docs/benchmarks/palette-trainers-1cdd4cc-2026-11-19.csv [--markdown]

stdlib only.
"""
import argparse
import csv
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from palette_ab import build_hash, lower_priority  # noqa: E402
from palette_dims import append_rows, levels, read_rows  # noqa: E402

ARMS = ("v1", "v2", "off")
EMEANS_EPOCHS = "3"
LLOYD_EPOCHS = "25"


def shipping_k(count: int) -> int:
    """splatcore::sh1_palette_for_count (ADR-0017 amendment): 16,384 up to 1 M splats, 4,096 above."""
    return 16384 if count <= 1_000_000 else 4096


def run(args) -> int:
    if args.low_priority:
        lower_priority()
    build = args.build or build_hash()
    csv_path = Path(args.csv)
    done = {(r["input"], r["k"], r["seed"], r["trainer"], r["revival"], r["epochs"])
            for r in read_rows(csv_path) if r["source"] == "run"}
    work = Path(args.work)
    exe = str(Path(args.palettebench).resolve())
    seeds = args.seed.split(",")
    jobs = []
    for scene in args.scenes.split(","):
        sh1 = work / f"{scene}.sh1"
        if not sh1.exists():
            print(f"missing {sh1}", file=sys.stderr)
            return 1
        for k in args.k.split(","):
            for seed in seeds:
                arms = [a for a in ARMS if (sh1.name, k, seed, "emeans", a, EMEANS_EPOCHS) not in done]
                if arms:
                    jobs.append((scene, sh1, k, seed, "emeans", EMEANS_EPOCHS, arms))
    if args.lloyd:
        for scene in args.scenes.split(","):
            sh1 = work / f"{scene}.sh1"
            for k in args.k.split(","):
                if (sh1.name, k, seeds[0], "lloyd", "-", LLOYD_EPOCHS) not in done:
                    jobs.append((scene, sh1, k, seeds[0], "lloyd", LLOYD_EPOCHS, ["v1"]))
    for scene, sh1, k, seed, trainer, epochs, arms in jobs:
        command = [exe, str(sh1), "--revival", ",".join(arms), "--trainer", trainer, "--k", k, "--seed", seed,
                   "--epochs", epochs, "--threads", str(args.threads), "--label", args.label]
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
        print(f"{scene:>16} k {k:>5} seed {seed} {trainer:>6} {','.join(arms):<10}: "
              f"{time.monotonic() - started:7.1f} s", flush=True)
    return 0


def mean(values) -> float:
    values = list(values)
    return sum(values) / len(values) if values else float("nan")


def summary(args) -> int:
    rows = [r for r in read_rows(Path(args.csv)) if r["source"] == "run"]
    refs = defaultdict(list)
    for r in rows:
        if r["trainer"] == "lloyd":
            refs[(r["input"], r["k"])].append(float(r["mse"]))
    for extra in args.lloyd_csv:
        for r in read_rows(Path(extra)):
            if (r.get("trainer") in ("lloyd", "hamerly") and r.get("epochs") == LLOYD_EPOCHS
                    and r.get("cap_per_entry", "0") == "0" and r.get("source", "run") == "run"):
                refs[(r["input"], r["k"])].append(float(r["mse"]))
    lloyd = {key: mean(v) for key, v in refs.items()}
    runs = defaultdict(dict)  # (input, k) -> {(arm, seed): row}
    for r in rows:
        if r["trainer"] == "emeans":
            runs[(r["input"], r["k"])][(r["revival"], r["seed"])] = r
    scenes = []
    for r in rows:
        if r["input"] not in scenes:
            scenes.append(r["input"])
    md = args.markdown

    def pct(values):
        """Seed mean and spread (min..max) of relative differences, in %."""
        values = [100.0 * v for v in values]
        return f"{mean(values):+.2f} ({min(values):+.2f}..{max(values):+.2f})" if values else "-"

    header = ["scene", "k", "arm", "loss / Lloyd-25", "loss vs v1 %", "p99 vs v1 %", "p99.9 vs v1 %",
              "p99.9 (levels)", "unused", "near-dup <0.1 / <0.25 med", "exact dup", "revived (first + later)",
              "v1 revived non-redundant"]
    if md:
        print("| " + " | ".join(header) + " |")
        print("|" + "---|" * len(header))
    else:
        print("  ".join(header))
    for scene in scenes:
        ks = sorted({k for (s, k) in runs if s == scene}, key=int)
        for k in ks:
            cell = runs[(scene, k)]
            seeds = sorted({seed for (_, seed) in cell}, key=int)
            count = int(next(iter(cell.values()))["count"])
            k_label = f"{int(k):,}" + ("*" if int(k) == shipping_k(count) else "")
            ref = lloyd.get((scene, k))
            for arm in ARMS:
                got = [cell[(arm, s)] for s in seeds if (arm, s) in cell]
                base = {s: cell[("v1", s)] for s in seeds if ("v1", s) in cell}
                if not got:
                    continue

                def rel(field):
                    return [float(cell[(arm, s)][field]) / float(base[s][field]) - 1.0
                            for s in seeds if (arm, s) in cell and s in base]

                loss_ref = f"{mean(float(g['mse']) for g in got) / ref:.4f}" if ref else "-"
                nd10 = mean(int(g["near_dup_10"]) for g in got)
                nd25 = mean(int(g["near_dup_25"]) for g in got)
                first = mean(int(g["revived_first"]) for g in got)
                later = mean(int(g["revived"]) - int(g["revived_first"]) for g in got)
                nonred = mean(int(g["v1_revived_nonredundant"]) for g in got) if arm == "v1" else None
                values = [scene.removesuffix(".sh1"), k_label, arm, loss_ref,
                          "-" if arm == "v1" else pct(rel("mse")),
                          "-" if arm == "v1" else pct(rel("err_p99")),
                          "-" if arm == "v1" else pct(rel("err_p999")),
                          f"{mean(levels(float(g['err_p999'])) for g in got):.2f}",
                          f"{mean(int(g['dead']) for g in got):.0f}",
                          f"{nd10:.0f} / {nd25:.0f}",
                          f"{mean(int(g['exact_dup']) for g in got):.0f}",
                          f"{first:.0f} + {later:.0f}",
                          "-" if nonred is None else f"{nonred:.0f}"]
                if md:
                    print("| " + " | ".join(values) + " |")
                else:
                    print("  ".join(values))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("run")
    p.add_argument("--palettebench", required=True)
    p.add_argument("--work", required=True)
    p.add_argument("--scenes", required=True, help="comma-separated names of <work>/<name>.sh1, run in this order")
    p.add_argument("--k", default="4096,16384")
    p.add_argument("--seed", default="1,2,3")
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--label", default="laptop-4t-idle")
    p.add_argument("--low-priority", action="store_true")
    p.add_argument("--lloyd", action="store_true", help="also run Lloyd-25 references (first seed)")
    p.add_argument("--build", default="")
    p.add_argument("--csv", required=True)
    s = sub.add_parser("summary")
    s.add_argument("csv")
    s.add_argument("--markdown", action="store_true")
    s.add_argument("--lloyd-csv", action="append", default=[],
                   help="more Lloyd-25 references (rows with trainer lloyd or hamerly, epochs 25, no cap)")
    args = parser.parse_args()
    return run(args) if args.command == "run" else summary(args)


if __name__ == "__main__":
    sys.exit(main())
