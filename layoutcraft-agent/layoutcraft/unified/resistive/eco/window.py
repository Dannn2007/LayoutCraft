"""Explore a bounded local topology supplied by a reviewer, re-route open legs, spread necks."""
from copy import deepcopy
import math
from .geometry import items,rebuild,key
from .conflict import Index
from .local import path,build
from .. import board as io

def variants(o,b,p,spec,assemble,folder):
    exe=build(folder) if spec.get('requests') else None
    trials=[];pool=[]
    for distance in spec.get('distances_nm',[0]):
        hints=deepcopy(spec)
        for v in hints['add']:
            for name in ('a','b','at'):
                if name+'_direction' in v:
                    v[name]=[x+round(d*distance) for x,d in zip(v[name],v.pop(name+'_direction'))]
        trial=assemble(o,b,p,hints)
        failed=None
        for req in spec.get('requests',[]):
            if req['net']in p['preserve']:raise ValueError('Cannot re-route a frozen net')
            ts=path(exe,trial,p,req['net'],**{k:v for k,v in req.items() if k!='net'})
            if not ts:
                failed='No path for '+req['net'];break
            trial=rebuild(trial,items(trial)+ts)
        if not failed:
            index=Index(items(trial))
            failed=next((proof for v in items(trial)if v['id']=='new'
                         for _,proof in index.hits(v)),None)
        row=dict(shift_nm=distance,conflict=failed)
        if failed is None:
            # A sum of squares (length / width) ranks templates, not a DC bound.
            score=sum(t['length']/t['width']for t in trial['tracks']if t['net']==p['reference']and t['id']=='new')
            row['squares']=score
            pool.append((score,distance,trial))
        trials.append(row)
    if not pool:
        io.write(folder/'windows.json',dict(trials=trials,choice_nm=None))
        raise ValueError('No compatible window witness: '+str(trials[0]['conflict'] if trials else 'empty'))
    pool.sort(key=lambda u:u[:2])
    io.write(folder/'windows.json',dict(trials=trials,choice_nm=pool[0][1]))
    return [t for _,_,t in pool]
