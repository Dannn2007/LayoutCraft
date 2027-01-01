"""Copper envelopes for the two-layer 130/330/500 um repair profile. Units nm."""
import math
import shapely as sh
from layoutcraft.patch_maze import shape

def geo(t):
    return sh.Point(t['at']) if 'at' in t else sh.LineString([t['a'], t['b']])

def key(t):
    if 'at' in t:
        return (t['net'], 'via', tuple(t['at']), t['width'], t['drill'])
    if t['arc']:
        raise ValueError('ECO currently requires straight tracks')
    return (t['net'], t['layer'], *sorted([tuple(t['a']), tuple(t['b'])]), t['width'])

def items(b):
    return b['tracks'] + b['vias']

def rebuild(b, records):
    return dict(b, tracks=[t for t in records if 'at' not in t],
                vias=[t for t in records if 'at' in t])

def track(n,z,a,b,w):
    return dict(net=n,layer=z,a=list(a),b=list(b),width=w,id='new',locked=False,
                length=math.dist(a,b),arc=False,mid=None)

def thru(b,v):
    return dict(v,layers=b['layers'],widths=dict.fromkeys(b['layers'],v['width']),
                id='new',locked=False)

class Space:
    def __init__(self,b,p,exclude=()):
        self.layers = b['layers']
        self.indices={}
        for z in self.layers:
            obs=[]; meta=[]
            def put(n,g,r,h=0):
                obs.append(g)
                meta.append((n,r,h))
            put('',shape(b['outline']).boundary,220000)
            for a in b['pads']:
                if a['shapes'].get(z):
                    put(a['net'],shape(a['shapes'][z]),1500)
                if a['drill'][0]:
                    put(a['net'],sh.Point(a['at']),max(a['drill'])/2+200000,max(a['drill'])/2)
            for t in b['planes']:
                if t['layer']==z and t['net'] in p['preserve']:
                    put(t['net'],shape(t['polygons']),22000)
            for t in b['keepouts']:
                if t['layer']==z and t['tracks']:
                    put('!',shape(t['polygons']),0)
            for t in items(b):
                if t['net'] in exclude or t.get('layer',z)!=z:continue
                h=t.get('drill',0)/2
                put(t['net'],geo(t),max(t['width']/2,h+200000 if h else 0),h)
            self.indices[z]=(sh.STRtree(obs),obs,meta)
    def width(self,n,z,g):
        idx,obs,meta=self.indices[z]
        return min((2*(g.distance(obs[i])-meta[i][1]-130500) for i in
                    idx.query(g,predicate='dwithin',distance=3000000) if meta[i][0]!=n),default=2000000)
    def via(self,n,at):
        pt=sh.Point(at)
        for z in self.layers:
            idx,obs,meta=self.indices[z]
            for i in idx.query(pt,predicate='dwithin',distance=3500000):
                u,r,h=meta[i]
                d=obs[i].distance(pt)
                if (n!=u and d<r+483000) or (h and d<h+652000):return False
        return True

