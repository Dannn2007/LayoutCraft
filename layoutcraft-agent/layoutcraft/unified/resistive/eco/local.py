"""Local detailed routing with explicit drill clearances and legal via access."""
from .geometry import *
from pathlib import Path
import numpy as np
import subprocess

def build(d):
    exe=d/'local-eco'
    subprocess.run(['clang++','-std=c++17','-O3',str(Path(__file__).with_suffix('.cpp')),'-o',str(exe)],check=True)
    return exe.resolve()

def masks(b,p,n,w,xx,yy):
    tube=sh.box(xx[0]-2000000,yy[0]-2000000,xx[-1]+2000000,yy[-1]+2000000)
    obs=[[],[],[]]
    def put(z,g,r):
        if g.intersects(tube):
            obs[z].append(g.buffer(r+700,quad_segs=48))
    for j,z in enumerate(b['layers']):
        for a in b['pads']:
            if not a['shapes'].get(z):continue
            g=shape(a['shapes'][z])
            if a['net']!=n:put(j,g,130000+w/2)
            put(2,g,480000 if a['net']!=n else 300000)
            if a['drill'][0]:
                h=max(a['drill'])/2;pt=sh.Point(a['at'])
                put(2,pt,h+650000)
                if a['net']!=n:put(j,pt,h+330000+w/2)
        for k in b['keepouts']:
            if k['layer']!=z:continue
            if k['tracks']:put(j,shape(k['polygons']),w/2)
            if k['vias']:put(2,shape(k['polygons']),280000)
        for t in b['planes']:
            if t['layer']==z and t['net']!=n and t['net']in p['preserve']:
                g=shape(t['polygons'])
                put(j,g,150000+w/2);put(2,g,500000)
        for t in b['tracks']:
            if t['net']==n or t['layer']!=z:continue
            g=geo(t)
            put(j,g,(w+t['width'])/2+130000)
            put(2,g,t['width']/2+480000)
        for v in b['vias']:
            g=geo(v);h=v['drill']/2
            if v['net']!=n:put(j,g,max(v['width']/2+130000,h+330000)+w/2)
            put(2,g,max(h+650000,v['width']/2+480000))
    maps=[]
    for j in range(3):
        region=shape(b['outline']).buffer(-353000-(280000 if j==2 else w/2))
        g=sh.union_all(obs[j])
        sh.prepare(region);sh.prepare(g)
        maps.append(~sh.intersects_xy(region,xx,yy[:,None])|sh.intersects_xy(g,xx,yy[:,None]))
    return np.array(maps,dtype='uint8')

def path(exe,b,p,n,a,c,w=130000,step=40000,margin=3000000,via=2400000,bend=140000,origin=None,stay=False):
    xx,yy=[np.arange(min(i,j)-margin,max(i,j)+margin+step,step,dtype='int64')for i,j in zip(a[:2],c[:2])]
    if origin is not None:xx,yy=[u-(u[0]-offset)%step for u,offset in zip([xx,yy],origin)]
    f=masks(b,p,n,w,xx,yy)
    if stay or n in p['same_face']:f[2]=1
    m=len(xx)*len(yy)
    def index(t):
        return int(t[2]*m+round((t[1]-yy[0])/step)*len(xx)+round((t[0]-xx[0])/step))
    def point(k):return [int(xx[k%len(xx)]),int(yy[k%m//len(xx)])]
    line=f'{len(xx)} {len(yy)} {index(a)} {index(c)} {round(via*10/step)} {round(bend*10/step)}\n'
    out=subprocess.check_output([exe],input=line.encode()+f.tobytes(),timeout=10)
    if not out:return None
    raw=list(map(int,out.split()))[::-1];ans=[];u=raw[0]
    for i,v in enumerate(raw[1:],1):
        if i+1<len(raw) and raw[i+1]+raw[i-1]==2*v:continue
        if v//m!=u//m:
            assert point(u)==point(v)
            ans.append(thru(b,dict(net=n,at=point(u),width=560000,drill=300000)))
        else:
            ans.append(track(n,b['layers'][u//m],point(u),point(v),w))
        u=v
    return ans
