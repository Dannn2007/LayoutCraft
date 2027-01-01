"""Opt-in fixed-layout CLI. Input must be a clean, two-layer KiCad project."""
import argparse, concurrent.futures, hashlib, json, os, shutil, subprocess, sys, time
from pathlib import Path
from .acceptance import read, write, judge, lost_pairs, complete

SRC=Path(__file__).resolve().parent
KICAD=Path("/Applications/KiCad/KiCad.app/Contents")
PYK=os.getenv("KICAD_PYTHON",str(KICAD/"Frameworks/Python.framework/Versions/Current/bin/python3"))
ENV={**os.environ,"KC":os.getenv("KC",str(KICAD/"MacOS/kicad-cli")),
     "VECLIB_MAXIMUM_THREADS":"1","OPENBLAS_NUM_THREADS":"1","OMP_NUM_THREADS":"1",
     "PYTHONDONTWRITEBYTECODE":"1"}


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def sources():
    files=[*SRC.rglob("*.py"), *SRC.rglob("*.hpp"), *SRC.rglob("*.cpp"), SRC.parent/"patch_board.py"]
    return {str(p.relative_to(SRC.parent)):sha(p) for p in sorted(files)}


def run(args):
    if not __debug__ or ENV.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Requires validation assertions")
    start=time.monotonic()
    entry=args.board.resolve(strict=True);source=entry.parent
    config=read(args.profile)
    project=entry.with_suffix(".kicad_pro")
    if sha(entry)!=config["input_sha256"] or sha(project)!=config["project_sha256"]:
        raise ValueError("Board/profile mismatch. Prepare a matching fixed-layout profile.")
    if entry.with_suffix(".kicad_dru").exists():
        raise ValueError("Custom rules require a corresponding geometry adapter")
    out=args.out.resolve()
    out.mkdir(parents=True,exist_ok=False)
    inp=out/"input";inp.mkdir()
    for f in [entry,project,*source.glob("*.kicad_sch")]:
        shutil.copyfile(f,inp/f.name)
    if (source/"License-CERN-OHL-P").is_file():
        shutil.copyfile(source/"License-CERN-OHL-P",inp/"License-CERN-OHL-P")
    write(out/"profile.json",config)
    seeds=[args.seed+i*7919 for i in range(args.attempts)]
    manifest=dict(seeds=seeds,rounds=args.rounds,seconds_per_worker=args.seconds,
                  profile_sha256=sha(args.profile),sources=sources(),
                  inputs={p.name:sha(p) for p in inp.iterdir()},
                  objective=["maximum connected","minimum opens","minimum worst phase ratio","vias","length"],
                  release_limit=3, historical_paths=False, automatic=True)
    write(out/"frozen.json",manifest)

    def call(cmd,label,timeout=150):
        with (out/(label+".log")).open("a") as log, (out/(label+".err")).open("a") as err:
            subprocess.run(list(map(str,cmd)),cwd=out,env=ENV,stdout=log,stderr=err,
                           timeout=timeout,check=True)
    def py(module,*extra,label):
        call([sys.executable,SRC/(module+".py"),*extra],label,240)

    for program in ("kernel","audit"):
        call([os.environ.get("CXX","clang++"),"-std=c++17","-O3","-Wall",
              SRC/"native"/(program+".cpp"),"-o",program],"build")
    call([PYK,SRC/"adapter.py","input"],"inspect")
    py("margin",label="preflight")
    py("phase","input",label="sheet")
    base=read(inp/"status.json");baseline=read(inp/"phase.json")
    isolated=read(out/"isolation.json")
    print("start",base["connected"],base["multi"],"isolated", [r["pad"] for r in isolated],flush=True)
    write(out/"model.json",dict(grid=sha(out/"fixed.bin"),terminals=sha(out/"pins.json"),
          isolation=sha(out/"isolation.json"),protection_recession_mm=float((out/"margin.txt").read_text())))
    def search(j):
        merge=j==-1
        label="recombined" if merge else f"start-{j:02d}"
        d=out/label;d.mkdir()
        if merge:
            (d/"inputs.txt").write_text("".join(d0+"\n" for d0 in valid))
        try:
            call(["./kernel",label,seeds[j] if not merge else args.seed+271,0 if merge else args.rounds,args.seconds],
                 label+"/grow",args.seconds+65)
            py("geometry",label,label=label+"/verify")
            e=read(d/"engine.json")
            print(label,e,flush=True)
            return label
        except (subprocess.SubprocessError,OSError) as exc:
            write(d/"rejected.json",dict(error=str(exc)))
            print("reject",label,str(exc),flush=True)
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.parallel) as pool:
        valid=[d for d in pool.map(search,range(len(seeds))) if d]
    if len(valid)>1:
        merge=search(-1)
        if merge:valid.append(merge)
    # Independent refill and comparison for every intermediate commit, not just the winner.
    decisions=[]; winner=None; best=None
    for d in valid:
        steps=read(out/d/"engine.json")["committed"]
        snapshots=[d+"/snap-"+str(i) for i in range(steps+1)]
        try:
            call([PYK,SRC/"adapter.py",*snapshots],d+"/readback",180)
            py("phase",*snapshots,label=d+"/sheet")
        except (subprocess.SubprocessError,OSError) as exc:
            decisions.append(dict(candidate=d,reason=str(exc),accepted=False))
            continue
        before=read(inp/"physical.json")
        for snap in snapshots:
            here=out/snap
            r=read(here/"status.json");phase=read(here/"phase.json");after=read(here/"physical.json")
            lost=lost_pairs(before,after)
            score,issues=judge(r,phase,baseline,config["phases"],lost)
            if not issues:
                before=after
                if best is None or score<best:
                    best=score;winner=snap
            decisions.append(dict(candidate=snap,score=score,reason=issues,accepted=not issues,lost=lost))
            print("checked",snap,r["connected"],r["opens"],issues,flush=True)
    write(out/"ranking.json",decisions)
    if sources()!=manifest["sources"] or sha(entry)!=config["input_sha256"] or sha(project)!=config["project_sha256"]:
        raise RuntimeError("Source or input changed while running")
    if any(sha(inp/n)!=h for n,h in manifest["inputs"].items()):
        raise RuntimeError("Staged input changed while running")
    if not winner:
        write(out/"result.json",dict(state="REJECTED",complete=False,committed=False))
        return 2
    pick=out/winner
    final=read(pick/"status.json")
    solved=complete(final)
    if solved and isolated:
        raise RuntimeError("Physical connectivity contradicts enclosure certificate; stop for audit")
    result=dict(state="CONNECTED" if solved else "PARTIAL",complete=solved,winner=winner,
                source=base,status=final,isolated=[dict(net=w["net"],pad=w["pad"],rule=w["rule"]) for w in isolated],
                trials=[dict(name=d,engine=read(out/d/"engine.json"),audit=read(out/d/"validation.json")) for d in valid],
                planned_starts=len(seeds),rejected_workers=len(seeds)+(len(valid)>1)-len(valid),
                total_seconds=time.monotonic()-start,production_approved=False)
    write(out/"result.json",result)
    dest=out/"candidate";dest.mkdir()
    for f in pick.iterdir():
        if f.suffix in {".kicad_pro",".kicad_sch",".kicad_pcb"} or f.name in {"nets.csv","status.json","phase.json","check.json"}:
            shutil.copyfile(f,dest/f.name)
    if (inp/"License-CERN-OHL-P").exists():shutil.copyfile(inp/"License-CERN-OHL-P",dest/"License-CERN-OHL-P")
    assert sha(dest/entry.name)==final["sha256"]
    print(result["state"],winner,final["connected"],"of",final["multi"],"opens",final["opens"],flush=True)
    return 0 if solved else 3


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board",type=Path)
    parser.add_argument("--profile",required=True,type=Path)
    parser.add_argument("--out",required=True,type=Path)
    parser.add_argument("--attempts",type=int,default=6)
    parser.add_argument("--seed",type=int,default=20261231)
    parser.add_argument("--rounds",type=int,default=52)
    parser.add_argument("--parallel",type=int,default=3)
    parser.add_argument("--seconds",type=int,default=72)
    args=parser.parse_args()
    if not (1<=args.attempts<=12 and 1<=args.rounds<=120 and 1<=args.parallel<=4 and 5<=args.seconds<=900):
        parser.error("Use 1–12 attempts, 1–120 rounds, 1–4 workers and 5–900 seconds per worker")
    return run(args)


if __name__=="__main__":
    sys.exit(main())
