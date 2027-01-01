"""Exact linear master with lazy full-assignment rejection and local candidate conflicts."""
from .library import *
from .. import board as io
from .check import edits,audit,measure
from .rails import terms
import numpy as np
from scipy.optimize import Bounds,LinearConstraint,milp
from scipy.sparse import coo_matrix

class Master:
    def __init__(self,o,b,groups,opts):
        self.b=b;self.opts=opts;self.groups=groups;self.rows=[]
        self.pruned=set();self.proofs=[];self.intervals={}
        hits=defaultdict(set); adj=[set()for _ in opts]
        store={}
        for i,opt in enumerate(opts):
            for t in opt['rows']:
                k=key(t);hits[k].add(i);store[k]=t
        tree=Index(store.values())
        for k,t in store.items():
            for v,record in tree.hits(t):
                if t['net']>v['net']:continue
                for i in hits[k]:
                    for j in hits[key(v)]:
                        if j in adj[i]:continue
                        self.proofs.append(dict(pair=[i,j],witness=record))
                        adj[i].add(j);adj[j].add(i)
                        self.rows.append(([i,j],0,1))
        initial={g[0]for g in groups}
        if any(adj[i]&initial for i in initial):raise ValueError('Invalid simultaneous witness')
        for g in groups:
            self.rows.append((g,1,1))
            for i in g[1:]:
                lo,hi,k=bounds(i,groups,adj)
                self.intervals[i]=dict(lower=lo,upper=hi,hits=k)
                if lo:self.pruned.add(i)
        self.original={key(t)for t in items(o)}
        self.nominal=sum(cost(t)for t in items(o))
        self.rejected=[]
        self.electrical=[]
    def supply_limits(self,base,p):
        # In this discretization the admittance of an unpoured rail is a
        # function of that net alone. Unknown file syntax => defer to refill.
        import re
        text=io.pcb(base).read_text()
        zones=re.findall(r'(?ms)^\t\(zone\n(.*?)^\t\)$',text)
        if len(zones)!=text.count('\n\t(zone\n'):return
        mapped=set()
        for z in zones:
            m=re.search(r'(?m)^\t\t\(net "([^"\\]+)"\)$',z)
            if m:mapped.add(m.group(1))
            elif '(keepout' not in z:return
        target=io.read(base/'r50000.json')
        for i,opt in enumerate(self.opts):
            n=opt['net']
            tests=[a for net,a in terms(self.b,p) if n==net]
            if not tests or n in mapped:continue
            t=rebuild(self.b,opt['rows'])
            r=measure(t,dict(feedback=tests),50000)[0]
            bad={k:[target[k],v]for k,v in r.items() if v is None or v>target[k]}
            self.electrical.append(dict(index=i,net=n,failed=bad))
            if bad:self.rows.append(([i],0,0))
    def summary(self):
        return dict(cost='removed nm + 1000000 per removed via',original=self.nominal,
                    groups=self.groups,choices=[{k:v for k,v in t.items()if k!='rows'}for t in self.opts],
                    excluded=sorted(self.pruned),joint=self.intervals,conflicts=self.proofs,
                    cuts=self.rejected,electrical=self.electrical)
    def pick(self,skip=()):
        r=[];c=[];lo=[];hi=[];m=len(self.opts)
        for i,(xs,l,h) in enumerate(self.rows):
            r.extend([i]*len(xs));c.extend(xs);lo.append(l);hi.append(h)
        A=coo_matrix((np.ones(len(r)),(r,c)),shape=(len(lo),m)).tocsc()
        stop=self.pruned.union(skip)
        weights=np.array([t['credit'] for t in self.opts],dtype=float)
        res=milp(-weights,integrality=np.ones(m),bounds=Bounds(np.zeros(m),[int(i not in stop) for i in range(m)]),
                 constraints=LinearConstraint(A,lo,hi),options={'mip_rel_gap':0.0,'time_limit':12.0})
        if not res.success:
            if res.status==2:return None
            raise RuntimeError(res.message)
        active=np.flatnonzero(res.x>.5).tolist()
        return dict(selected=active,cost=self.nominal-sum(self.opts[i]['credit'] for i in active),
                    mip_gap=float(res.mip_gap))
    def remove(self,active,reason):
        self.rows.append((list(active),0,len(active)-1))
        self.rejected.append(dict(assignment=active,reason=reason))
    def board(self,active):
        return rebuild(self.b,[t for i in active for t in self.opts[i]['rows']])

def construct(base,b,p,extras):
    o=io.read(base/'board.json');bad=io.read(base/'drc.json')
    ids={t['id']:t['net'] for t in items(o)}
    dangling={ids.get(v['uuid'])for row in bad['violations']if row['type'].endswith('_dangling') for v in row['items']}
    opts,groups=make(o,b,p,io.continuity(base)[1],dangling,extras)
    return Master(o,b,groups,opts)

def optimize(base,b,d,p,extras=(),rounds=8,grids=(50000,40000,30000)):
    d.mkdir(parents=True,exist_ok=False)
    o=io.read(base/'board.json')
    master=construct(base,b,p,extras)
    master.supply_limits(base,p)
    io.write(d/'model.json',master.summary())
    cold=[g[0]for g in master.groups]
    best=None;history=[];avoid=set()
    if rounds<1:raise ValueError('Positive trial limit required')
    for i in range(rounds):
        choice=master.pick()
        if choice is None or best and choice['cost']>=best['cost']:break
        lower=choice['cost']
        if i and avoid:
            restricted=master.pick(avoid)
            if restricted and (not best or restricted['cost']<best['cost']):choice=restricted
        if i>0 and i==rounds-1 and best is None and not any(t['failed'] and t['index']in cold for t in master.electrical):
            choice=dict(selected=cold,cost=master.nominal-sum(master.opts[j]['credit']for j in cold))
        req=choice['selected'];dest=d/f'candidate-{i:02d}'
        io.patch(base,dest,edits(o,master.board(req)))
        a=audit(base,dest,p,grids[:1])
        if a['accept'] and len(grids)>1:a=audit(base,dest,p,grids,repeat=False)
        choice.update(path=dest.name,ok=a['accept'],drc=len(a['new']),opens=a['opens'],fail=a['fail'],
                      credit=a['retention']['unchanged'],lower=lower)
        print(choice['path'],choice['cost'],choice['credit'],choice['drc'],choice['opens'],choice['fail'],flush=True)
        history.append(choice)
        if a['accept']:
            if not best or choice['cost']<best['cost']:best=choice
            if choice['cost']==lower:break
        else:
            master.remove(req,dict(new=a['new'],splits=a['splits'],resistance=a['fail'],kinks=a['geometry']))
            # These restrictions only order subsequent trials. They are not learned clauses.
            ids={t['id']:t['net']for t in items(io.read(dest/'board.json'))}
            suspect=set(a['splits'])|{ids.get(u) for sev,typ,row in a['new']for u in row}
            suspect.update(k['net']for k in a['geometry']['clusters'])
            if a['fail']:suspect.update(p['supply']+[p['reference']])
            avoid.update(j for j in req if j not in cold and master.opts[j]['net'] in suspect)
        io.write(d/'history.json',history)
    io.write(d/'model.json',master.summary())
    io.write(d/'history.json',history)
    result=dict(best=best,history=history,lower=lower if history else None,
                candidate_optimal=bool(best and best['cost']==lower))
    io.write(d/'result.json',result)
    return result

