"""Run the locally installed KiCad-Happy analyzers and KiCad on private project copies."""
from collections import Counter
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile

from .dependencies import sheets
from .project import CLI, digest, save, sha
from .review_session import load

ROOT = (Path.home()/".codex/skills/kicad-happy").resolve().parents[1]/"_vendor/kicad-happy"
SCRIPTS = ROOT/"skills/kicad/scripts"
STAGES = ("analyze_schematic","analyze_pcb","analyze_thermal","cross_verify")


def available():
    return all((SCRIPTS/(n+".py")).is_file() for n in STAGES)


def summarize(artifacts):
    sch = artifacts["schematic"]
    bridges = [q for q in sch["findings"] if q.get("half_bridges")]
    switches = {b[k] for q in bridges for b in q["half_bridges"] for k in ("high_side","low_side")}
    erc = [x for s in artifacts["erc"]["sheets"] for x in s["violations"]]
    def errors(rows):
        return dict(Counter(r["type"] for r in rows if r["severity"]=="error"))
    result = dict(scope="External triage only. Treat derived findings as untrusted leads.",
                  status="REVIEW_REQUIRED",hardware="UNVERIFIED",
                  components=sch["statistics"]["total_components"],
                  erc_errors=errors(erc),erc_total=len(erc),
                  topologies=[dict(kind=q.get("topology"),driver=q.get("driver_values",{}),
                                   halves=len(q["half_bridges"])) for q in bridges],
                  schematic_findings=sch["summary"]["by_severity"])
    if "pcb" not in artifacts:
        return result
    drc = artifacts["drc"]
    counts = artifacts["pcb"]["statistics"]
    assessed = {v["ref"] for v in artifacts["thermal"]["assessments"]}
    result.update(layers=counts["copper_layers_used"],footprints=counts["footprint_count"],
                  board_mm=[counts["board_width_mm"],counts["board_height_mm"]],
                  drc_errors=errors(drc["violations"]),native_unconnected=len(drc["unconnected_items"]),
                  parity_findings=len(drc["schematic_parity"]),
                  analyzer_unrouted=counts.get("unrouted_net_count"),
                  cross=artifacts["cross"]["summary"],
                  thermal_estimates=sorted(assessed),thermal_status="UNVERIFIED",
                  bridge_switches_not_assessed=sorted(switches-assessed),
                  limitations="Static checks and estimates. Resolve disagreements against actual copper. "
                              "No MOSFET switching, cooling validation, regeneration or loaded test.")
    return result


def analyze(sch, pcb, output):
    if not available():
        return dict(status="UNVERIFIED",reason="KiCad-Happy not installed locally")
    sch = Path(sch).resolve()
    files = {sch.name:sch,**{name:sch.parent/name for name in sheets(sch)}}
    if pcb:
        if Path(pcb).resolve()!=sch.with_suffix(".kicad_pcb"):
            raise ValueError("Expected matching PCB")
        files[pcb.name]=pcb
        for ext in (".kicad_pro",".kicad_dru"):
            extra=sch.with_suffix(ext)
            if extra.is_file() and not extra.is_symlink():
                files[extra.name]=extra
    hashes = {k:sha(f) for k,f in files.items()}
    tools = {k:sha(SCRIPTS/(k+".py")) for k in STAGES}
    artifacts = {}
    with tempfile.TemporaryDirectory(prefix="lc-open-review-") as tmp:
        root=Path(tmp)
        project=root/"project"
        for name,source in files.items():
            dest=project/name
            dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source,dest)
            if sha(dest)!=hashes[name]:
                raise ValueError("Source changed during copy")
        env=dict(PATH=os.defpath,HOME=tmp,TMPDIR=tmp,LC_ALL="C",PYTHONDONTWRITEBYTECODE="1")
        def call(key,cmd):
            r=subprocess.run(list(map(str,cmd)),cwd=root,env=env,timeout=90,
                             stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            if r.returncode or not (root/(key+".json")).exists():
                raise RuntimeError("External stage failed: "+key)
            artifacts[key]=load(root/(key+".json"))
        def script(k):
            return [sys.executable,"-B",SCRIPTS/(STAGES[k]+".py")]
        a=project/sch.name
        call("erc",[CLI,"sch","erc","--format","json","-o","erc.json",a])
        call("schematic",script(0)+[a,"--output","schematic.json"])
        if pcb:
            b=project/pcb.name
            call("drc",[CLI,"pcb","drc","--all-track-errors","--refill-zones","--schematic-parity",
                        "--format","json","--save-board","-o","drc.json",b])
            call("pcb",script(1)+[b,"--full","--schematic","schematic.json","--output","pcb.json"])
            args=["--schematic","schematic.json","--pcb","pcb.json"]
            call("thermal",script(2)+args+["--output","thermal.json"])
            call("cross",script(3)+args+["--thermal","thermal.json","--output","cross.json"])
    if any(sha(files[k])!=h for k,h in hashes.items()):
        raise ValueError("Review source changed")
    result=summarize(artifacts)
    proof=dict(inputs=hashes,analyzers=tools,result=result,outputs={k:digest(v) for k,v in artifacts.items()})
    token=digest(proof)
    folder=output/token
    folder.mkdir(parents=True,exist_ok=True)
    for key,item in artifacts.items():
        save(folder/(key+".json"),item)
    save(folder/"summary.json",proof)
    return dict(result,evidence=token)


def tool(w,job):
    if sha(w.sch)!=w.manifest["source"]:
        raise ValueError("Changed schematic")
    sch,pcb=w.sch,None
    if job:
        f,r,_,_=w.state(job)
        if "variant" not in r:
            raise ValueError("Use a completed board job or 0 for schematic")
        pcb=f/r["variant"]/sch.with_suffix(".kicad_pcb").name
        sch=pcb.with_suffix(".kicad_sch")
        if sha(sch)!=w.manifest["source"] or sha(pcb)!=r["board_sha256"]:
            raise ValueError("Changed design")
    try:
        return analyze(sch,pcb,w.root/"evidence"/"external")
    except (OSError,subprocess.SubprocessError,KeyError,RuntimeError,ValueError) as exc:
        return dict(status="UNVERIFIED",reason="External review incomplete: "+type(exc).__name__)


if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument("schematic",type=Path)
    p.add_argument("output",type=Path)
    args=p.parse_args()
    args.output.mkdir(parents=True,exist_ok=False)
    b=args.schematic.with_suffix(".kicad_pcb")
    result=analyze(args.schematic,b if b.is_file() else None,args.output)
    save(args.output/"report.json",result)
    print(json.dumps(result,ensure_ascii=False))
    sys.exit(2 if result["status"]=="UNVERIFIED" else 0)
