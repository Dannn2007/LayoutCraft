"""One-way experimental repair. Only a fully validated result can be selected."""
import argparse, time, subprocess, math, os
from pathlib import Path
import numpy as np
from . import board as io
from .access import access
from .field import measure
from .grid import prepare
from .quality import kinks
from .reinforce import stitch, widen
from .steer import weights, branches

P=io.P
MESH=(50000,40000)
def gate(before,after,pol):
    result={}
    for pair in pol['feedback']:
        key='-'.join(pair)
        if not before.get(key) or not math.isfinite(before[key]):raise ValueError('Missing baseline '+key)
        if after.get(key) is None or not math.isfinite(after[key]) or after[key]>before[key]:
            result[key]=[before[key],after.get(key)]
    return result

def preflight(src,pol):
    if src.with_suffix('.kicad_dru').exists():raise ValueError('Custom rules unsupported')
    pro=io.read(src.with_suffix('.kicad_pro'))
    limits=pro['board']['design_settings']['rules']
    expected=dict(min_clearance=.13,min_track_width=.13,min_copper_edge_clearance=.35,
                  min_hole_clearance=.33,min_hole_to_hole=.50,min_through_hole_diameter=.30,
                  min_via_annular_width=.13,min_via_diameter=.5,min_connection=.13)
    if any(abs(limits[k]-v)>1e-8 for k,v in expected.items()):raise ValueError('Unsupported process')
    if any(abs(c.get('clearance',0)-.13)>1e-8 for c in pro['net_settings']['classes']):
        raise ValueError('Unsupported clearance class')
    if not pol['feedback'] or not pol['preserve'] or pol['reference'] in pol['preserve']:
        raise ValueError('Invalid policy')

def reinforce(b,pol,limits):
    # Aiming for 5% headroom on the reference paths is a search preference.
    # A fresh native refill and both absolute limits decide the actual outcome.
    local={p['ref']+'.'+p['pin'] for p in b['pads'] if p['net']==pol['reference']}
    checks=['-'.join(q) for q in pol['feedback']if q[0]in local]
    if not checks:raise ValueError('No reference endpoints')
    added=[];trace=[]
    for _ in range(9):
        virtual=[dict(v,layers=b['layers'],widths=dict.fromkeys(b['layers'],v['width']))for v in added]
        r,e=stitch({**b,'vias':b['vias']+virtual},pol,limits,limit=1)
        trace.append(dict(reference_mohm={k:r[k]for k in checks},count=len(added)))
        if any(r[k] is None for k in checks) or not e['vias'] or len(added)>=8:break
        if max(r[k]/limits[k] for k in checks)<=.95:break
        added+=e['vias']
    return added,trace

def execute(src,policy,d,seed):
    start=time.monotonic()
    src=src.resolve(strict=True);d=d.resolve();pol=io.read(policy)
    preflight(src,pol)
    d.mkdir(parents=True,exist_ok=False)
    base=d/'baseline'
    schedule=[dict(pitch=.0685,seed=seed,local_seed=41,penalty=p,release=k) for p,k in ((1,60),(0,60),(1,420))]
    sources={w.name:io.sha(w)for w in sorted(P.iterdir()) if w.suffix in ('.py','.hpp','.cpp')}
    manifest=dict(input=io.sha(src),original=str(src),policy=pol,schedule=schedule,
                  source_sha256=sources,mesh_nm=MESH,rounds=410,search_seconds_per_attempt=145)
    io.write(d/'manifest.json',manifest)
    def stamp(msg):
        print(f'{time.monotonic()-start:.2f}s  {msg}',flush=True)
    io.clone(src,base)
    b=io.load(base)
    if b['layers']!=['F.Cu','B.Cu']or any(t['arc'] for t in b['tracks']):
        raise ValueError('Only two copper layers with straight segments supported')
    if not set(pol['preserve']+pol['supply']+pol['same_face']).issubset({p['net']for p in b['pads']}):
        raise ValueError('Unknown policy net')
    j=io.drc(base);pairs,splits,total=io.continuity(base)
    summary=dict(initial=dict(total=total,complete=total-len(splits),splits=splits,
                 opens=len(j['unconnected_items']),pairs=len(pairs)),attempts=[],selected=None)
    stamp(summary['initial'])
    values={}
    for step in MESH:
        values[step],fields=measure(b,pol,step,step==MESH[0])
        gate(values[step],values[step],pol)
        io.write(base/f'r{step}.json',values[step])
        if fields:field=fields[pol['reference']]
    for unit in ('port','negotiate'):
        io.run([os.getenv('CXX','clang++'),'-O3','-std=c++17',P/(unit+'.cpp'),'-o',d/unit],d/'build.log')
    for attempt,cfg in enumerate(schedule,1):
        now=time.monotonic()
        dest=d/f'route-{attempt:02d}'
        row=dict(path=dest.name,stage='preparing')
        summary['attempts'].append(row)
        try:
            m,regs=prepare(b,io.read(base/'islands.json'),pol,dest,step=cfg['pitch'],field=field)
            if pol['reference']not in m['names']:raise ValueError('No routable reference')
            stamp(f"{dest.name} regions={len(regs)}, preserved={len(m['epvia'])}")
            row['stage']='local'
            if regs:io.run([d/'port',m['pitch'],cfg['local_seed']],dest/'local.log',timeout=70,cwd=dest)
            weights(dest,m,field,pol);branches(dest,m,regs,pol)
            row['stage']='negotiation';tick=time.monotonic()
            io.run([d/'negotiate',m['pitch'],cfg['seed'],.85,cfg['penalty'],manifest['rounds'],
                    manifest['search_seconds_per_attempt'],cfg['release']],dest/'run.log',timeout=165,cwd=dest)
            row['solver_s']=round(time.monotonic()-tick,3);stamp('maze finished')
            row['stage']='physical'
            raw=io.convert(base,dest)
            io.write(dest/'raw'/'corners.json',kinks(raw,b,pol))
            smooth=dest/'simplified'
            work=io.process(dest/'raw',smooth,base,pol,'polish_guard.py')
            after=io.drc(smooth);first=io.compare(base,smooth,pol)
            stamp(f"after smoothing: opens={first['opens']}, new={len(first['new'])}")
            bad={t['uuid'] for v in after['violations']if v['type']=='track_dangling'for t in v['items']}
            wide=dest/'reinforced'
            work=io.patch(smooth,wide,widen(work,pol,bad))
            row['stage']='electrical'
            vias,trace=reinforce(work,pol,values[MESH[0]])
            io.write(dest/'decisions.json',dict(iterations=trace,vias=vias))
            stamp(f'stitching {len(vias)} vias')
            edit=access(work,io.read(wide/'islands.json'),pol)
            edit['vias']=vias
            out=dest/'candidate'
            final=io.patch(wide,out,edit)
            io.drc(out)
            audit=io.compare(base,out,pol)
            corners=kinks(final,b,pol);io.write(out/'corners.json',corners)
            row.update(physical=audit['ok'],clusters=len(corners['clusters']),complete=audit['complete'],
                       opens=audit['opens'],added=len(audit['new']),resistance_failures={})
            for step in MESH:
                result,_=measure(final,pol,step)
                io.write(out/f'r{step}.json',result)
                violations=gate(values[step],result,pol)
                if violations:row['resistance_failures'][str(step)]=violations
            if io.sha(src)!=manifest['input'] or io.sha(io.pcb(base))!=manifest['input']:
                raise RuntimeError('Input changed')
            row['stage']='review'
            if audit['ok']and not row['clusters']and not row['resistance_failures']:
                row['stage']='verified'
                summary['selected']=str(io.pcb(out).relative_to(d))
        except subprocess.TimeoutExpired:
            row['failure']='timeout'
        except subprocess.CalledProcessError as exc:
            row['failure']='search incomplete' if row['stage'] in ('local','negotiation')else 'external command failed'
            row['code']=exc.returncode
        row['elapsed_s']=round(time.monotonic()-now,3)
        stamp(row)
        summary['elapsed_s']=round(time.monotonic()-start,3)
        io.write(d/'result.json',summary)
        if summary['selected']:return 0
    return 3

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('board',type=Path)
    ap.add_argument('policy',type=Path)
    ap.add_argument('destination',type=Path)
    ap.add_argument('--seed',type=int,default=20277069)
    a=ap.parse_args()
    raise SystemExit(execute(a.board,a.policy,a.destination,a.seed))
