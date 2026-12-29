from pathlib import Path
import sys, argparse, json
from .board import collect
from .catalog import ROOT, SOURCES, VERSION, catalog, digest, solver_contract
from .evaluate import evaluate
from .report import render


def save(p,v):
    p.write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf8")


def inspect(pcb,out,profile=None,base=None):
    raw=json.loads(profile.read_text()) if profile else {}
    constraints=solver_contract(raw)
    if out.exists(): raise ValueError("Output already exists, choose a fresh directory")
    board=collect(pcb)
    old=collect(base) if base else None
    r=evaluate(board,raw,old,profile.parent if profile else Path("."))
    out.mkdir(parents=True,exist_ok=False)
    save(out/"native.json",board["native"])
    save(out/"report.json",r)
    save(out/"constraints.json",constraints)
    render(out/"report.html",r,board)
    return r


def main():
    cli=argparse.ArgumentParser(description="LayoutCraft independent PCB rule library")
    sub=cli.add_subparsers(dest="action",required=True)
    a=sub.add_parser("inspect")
    a.add_argument("pcb",type=Path)
    a.add_argument("--profile",type=Path)
    a.add_argument("--base",type=Path)
    a.add_argument("--out",type=Path,required=True)
    s=sub.add_parser("compile")
    s.add_argument("--profile",type=Path)
    c=sub.add_parser("catalog")
    c.add_argument("--out",type=Path,required=True)
    opt=cli.parse_args()
    if opt.action=="compile":
        print(json.dumps(solver_contract(json.loads(opt.profile.read_text()) if opt.profile else {}),ensure_ascii=False,indent=2))
        return 0
    if opt.action=="catalog":
        opt.out.mkdir(exist_ok=False,parents=True)
        rules=catalog()
        save(opt.out/"rules.json",{"version":VERSION,"hash":digest(rules),"rules":rules,"sources":SOURCES})
        render(opt.out/"index.html")
        print(len(rules),"rules at",opt.out)
        return 0
    report=inspect(opt.pcb,opt.out,opt.profile,opt.base)
    print(report["board"],report["verdict"],report["summary"],"blocking:",report["blocking_ids"],opt.out)
    return {"FAIL":1,"PENDING":3,"PASS":0}[report["verdict"]]


if __name__=="__main__":
    try: sys.exit(main())
    except Exception as exc:
        print(f"UNVERIFIED {type(exc).__name__}: {exc}",file=sys.stderr)
        sys.exit(2)
