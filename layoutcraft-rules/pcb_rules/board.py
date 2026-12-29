"""Collect fresh evidence on copies. No write operations on the user's design."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import shutil
import sys
import tempfile
from .catalog import file_hash, digest

KC=Path("/Applications/KiCad/KiCad.app/Contents")
CLI=os.getenv("KICAD_CLI") or shutil.which("kicad-cli") or str(KC/"MacOS/kicad-cli")
PY=os.getenv("KICAD_PYTHON",str(KC/"Frameworks/Python.framework/Versions/Current/bin/python3"))

def call(args):
    env={**os.environ,"PYTHONDONTWRITEBYTECODE":"1"}
    p=subprocess.run(args,text=True,capture_output=True,env=env,timeout=120)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout)[-800:])
    return p.stdout

def collect(src):
    src=Path(src).resolve()
    if src.suffix!=".kicad_pcb" or not src.is_file(): raise ValueError("Expected a .kicad_pcb file")
    context=[src]+[src.with_suffix(s) for s in (".kicad_sch",".kicad_pro",".kicad_dru")]
    context+=[src.parent/t for t in ("fp-lib-table","sym-lib-table")]
    context+=[f for f in src.parent.glob("*.pretty/*.kicad_mod") if not f.is_symlink()]
    context=[p for p in context if p.is_file()]
    hashes={str(p.relative_to(src.parent)):file_hash(p) for p in context}
    with tempfile.TemporaryDirectory(prefix="layoutcraft-read-") as root:
        temp=Path(root)
        for f in context:
            target=temp/f.relative_to(src.parent)
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(f,target)
            if file_hash(target)!=hashes[str(f.relative_to(src.parent))]: raise ValueError("Input changed during snapshot")
        pcb=temp/src.name
        sch=pcb.with_suffix(".kicad_sch")
        parity=sch.is_file() and "(sheet " not in sch.read_text(encoding="utf8")
        report=temp/"native.json"
        args=[CLI,"pcb","drc","--all-track-errors","--format","json","--refill-zones","--save-board",
              "-o",str(report)]
        if parity: args.append("--schematic-parity")
        call(args+[str(pcb)])
        data=json.loads(report.read_text())
        if not all(isinstance(data.get(k),list) for k in ("violations","unconnected_items","schematic_parity")):
            raise ValueError("Unexpected DRC report schema")
        geo=json.loads(call([PY,"-B",str(Path(__file__).with_name("extract.py")),str(pcb)]))
        if not geo["parts"] or not geo["pads"]: raise ValueError("No placed devices with pads")
        geo.update(native=data,parity=parity,hashes=hashes,original=hashes[src.name],
                   basis=digest(hashes),refilled=file_hash(pcb),name=src.name)
    for f in context:
        if file_hash(f)!=hashes[str(f.relative_to(src.parent))]: raise ValueError("Source changed during audit")
    return geo
