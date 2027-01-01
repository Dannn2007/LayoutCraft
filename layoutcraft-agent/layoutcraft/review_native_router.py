"""Isolated optional FreeRouting first pass. Run under KiCad Python on a scratch copy."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess


def main():
    import pcbnew as pcb
    parser=argparse.ArgumentParser()
    parser.add_argument("folder",type=Path)
    parser.add_argument("--passes",type=int,default=20)
    args=parser.parse_args()
    if not 1<=args.passes<=200:parser.error("Use 1..200 passes")
    dest=args.folder.resolve()
    dest.mkdir(exist_ok=False)
    path=Path("input.kicad_pcb")
    sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    origin=sha(path)
    for suffix in (".kicad_pcb",".kicad_pro",".kicad_dru"):
        item=path.with_suffix(suffix)
        if item.is_file():shutil.copyfile(item,dest/item.name)
    board=pcb.LoadBoard(str(dest/path.name))
    if not pcb.ExportSpecctraDSN(board,str(dest/"seed.dsn")):raise RuntimeError("Export failed")
    java,jar=os.environ["FREEROUTING_JAVA"],os.environ["FREEROUTING_JAR"]
    args=[java,"-XX:ActiveProcessorCount=2","-Xmx1750m","-Djava.awt.headless=true",
          "-Dhttp.proxyHost=127.0.0.1","-Dhttp.proxyPort=9","-Dhttps.proxyHost=127.0.0.1",
          "-Dhttps.proxyPort=9","-jar",jar,"-de","seed.dsn","-do","result.ses",
          "-mp",str(args.passes),"-mt","1","-dct","--gui.enabled=false",
          "--api_server.enabled=false","--mcp_server.enabled=false","--profile.allow_telemetry=false",
          "--usage_and_diagnostic_data.disable_analytics=true","--user_data_path="+str(dest/"profile")]
    with (dest/"router.log").open("w") as log:
        subprocess.run(args,cwd=dest,stdout=log,stderr=subprocess.STDOUT,timeout=600,check=True)
    if not pcb.ImportSpecctraSES(board,str(dest/"result.ses")):raise RuntimeError("Import failed")
    target=dest/"candidate.kicad_pcb"
    if sha(path)!=origin or not pcb.SaveBoard(str(target),board):raise RuntimeError("Stale input or write failed")
    record=dict(parent=origin,candidate=sha(target),jar=sha(Path(jar)),status="REVIEW_ONLY")
    (dest/"first-pass.json").write_text(json.dumps(record))
    print(target,record)


if __name__=="__main__":main()
