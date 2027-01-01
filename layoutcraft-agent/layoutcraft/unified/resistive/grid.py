"""Fixed masks and branch preservation. All board coordinates come from input geometry."""
import json,math,collections
from pathlib import Path
import numpy as np, shapely as sh
from layoutcraft.patch_maze import shape
from .regions import detect,tile

def relief(b,policy):
    ref=policy['reference'];items=b['tracks']+b['vias']
    stays=set();ports={};covers=set();ties=[]
    def tag(p):return p['ref']+'.'+p['pin']
    pth=collections.defaultdict(list)
    for p in b['pads']:
        if p['net']==ref and p['pin']:pth[tag(p)].append(p)
    for key,ps in pth.items():
        # Only merge duplicated pad stacks that have a plated connection.
        main=next((p for p in ps if not p['drill'][0] and p['shapes'].get('F.Cu')),None)
        if main is None:continue
        region=shape(main['shapes']['F.Cu'])
        if region.area<4e12:continue
        if any(p['drill'][0] and len(p['shapes'])==2 and region.contains(sh.Point(p['at']))for p in ps):
            covers.add(key);ports[key]=(main['at'],3)
        hits=[v for v in b['vias']if v['net']==ref and region.covers(sh.Point(v['at']))]
        if hits:
            stays.update(v['id']for v in hits);ports[key]=(hits[0]['at'],3)
    for f in b['parts']:
        if 'nettie' not in (f['value']+f['fp']).replace('_','').replace('-','').lower():continue
        pads=[p for p in b['pads']if p['ref']==f['ref']]
        if len(pads)<2:continue
        ties.append([p['at']for p in pads])
        for p in pads:
            if p['net']!=ref:continue
            for a in b['tracks']:
                if a['net']!=ref or p['at']not in (a['a'],a['b']):continue
                point=a['b'] if a['a']==p['at']else a['a']
                via=next((v for v in b['vias']if v['net']==ref and v['at']==point),None)
                tail=next((t for t in b['tracks']if t['layer']!=a['layer']and t['net']==ref and point in (t['a'],t['b'])),None)
                if not via or not tail:continue
                stays.update([a['id'],via['id'],tail['id']])
                ports[tag(p)]=(tail['a']if tail['b']==point else tail['b'],1 if tail['layer']=='F.Cu'else 2)
    return stays,ports,covers,ties

def fixed_spurs(b,policy,level):
    """Retain compact terminal-to-terminal branches already in the input."""
    from collections import defaultdict
    from heapq import heappop,heappush
    stays=set();skip=set()
    if level<=0:return stays,skip
    pads={p['ref']+'.'+p['pin']:p for p in sorted(b['pads'],key=lambda t:not t['drill'][0]) if p['pin']}
    edges=list(policy['feedback'])
    if level>=2:
        # Reuse a short return into a nearby package ground finger and its via.
        for a,c in policy['feedback']:
            key,cap=sorted((a,c),key=lambda x:x.startswith('C'))
            source,dest=pads[key],pads[cap]
            if not cap.startswith('C') or dest['net']!=policy['reference'] or math.dist(source['at'],dest['at'])>6e6:continue
            nearby=[x for x,v in pads.items() if v['ref']==source['ref'] and v['net']==dest['net'] and set(v['shapes'])&set(dest['shapes'])]
            if not nearby:continue
            near=min(nearby,key=lambda x:math.dist(pads[x]['at'],dest['at']))
            if math.dist(pads[near]['at'],dest['at'])<3e6:
                edges.append((near,cap))
                for v in b['vias']:
                    if v['net']==dest['net'] and math.dist(v['at'],dest['at'])<=1e6:stays.add(v['id'])
    for a,c in edges:
        p,q=pads[a],pads[c]
        if math.dist(p['at'],q['at'])>6e6:continue
        n=p['net'];z=set(p['shapes'])&set(q['shapes'])
        if not z:continue
        face=sorted(z)[0]
        adj=defaultdict(list)
        for t in b['tracks']:
            if t['net']!=n or t['layer']!=face:continue
            u,v=map(tuple,(t['a'],t['b']))
            adj[u].append((v,t));adj[v].append((u,t))
        start=shape(p['shapes'][face]);goal=shape(q['shapes'][face])
        heap=[(0,x,())for x in adj if start.covers(sh.Point(x))]
        if not heap:continue
        import heapq
        heapq.heapify(heap);seen=set()
        while heap:
            length,x,ids=heappop(heap)
            if x in seen:continue
            seen.add(x)
            if goal.covers(sh.Point(x)):
                stays.update(ids)
                if n!=policy['reference']:skip.add(c)
                break
            for y,t in adj[x]:
                heappush(heap,(length+t['length'],y,ids+(t['id'],)))
    return stays,skip

def prepare(b,islands,pol,d,step=.0685,retain=True,field=None,eco=None):
    root=shape(b['outline']);x,y,u,v=np.array(root.bounds)/1e6
    center=np.round([(x+u)/2,(y+v)/2],2);h=math.ceil((max(u-x,v-y)/2+1)/step);W=2*h+1;off=center-step*h
    if W>2600:raise ValueError("board exceeds grid budget")
    static=set(pol['preserve'])|{t['net']for t in b['tracks']+b['vias']if t['locked']}
    power=set(pol['preserve']);curves={'F.Cu':0,'B.Cu':1}
    fixed,ports,merged,ties=relief(b,pol)
    origin=fixed.copy()
    selected,skip=fixed_spurs(b,pol,2 if retain else 0);fixed|=selected
    bridges=[];studs=[]
    if retain:
        # Lock the most dissipative original return vias and their adjacent conductor chains.
        if field is None:raise ValueError("No reference map")
        ref=pol['reference']
        def energy(t):
            a=t.get('at',t.get('a'));c=t.get('b',a)
            x,y=np.rint((np.linspace(a,c,13)-[field['x'],field['y']])/field['step']).astype(int).T
            return field['risk'][curves[t['layer']],y,x].mean() if 'layer'in t else field['risk'][:,y,x].sum()/13
        seeds={tuple(v['at']) for v in b['vias']if v['net']==ref and energy(v)>.008}
        fixed.update(v['id']for v in b['vias']if v['net']==ref and tuple(v['at'])in seeds)
        for _ in range(4):
            prev=seeds.copy()
            for t in b['tracks']:
                if t['net']!=ref:continue
                ends={tuple(t['a']),tuple(t['b'])}
                if ends & prev and energy(t)>.000015:
                    seeds.update(ends);fixed.add(t['id'])
        # Free the original bypass via when it crowds a neighbouring rail exit.
        for v in b['vias']:
            if v['net']!=ref or v['id']not in fixed or v['locked'] or v['id'] in origin:continue
            if any(p['net']==ref and p['ref'].startswith('C') and math.dist(p['at'],v['at'])<1e6 for p in b['pads']):
                fixed.discard(v['id'])
        from .span import strap
        pads={p['ref']+'.'+p['pin']:p for p in b['pads'] if p['pin'] and not p['drill'][0]}
        anchors={tuple(v['at'])for v in b['vias']if v['net']==ref and energy(v)>.008}
        local={tuple(pads[i]['at']) for pair in pol['feedback']for i in pair if i in pads and pads[i]['net']==ref and 'B.Cu'in pads[i]['shapes'] and i not in merged}
        for v in b['vias']:
            if v['net']==ref and v['id']in fixed and v['id']not in origin and not v['locked'] and all(math.dist(x,v['at'])>1.4e6 for x in local):fixed.discard(v['id'])
        fixed.difference_update(t['id']for t in b['tracks']if t['net']==ref and t['layer']=='F.Cu' and t['id']not in selected and t['id']not in origin and not t['locked'])
        bridges,studs=strap(b,ref,fixed,static,anchors,merged)
    # Optional ECO terminals are physical connections, not exemptions to masks.
    if eco:
        bridges.extend(eco.get('add',[]))
        studs.extend(eco.get('vias',[]))
        ports.update(eco.get('ports',{}))
        skip.update(eco.get('skip',[]))
        fixed.update(eco.get('keep',[]))
    def mm(at):return np.array(at)*1e-6
    def ix(at):return np.round((mm(at)-off)/step).astype(int).tolist()
    netpins=collections.defaultdict(list)
    for p in b['pads']:
        n=p['net'];mask=sum(1<<curves[z]for z,g in p['shapes'].items() if g)
        key=p['ref']+'.'+p['pin']
        if not mask or not p['pin']or n in static or not n or key in skip:continue
        if key in merged and (p['drill'][0]or mask==2):continue
        loc,mask=ports.get(key,(p['at'],mask))
        netpins[n].append(ix(loc)+[mask,key])
    names=sorted(n for n,p in netpins.items() if len(p)>1)
    if not names or len(names)>62 or max(map(len,netpins.values()))>62:raise ValueError('routing bank size not supported')
    fixed.update(t['id']for t in b['tracks']+b['vias']if t['net']not in names)
    idx={n:i+1 for i,n in enumerate(names)}
    meta=dict(studs=studs,bridges=bridges,pitch=step,W=W,off=off.tolist(),names=names,pins=netpins,static=sorted(static),epvia=sorted(fixed),
              widths={n:260000 for n in pol['supply']},tag='base')
    regions=detect(b,islands,pol,meta,step)
    d=Path(d);d.mkdir(exist_ok=True,parents=True)
    (d/'regions.json').write_text(json.dumps(regions,indent=1))
    if regions:tile(d,meta,regions[0],pol)
    else:(d/'local.txt').write_text('')
    (d/'meta.json').write_text(json.dumps(meta))
    with open(d/'pins.txt','w') as f:
        print(W,W,len(names),file=f)
        for n in names:
            print(idx[n],len(netpins[n]),int(n in pol['same_face']),file=f)
            for px,py,k,_ in netpins[n]:print(px,py,k,file=f)
    with open(d/'classes','w')as f:print(.26,*[idx[n]for n in pol['supply']if n in idx],file=f)
    (d/'branches').write_text('')
    for delta,file in [(0,'fixed.bin'),(.065,'wide.bin')]:
        grid=np.zeros((3,W,W),np.int16)
        def paint(z,g,r,val=-1):
            if g.is_empty:return
            if z<2:r+=delta
            if r:g=sh.buffer(g,r+.0032,quad_segs=40)
            a0,b0,x1,y1=((np.array(g.bounds).reshape(2,2)-off)/step).ravel()
            a,c=max(0,int(a0)),min(W,int(x1)+2);l,e=max(0,int(b0)),min(W,int(y1)+2)
            if c<=a or e<=l:return
            sh.prepare(g)
            q=grid[z,l:e,a:c];hit=sh.intersects_xy(g,off[0]+np.arange(a,c)*step,off[1]+np.arange(l,e)[:,None]*step)
            q[hit]=np.where((q[hit]==0)|(q[hit]==val),val,-1)
        def geo(data):return sh.affinity.scale(shape(data),xfact=1e-6,yfact=1e-6,origin=(0,0))
        border=geo(b['outline'])
        for z in range(3):
            fit=border.buffer(-.354-(.28 if z==2 else .065+delta));sh.prepare(fit)
            grid[z,~sh.intersects_xy(fit,off[0]+np.arange(W)*step,(off[1]+np.arange(W)*step)[:,None])]=-1
        for p in b['pads']:
            val=idx.get(p['net'],-1)
            for z,polys in p['shapes'].items():
                if not polys:continue
                g=geo(polys);paint(curves[z],g,.195,val);paint(2,g,.48)
            if p['drill'][0]:
                g=sh.Point(mm(p['at']));r=max(p['drill'])*.5e-6
                for z in range(2):paint(z,g,r+.395,val)
                paint(2,g,r+.65)
        for t in b['tracks']:
            if t['id']not in fixed:continue
            g=sh.LineString([mm(t['a']),mm(t['b'])]);r=.5e-6*t['width']
            paint(curves[t['layer']],g,r+.195,idx.get(t['net'],-1));paint(2,g,r+.48)
        for t in bridges:
            g=sh.LineString([mm(t['a']),mm(t['b'])]);r=.5e-6*t['width']
            paint(curves[t['layer']],g,r+.195,idx[t["net"]]);paint(2,g,r+.48)
        for t in studs:
            g=sh.Point(mm(t['at']))
            for z in range(2):paint(z,g,.545,idx[t["net"]])
            paint(2,g,.8)
        for line in ties:paint(2,sh.LineString([mm(p)for p in line]),.75)
        for t in b['vias']:
            if t['id']not in fixed:continue
            g=sh.Point(mm(t['at']));r=.5e-6*t['width'];dr=.5e-6*t['drill']
            for z in range(2):paint(z,g,max(r+.195,dr+.395),idx.get(t['net'],-1))
            paint(2,g,max(r+.48,dr+.65))
        for t in b['keepouts']+b['planes']:
            zone='net' in t
            if zone and t['net']not in power:continue
            g=geo(t['polygons'])
            if zone or t['tracks']:paint(curves[t['layer']],g,.212 if zone else .065)
            if zone or t['vias']:paint(2,g,.513 if zone else .3)
        for z in range(2):grid[2][grid[z]!=0]=-1
        grid.tofile(d/file)
    return meta,regions

