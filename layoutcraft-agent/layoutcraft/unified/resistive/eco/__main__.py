from pathlib import Path
import argparse
from .experiment import run
from ..__main__ import execute

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('board',type=Path)
    ap.add_argument('policy',type=Path)
    ap.add_argument('dest',type=Path)
    ap.add_argument('--window',type=Path)
    ap.add_argument('--seed',type=int,default=20277069)
    ap.add_argument('--rounds',type=int,default=6)
    args=ap.parse_args()
    args.dest.mkdir(exist_ok=False,parents=True)
    d=args.dest/'construction'
    if execute(args.board,args.policy,d,args.seed):return 3
    return run(d,args.policy,args.dest/'eco',args.window,args.rounds)

if __name__=='__main__':raise SystemExit(main())
