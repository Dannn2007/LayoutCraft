"""Experimental ECO stage. A local window supplies alternative tracks, never a completed board."""
import time
from pathlib import Path
from .. import board as io
from ..field import measure
from .geometry import *
from .rails import profile,upgrade,terms
from .solver import optimize
from .library import canonical

def assemble(o,b,p,hints):
    def parse(t):
        if 'at'in t:return thru(b,t)
        return track(t['net'],t['layer'],t['a'],t['b'],t['width'])
    removed={key(parse(t))for t in hints['remove']}
    if not removed.issubset(set(canonical(items(b)))):raise ValueError('Neighborhood no longer matches')
    added=[parse(t)for t in hints['add']]
    current=[v for v in items(b)if key(v)not in removed]
    if any(t['net']in p['preserve']or t['locked']for t in added+[v for v in items(b)if key(v) in removed]):
        raise ValueError('Frozen net in window')
    space=Space(rebuild(b,current+added),p)
    for t in added:
        if 'at'not in t and t['net']==p['reference']:
            current.extend(profile(t,space,800000 if t['layer']==b['layers'][0] else 620000,False))
        else:current.append(t)
    return rebuild(b,current)

def run(d,policy,out,hints=None,rounds=6):
    t0=time.monotonic()
    base=d/'baseline'
    p=io.read(policy)
    o=io.read(base/'board.json')
    s=io.read(d/'result.json')
    if not s.get('selected'):raise ValueError('No construction witness')
    work=(d/s['selected']).parent
    b=io.read(work/'board.json')
    manifest=io.read(d/'manifest.json')
    if io.sha(io.pcb(base))!=manifest['input']:raise ValueError('Source mismatch')
    if manifest['policy']!=p:raise ValueError('Policy mismatch')
    if any(a not in p['monitor']+p['feedback']for a in p['additional']):raise ValueError('Unknown additional pair')
    target=io.read(base/'r50000.json')
    trial=b
    pool=[]
    if hints:
        delta=io.read(hints)
        if delta['sha']!=manifest['input']:raise ValueError('Different PCB')
        from .window import variants
        pool=variants(o,b,p,delta,assemble,d)
        trial=pool[0]
    options=[upgrade(trial,o,p,target,cap)for cap in [950000,1250000]]
    # The local proxy may order work, but cannot discard other compatible net variants.
    result=optimize(base,options[0],out,p,[b,*pool]+options[1:],rounds=rounds)
    if hints:io.write(out/'windows.json',io.read(d/'windows.json'))
    record=dict(seconds=round(time.monotonic()-t0,3),construction=s['elapsed_s'],source=manifest['input'],
                window=io.sha(hints)if hints else None,assisted=bool(hints),policy=io.sha(policy),
                modules={x.name:io.sha(x) for x in Path(__file__).parent.iterdir()if x.suffix in ('.py','.cpp')})
    io.write(out/'provenance.json',record)
    return 0 if result['best']else 3
