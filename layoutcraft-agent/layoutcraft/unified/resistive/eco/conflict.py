"""Pairwise exclusion witnesses and the joint damage interval for a complete reference."""
from collections import defaultdict
from itertools import product
from math import prod
import numpy as np
import shapely as sh
from .geometry import geo, key

def clearance(a,b):
    if 'layer' in a and 'layer' in b and a['layer']!=b['layer']:return 0
    r=a['width']/2+b['width']/2+130000
    if 'at'in a:r=max(r,a['drill']/2+b['width']/2+330000)
    if 'at'in b:r=max(r,b['drill']/2+a['width']/2+330000)
    if 'at'in a and 'at'in b:r=max(r,(a['drill']+b['drill'])/2+500000)
    return r

class Index:
    def __init__(self,rows):
        self.rows=list(rows)
        self.g=[geo(t)for t in self.rows]
        self.tree=sh.STRtree(self.g)
        self.max_radius=max((max(t['width']/2,t.get('drill',0)/2) for t in self.rows),default=0)
    def hits(self,t):
        g=geo(t)
        for j in self.tree.query(g,predicate='dwithin',distance=t['width']/2+self.max_radius+500001):
            a=self.rows[j]
            if a['net']==t['net']:continue
            minimum=clearance(t,a)
            if not minimum:continue
            actual=g.distance(self.g[j])
            if actual+0.01<minimum:
                yield a,dict(first=key(t),second=key(a),distance_nm=round(actual,3),required_nm=minimum)

def bounds(force,groups,adj,cap=4096):
    # First option in each group is a simultaneous witness. H contains hits on that witness.
    other=[g for g in groups if force not in g]
    hits=[g for g in other if g[0] in adj[force]]
    outside=[g for g in other if g[0] not in adj[force]]
    inside=[[None]+[k for k in g if k not in adj[force]]for g in hits]
    if prod(map(len,inside))>cap:
        return sum(len(u)==1 for u in inside),len(hits),len(hits)
    q=p=0
    for assignment in product(*inside):
        T={k for k in assignment if k is not None}
        if any(adj[i]&T for i in T):continue
        deleted=adj[force].union(*(adj[k]for k in T))
        surviving=sum(any(i not in deleted for i in g) for g in outside)
        p=max(p,len(T)+surviving)
        q=max(q,len(T)+max(int(surviving>0),sum(g[0]not in deleted for g in outside)))
    return len(other)-p,len(other)-q,len(hits)

