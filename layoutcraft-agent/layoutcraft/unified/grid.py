"""Build the fixed obstacles for a 2-layer routing pass, mm, int grid."""
import json,sys,os
from pathlib import Path
import numpy as np
import shapely as sh
from shapely.geometry import Point,box
from shapely.geometry import Polygon
from boundary import shape, witnesses, body_polygon
from clearance import radii
profile=json.loads(Path("profile.json").read_text())
data=json.loads(Path("blank.json").read_text())
project=json.loads(next(Path("input").glob("*.kicad_pro")).read_text())
rules=project["board"]["design_settings"]["rules"]
assert rules["min_clearance"]>=.13 and rules["min_track_width"]<=.14
assert len(project["net_settings"]["classes"])==1
assert project["net_settings"]["classes"][0]["clearance"]==.2
assert rules["min_copper_edge_clearance"]<=.35 and rules["min_hole_clearance"]<=.33
assert rules["min_via_diameter"]<=.56 and rules["min_through_hole_diameter"]<=.30
assert rules["min_hole_to_hole"]<=.50
step=.05
width=.14
bd=shape(data['outline'])
lx,ly,hx,hy=bd.bounds
x0,y0=np.floor([lx,ly])
w,h=int(round((np.ceil(hx)-x0)/step))+1,int(round((np.ceil(hy)-y0)/step))+1
assert max(w,h)<3000
N=w*h
X=x0+np.arange(w)*step
Y=y0+np.arange(h)*step
def xy(v):
    return [round(x0+v%w*step,5),round(y0+(v%N//w)*step,5)]
def make(margin=.15):
    g=data
    names=sorted(n for n,p in g['groups'].items() if len(p)>1 and n not in profile['phases'])
    ids={n:i+1 for i,n in enumerate(names)}
    obs=np.zeros((3,h,w),np.int16)
    bd=shape(g['outline'])
    for l,r in enumerate([width/2,width/2,.28]):
        obs[l][~sh.intersects_xy(bd.buffer(-.354-r),X[None,:],Y[:,None])]=-1
    def burn(l,geom,owner=-1):
        if geom.is_empty:return
        a,b,c,d=geom.bounds
        i,j=np.searchsorted(X,[a-.00001,c+.00001])
        m,n=np.searchsorted(Y,[b-.00001,d+.00001])
        sh.prepare(geom)
        q=obs[l,m:n,i:j]
        sel=sh.intersects_xy(geom,X[None,i:j],Y[m:n,None])
        q[sel]=np.where(q[sel]==0,owner,np.where(q[sel]==owner,owner,-1))
    pads={n:{} for n in names}
    for kind,l,n,pin,pg in g['items']:
        z=Point(pg[0]).buffer(pg[1]) if kind=='drill' else shape(pg)
        if z.is_empty:continue
        who=ids.get(n,-1)
        if kind=='pad' and who>0:
            tmp=pads[n].setdefault(pin,{})
            if l not in tmp or tmp[l].area<z.area:tmp[l]=z
        trace_gap, via_gap = radii(l == -1, g.get("clearances", {}).get(pin, 0))
        if l==-1:
            for layer in [0,1]:burn(layer,z.buffer(trace_gap),who)
            burn(2,z.buffer(via_gap))
        else:
            burn(l,z.buffer(trace_gap),who)
            burn(2,z.buffer(via_gap),who)
            if kind=='pad':
                burn(2,z.buffer(.305))
    # Obstacle primitives present inside footprints, not board.GetDrawings().
    for tie in profile["net_ties"]:
        x,y,a,b=tie["bounds"]
        pad=box(x,y,a,b)
        burn(0,pad.buffer(.275).intersection(box(x-1,y-1,(x+a)/2,b+1)),ids[tie["left"]])
        burn(0,pad.buffer(.275).intersection(box((x+a)/2,y-1,a+1,b+1)),ids[tie["right"]])
        burn(2,pad.buffer(.485))
    for bounds in profile["rear_copper"]:
        burn(1,box(*bounds).buffer(.275))
        burn(2,box(*bounds).buffer(.485))
    # Protect phase pours and connector mask windows, independent of router mode.
    for name,rows in g['pours'].items():
        if name not in profile['phases']:continue
        for l,pg in rows:
            z=shape(pg).buffer(-margin)
            burn(l,z.buffer(.274))
            burn(2,z.buffer(.484))
    for bx in profile["mask_windows"]:
        burn(0,box(*bx).buffer(.08))
        burn(2,box(*bx).buffer(.3))
    burn(2,body_polygon(g["body"]).buffer(.305))
    isolated=witnesses(g,float(rules["min_clearance"]))
    Path("isolation.json").write_text(json.dumps(isolated,indent=2))
    skip={z["pad"] for z in isolated}
    assert len(names)<=62
    partial={ids[z["net"]] for z in isolated if z["net"] in ids}
    if len(partial)>1:raise ValueError("multiple stranded nets need multiple partial groups")
    Path("policy.txt").write_text(f"{next(iter(partial),0)} {sum(1<<ids[n] for n in profile['protected'])}")
    Path("frame.json").write_text(json.dumps(dict(w=w,h=h,x=x0,y=y0,step=step)))
    groups=[]
    for name in names:
        nodes=[]
        for ref,pp in sorted(pads[name].items()):
            if ref in skip:continue
            q=next(iter(pp.values())).centroid
            x=int(round((q.x-x0)/step));y=int(round((q.y-y0)/step))
            layers=[l for l in pp if obs[l,y,x] in (0,ids[name])]
            if not layers:
                print('Access',name,ref,x,y,q)
                options=[]
                for l,p in pp.items():
                    for a in range(x-9,x+10):
                        for b in range(y-9,y+10):
                            if obs[l,b,a] in (0,ids[name]) and p.buffer(-.075).covers(Point(X[a],Y[b])):
                                options.append(((a-x)**2+(b-y)**2,l,a,b))
                _,l,x,y=min(options)
                layers=[l]
            nodes.append((ref,x,y,sum(1<<l for l in layers)))
        assert 2<=len(nodes)<=62, (name,len(nodes))
        groups.append([name,nodes])
        print(ids[name],name,len(nodes))
    obs.tofile('fixed.bin')
    json.dump(groups,open('pins.json','w'))
    with open('pins.txt','w') as f:
        print(w,h,len(groups),file=f)
        for i,(name,nodes) in enumerate(groups):
            print(i+1,len(nodes),int(name in profile['top_only']),file=f)
            for ref,x,y,l in nodes:print(x,y,l,file=f)
def convert(folder):
    routes={}
    groups=json.load(open('pins.json'))
    data=open(folder+'/paths.txt').read().splitlines()
    for s in data:
        k,*path=map(int,s.split())
        name=groups[k-1][0]
        lines=routes.setdefault(name,[])
        i=0
        while i+1<len(path):
            j=i+1
            while j+1<len(path) and path[j+1]-path[j]==path[i+1]-path[i]:j+=1
            a,b=path[i],path[j]
            if a//N!=b//N:lines.append([2,xy(a),xy(a),.56,.3])
            else:lines.append([a//N,xy(a),xy(b),width,0])
            i=j
    json.dump(routes,open(folder+'/tracks.json','w'))
if __name__=='__main__':
    if len(sys.argv)>1:convert(sys.argv[1])
    elif Path('margin.txt').exists():make(float(Path('margin.txt').read_text()))
    else:make()
