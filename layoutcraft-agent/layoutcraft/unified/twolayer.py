"""Opt-in, uniform-rule two-layer routing and independent KiCad readback."""

import argparse
from collections import Counter
import os
from pathlib import Path
import shutil
import subprocess
import time

from .__main__ import ENV, PYK, SRC, sha, sources
from .acceptance import read, write
from .two_grid import prepare
from . import electrical


def worker(action, *paths):
    env = dict(ENV, KICAD_CLI=ENV["KC"])
    with (paths[-1] / "worker.log").open("w") as log:
        subprocess.run(
            [PYK, SRC / "two_worker.py", action, *paths],
            env=env,
            check=True,
            timeout=120,
            stdout=log,
            stderr=subprocess.STDOUT,
        )


def inspect(source, folder, policy=None):
    project = source.with_suffix(".kicad_pro")
    if source.suffix != ".kicad_pcb" or source.with_suffix(".kicad_dru").exists():
        raise ValueError("Expected a KiCad board without custom rules")
    folder.mkdir()
    shutil.copyfile(source, folder / "board.kicad_pcb")
    shutil.copyfile(project, folder / "board.kicad_pro")
    worker("prepare", folder)
    if policy:
        geom = read(folder / "geometry.json")
        cfg = electrical.parse(policy, [n for n, pins in geom["pins"].items() if len(pins) > 1])
        write(folder / "electrical.json", cfg)
        prepare(folder, cfg["top_only"])
    else:
        prepare(folder)


def compile_kernel(exe):
    subprocess.run(
        [
            os.environ.get("CXX", "clang++"),
            "-std=c++17",
            "-O3",
            "-Wall",
            SRC / "native/kernel.cpp",
            "-o",
            exe,
        ],
        check=True,
        timeout=120,
    )


TOPOLOGY_MODES = {
    "off": "--two-layer",
    "exchange": "--exchange",
    "anticipate": "--anticipate",
    "local": "--local-trees",
    "joint": "--topology",
    "guarded": "--guarded-trees",
}


def search(folder, out, exe, seed, seconds, topology="joint"):
    flag = TOPOLOGY_MODES[topology]
    if not __debug__ or ENV.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Requires validation assertions")
    if not 4 <= seconds <= 3600 or not 0 <= seed < 2**32:
        raise ValueError("Invalid time budget or seed")
    out.mkdir()
    inputs = [
        "board.kicad_pcb",
        "board.kicad_pro",
        "geometry.json",
        "fixed.bin",
        "frame.json",
        "pins.json",
        "pins.txt",
        "policy.txt",
        "drc.json",
    ]
    if (folder / "electrical.json").exists():
        inputs.append("electrical.json")
    write(
        out / "manifest.json",
        dict(
            seed=seed,
            seconds=seconds,
            rounds=52,
            topology=topology,
            sources=sources(),
            kernel=sha(exe),
            inputs={p: sha(folder / p) for p in inputs},
        ),
    )
    t = time.monotonic()
    timed_out = False
    with (out / "grow.log").open("w") as log:
        try:
            subprocess.run(
                [exe, out, str(seed), "52", str(seconds - 2), flag],
                cwd=folder,
                env=ENV,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=seconds,
                check=True,
            )
        except subprocess.TimeoutExpired:
            timed_out = True
    elapsed = time.monotonic() - t
    # Ignore a possibly half-written file on timeout. The initial checkpoint
    # is closed before the event log is created.
    if timed_out and (out / "topology-started.txt").exists():
        choices = ["polished", "paths", "initial"]
    elif timed_out:
        choices = ["initial"] if (out / "events.csv").exists() else []
    else:
        choices = ["polished", "paths", "initial"]
        if (out / "topology.txt").is_file():
            choices.insert(0, "topology")
        if (out / "forest.txt").stat().st_size:
            (out / "extended.txt").write_bytes(
                (out / "polished.txt").read_bytes() + (out / "forest.txt").read_bytes()
            )
            choices.insert(0, "extended")
    names = [name for name, _ in read(folder / "pins.json")]
    split = (
        []
        if timed_out
        else [names[int(x) - 1] for x in (out / "separated.txt").read_text().split()]
    )
    return dict(
        sec=elapsed, timeout=timed_out, separated_on_grid=split, choices=choices, topology=topology
    )


def extra_vias(out):
    """Compare the two KiCad readbacks, including via transfers between nets."""

    def counts(name):
        return Counter(v[0] for v in read(out / name / "readback.json")["vias"])

    return dict(counts("topology") - counts("polished"))


def validate(folder, out, meta):
    seen, rows = set(), {}
    config = folder / "electrical.json"
    if (out / "manifest.json").is_file():
        expected = read(out / "manifest.json")["inputs"].get("electrical.json")
        if expected != (sha(config) if config.is_file() else None):
            raise ValueError("Electrical constraints changed during routing")
    for name in meta["choices"]:
        src = out / (name + ".txt")
        key = sha(src)
        if key in seen:
            continue
        seen.add(key)
        check = out / name
        check.mkdir()
        worker("verify", folder, src, check)
        row = rows[name] = read(check / "result.json")
        if config.exists():
            guard = electrical.whole(
                read(config), read(folder / "geometry.json"), read(check / "readback.json")
            )
            row["electrical"] = guard
            if not guard["passed"]:
                row.update(valid=False, success=False)
            write(check / "result.json", row)
        if row["success"] and name != "topology":
            break
    # A partial forest can win only on physical readback, never on tree count.
    eligible = [k for k, r in rows.items() if r["valid"]]

    # Never trade baseline connectivity, length, or clearance for fewer vias.
    # KiCad measures the final serialized geometry, independently of the grid.
    via_increases = {}
    if "topology" in eligible:
        new = rows["topology"]
        old = rows.get("polished")
        if old and meta.get("topology") in ("joint", "local", "guarded", "exchange", "anticipate"):
            via_increases = extra_vias(out)
        if (
            not new["success"]
            or new["new_warnings"]
            or (meta.get("topology") == "guarded" and via_increases)
            or (
                old
                and old["success"]
                and (new["mm"] > old["mm"] + 1e-6 or new["vias"] > old["vias"])
            )
        ):
            eligible.remove("topology")

    def rank(key):
        row = rows[key]
        return (-row["connected"], row["opens"], row["vias"], row["mm"])

    winner = min(eligible, key=rank, default=None)
    status = 2
    if winner:
        status = 0 if rows[winner]["success"] else 3
        dst = out / "candidate"
        dst.mkdir()
        for f in ["board.kicad_pcb", "board.kicad_pro", "drc.json", "readback.json"]:
            shutil.copyfile(out / winner / f, dst / f)
    result = dict(
        **meta,
        winner=winner,
        proposed_extra_vias=via_increases,
        checks=rows,
        status=status,
        success=status == 0,
        result=rows.get(winner),
    )
    write(out / "result.json", result)
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("board", type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--electrical", type=Path, help="JSON top_only and path_limits constraints")
    ap.add_argument("--seed", type=int, default=20261231)
    ap.add_argument("--seconds", type=float, default=45)
    ap.add_argument(
        "--topology",
        choices=TOPOLOGY_MODES,
        default="joint",
        help="Early joint reservations (anticipate), joint tree search, guarded per-net via caps, local alternatives only, or disabled",
    )
    args = ap.parse_args()
    job = route_board(
        args.board,
        args.out,
        read(args.electrical) if args.electrical else {},
        args.seed,
        args.seconds,
        args.topology,
    )
    print(args.out / "run" / "result.json", job["winner"], job["result"])
    return job["status"]


def route_board(board, out_dir, policy, seed=20261231, seconds=45, topology="joint"):
    root = Path(out_dir).resolve()
    root.mkdir(parents=True)
    folder, exe, out = root / "input", root / "kernel", root / "run"
    inspect(Path(board).resolve(strict=True), folder, policy)
    compile_kernel(exe)
    meta = search(folder, out, exe, seed, seconds, topology)
    return validate(folder, out, meta)


if __name__ == "__main__":
    raise SystemExit(main())
