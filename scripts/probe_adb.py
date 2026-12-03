#!/usr/bin/env python3
"""Run the conformance probe on any phone reachable by adb and record its matrix row.

For a lab phone behind an adb bridge (Samsung Remote Test Lab's rdb: the phone appears as
localhost:<port>) or a local phone: install the debug APK, start ProbeActivity, wait for
"conformance: done" in logcat, pull report.json + PNGs and the logcat, uninstall (lab phones are
shared), then append the row with scripts/probe_matrix.py. Python passes arguments to adb
unchanged, so Git Bash's path rewriting (/sdcard -> C:/Program Files/Git/...) cannot interfere.

Usage:
  python scripts/probe_adb.py --serial localhost:<port> --source "Samsung Remote Test Lab" \
      --out <dir> --exe build/render/Release/pocketsplat-probe.exe --workdir <scratch dir> [--dry-run]

Never point it at a personal phone without the owner's OK: it installs over the app with the
debug signature (fails if the release build is installed) and uninstalls afterwards unless
--keep-app is given.
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

PACKAGE = "com.pocketsplat.app"
ACTIVITY = f"{PACKAGE}/.ProbeActivity"
DEVICE_DIR = f"/storage/emulated/0/Android/data/{PACKAGE}/files/probe"
DEFAULT_APK = "android/app/build/outputs/apk/debug/app-debug.apk"


def adb(serial: str, *args: str, check: bool = True, timeout: float = 600) -> str:
    result = subprocess.run(["adb", "-s", serial, *args], capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=timeout)
    if check and result.returncode != 0:
        raise RuntimeError(f"adb {' '.join(args)} failed: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--serial", required=True, help="adb serial, e.g. localhost:7001 (lab bridge)")
    parser.add_argument("--apk", default=DEFAULT_APK)
    parser.add_argument("--out", required=True, help="local folder for report.json, PNGs, logcat")
    parser.add_argument("--source", required=True, help="where it ran, for the matrix row")
    parser.add_argument("--exe", required=True, help="pocketsplat-probe on this machine (reference)")
    parser.add_argument("--workdir", required=True, help="scratch dir for reference renders")
    parser.add_argument("--scene", default="data/raw/hornedlizard.spz")
    parser.add_argument("--timeout", type=float, default=240, help="seconds to wait for the probe")
    parser.add_argument("--keep-app", action="store_true", help="do not uninstall afterwards")
    parser.add_argument("--no-logcat", action="store_true",
                        help="never read logcat (Samsung's rdb bridge dropped the link on logcat dumps "
                             "twice, 2026-12-03); wait for report.json instead")
    parser.add_argument("--collect-only", action="store_true",
                        help="the probe already ran: only pull the files, uninstall and record the row")
    parser.add_argument("--dry-run", action="store_true", help="print the matrix row, do not append")
    args = parser.parse_args()

    serial = args.serial
    # A lab bridge (Samsung's rdb) registers the phone with adb itself; a second `adb connect`
    # to it broke the link (2026-12-03), so connect only when adb does not list the serial yet.
    listed = subprocess.run(["adb", "devices"], capture_output=True, text=True, timeout=30).stdout
    if serial not in listed and (serial.startswith("localhost:") or serial.startswith("127.0.0.1:")):
        subprocess.run(["adb", "connect", serial], capture_output=True, text=True, timeout=60)
    model = adb(serial, "shell", "getprop", "ro.product.model", timeout=60).strip()
    soc = adb(serial, "shell", "getprop", "ro.soc.model", check=False, timeout=60).strip()
    print(f"device: {model} (soc {soc or '?'})")

    if not args.collect_only:
        print("installing", args.apk)
        adb(serial, "install", "-r", "-g", args.apk)
        if not args.no_logcat:
            adb(serial, "logcat", "-c", check=False, timeout=60)
        adb(serial, "shell", "am", "start", "-n", ACTIVITY, timeout=60)
    deadline = time.time() + args.timeout
    log = ""
    done = False
    while time.time() < deadline:
        time.sleep(5)
        if args.no_logcat:
            # Only short outputs: wait for the report file the activity writes at the end.
            listing = adb(serial, "shell", "ls", DEVICE_DIR + "/report.json", check=False, timeout=60)
            done = "No such file" not in listing and "report.json" in listing
        else:
            log = adb(serial, "logcat", "-d", "-s", "PocketSplat:V", check=False, timeout=60)
            done = "conformance: done" in log
        if done:
            break
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "logcat.txt").write_text(log, encoding="utf-8")
    print("probe finished" if done else f"probe did not finish within {args.timeout:.0f} s (logcat saved)")
    if done:
        adb(serial, "pull", DEVICE_DIR + "/.", str(out))
    if not args.keep_app:
        adb(serial, "uninstall", PACKAGE, check=False, timeout=120)
        print("uninstalled")
    if not (out / "report.json").exists() and "conformance-json" not in log:
        print("no report: see", out / "logcat.txt")
        return 1

    cmd = [sys.executable, str(Path(__file__).parent / "probe_matrix.py"), "--report-dir", str(out),
           "--exe", args.exe, "--workdir", args.workdir, "--scene", args.scene,
           "--source", f"{args.source} ({model})"]
    if not (out / "report.json").exists():
        cmd += ["--logcat", str(out / "logcat.txt")]
    if args.dry_run:
        cmd.append("--dry-run")
    return subprocess.run(cmd).returncode


if __name__ == "__main__":
    sys.exit(main())
