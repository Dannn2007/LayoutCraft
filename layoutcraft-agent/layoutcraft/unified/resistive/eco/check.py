from .geometry import *
from .. import board as io
from ..quality import kinks
from ..field import measure
from collections import Counter
from math import isfinite

def edits(original,b):
    before={key(t):t for t in items(original)}
    after={key(t):t for t in items(b)}
    if len(before)!=len(items(original)):raise ValueError('Duplicate input primitive')
    return dict(remove=[v['id'] for k,v in before.items() if k not in after],
                add=[t for k,t in after.items() if k not in before and 'a'in t],
                vias=[t for k,t in after.items() if k not in before and 'at'in t])

def retention(o,b):
    old={t['id']:t for t in items(o)}
    same=[v for v in items(b) if old.get(v['id'])==v]
    def counts(rows):
        return dict(mm=sum(t.get('length',0)for t in rows)/1e6,
                    tracks=sum('a'in t for t in rows),vias=sum('at'in t for t in rows))
    return dict(total=counts(items(o)),unchanged=counts(same),
                by_net={n:counts([v for v in same if v['net']==n])for n in sorted({t['net'] for t in same})})

def audit(base,d,p,grids,repeat=True):
    original=io.read(base/'board.json')
    b=io.read(d/'board.json')
    if repeat:io.drc(d)
    a=io.compare(base,d,p)
    a['retention']=retention(original,b)
    a['geometry']=kinks(b,original,p)
    a['fail']={}
    if p.get('postcheck'):
        p=dict(p,monitor=p['monitor']+p['postcheck'])
    for step in grids:
        f=f'r{step}.json'
        if p.get('postcheck'):
            cache=base/f'full{step}.json'
            if not cache.exists():io.write(cache,measure(original,p,step)[0])
            r=io.read(cache)
        else:
            r=io.read(base/f) if (base/f).exists() else measure(original,p,step)[0]
        result=io.read(d/f) if not repeat and (d/f).exists() else measure(b,p,step)[0]
        if not (base/f).exists():io.write(base/f,r)
        io.write(d/f,result)
        for k,v in r.items():
            if not v or not isfinite(v):raise ValueError('Invalid input reference '+k)
            if not result.get(k) or not isfinite(result[k]) or result[k]>v:
                a['fail'].setdefault(step,{})[k]=[v,result.get(k)]
    a['accept']=a['ok'] and not a['geometry']['clusters'] and not a['fail']
    io.write(d/'accept.json',a)
    return a
