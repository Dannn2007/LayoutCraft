"""KiCad boundary: no direct writes to the caller's project."""
from pathlib import Path
import json,subprocess,shutil,sys,os,hashlib,collections,math
from .field import measure
from layoutcraft.patch_maze import shape
import shapely as sh
from layoutcraft.unified.acceptance import read,write
P=Path(__file__).parent.resolve()
K=Path('/Applications/KiCad/KiCad.app/Contents')
KC=os.environ.get('KC',str(K/'MacOS/kicad-cli'))
PYK=os.environ.get('KICAD_PYTHON',str(K/'Frameworks/Python.framework/Versions/Current/bin/python3'))
def run(cmd,path,timeout=130,cwd=None):
    with open(path,'a')as f:
        subprocess.run(list(map(str,cmd)),check=True,stdout=f,stderr=f,timeout=timeout,cwd=cwd)

def pcb(d):
    p=list(Path(d).glob('*.kicad_pcb'))
    if len(p)!=1:raise ValueError('Exactly one board required.')
    return p[0]
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def clone(src,d):
    d.mkdir(exist_ok=False,parents=True)
    for f in src.parent.iterdir():
        if f.is_symlink():raise ValueError('Symlinks not supported')
        if f.is_file() and (f==src or f==src.with_suffix('.kicad_pro') or f.suffix=='.kicad_sch' or f.name in ('fp-lib-table','sym-lib-table')):
            shutil.copyfile(f,d/f.name)
        if f.is_dir() and f.suffix=='.pretty':
            (d/f.name).mkdir()
            for lib in f.glob('*.kicad_mod'):shutil.copyfile(lib,d/f.name/lib.name)
    if not pcb(d).with_suffix('.kicad_sch').is_file():raise ValueError('Schematic hierarchy required')
def load(d):
    run([PYK,P/'fast.py',d],d/'native.log')
    return read(d/'board.json')
def patch(src,d,delta=None):
    d.mkdir(parents=True,exist_ok=True)
    if delta is not None:write(d/'edit.json',dict({'add':[],'remove':[]},**delta,source=str(src.resolve())))
    run([PYK,P/'edit.py',d],d/'native.log')
    return load(d)
def drc(d):
    run([KC,'pcb','drc','--refill-zones','--schematic-parity','--all-track-errors','--format','json','-o',d/'drc.json',pcb(d)],d/'native.log')
    return read(d/'drc.json')
def sig(j):return collections.Counter((v['severity'],v['type'],tuple(sorted(x['uuid']for x in v['items'])))for v in j['violations'])
def convert(base,d,source='paths',dest='raw'):
    m=read(d/'meta.json');off=[round(v*1e6)for v in m['off']];s=round(m['pitch']*1e6)
    W=m['W'];N=W**2;b=read(base/'board.json');names=m['names'];protected=set(m['epvia'])
    removed=[t['id']for t in b['tracks']+b['vias'] if t['id'] not in protected and t['net']in names]
    def at(i):return [off[0]+i%W*s,off[1]+i%N//W*s]
    add=list(m.get('bridges',[]));vias=list(m.get('studs',[]))
    for row in (d/(source+'.txt')).read_text().splitlines():
        i,*path=map(int,row.split());n=names[i-1];a=0
        for k in range(1,len(path)):
            if k+1<len(path) and path[k+1]+path[k-1]==path[k]*2:continue
            u,v=path[a],path[k];a=k
            if abs(u-v)==N:vias.append(dict(net=n,width=560000,drill=300000,at=at(u)))
            elif u!=v:
                if u//N!=v//N:raise ValueError('Invalid transition')
                add.append(dict(net=n,a=at(u),b=at(v),layer=b['layers'][u//N],width=m['widths'].get(n,130000)))
    return patch(base,d/dest,dict(remove=removed,add=add,vias=vias))

def process(src,d,base,pol,script):
    run([sys.executable,P/script,src,d,base,pol['reference']],d.parent/(d.name+'.log'))
    return patch(src,d)

def continuity(d):
    b=read(d/'board.json');label=read(d/'islands.json')
    by=collections.defaultdict(list)
    for p in b['pads']:
        if p['pin'] and p['net']:by[p['net']].append(p['id'])
    pairs=set();splits={}
    for n,ids in by.items():
        groups={label[n][i]for i in ids}
        if len(groups)>1:splits[n]=len(groups)
        for k,i in enumerate(ids):
            for j in ids[:k]:
                if label[n][i]==label[n][j]:pairs.add(tuple(sorted((i,j))))
    return pairs,splits,sum(len(v)>1 for v in by.values())

def compare(base,d,pol):
    o=read(base/'board.json');b=read(d/'board.json')
    before=read(base/'drc.json');after=read(d/'drc.json');old=sig(before);new=sig(after)
    p,_,_=continuity(base);q,s,t=continuity(d)
    def geom(b,n,z):return sh.union_all([shape(k['polygons'])for k in b['planes']if k['net']==n and k['layer']==z])
    copper=[]
    for n in pol['preserve']+[pol['reference']]:
        for z in b['layers']:
            a,c=geom(o,n,z),geom(b,n,z)
            if not a.area and not c.area:continue
            copper.append(dict(net=n,layer=z,before=a.area*1e-12,after=c.area*1e-12,lost=(a-c).area*1e-12))
    def locked(x):return {t['id']:t for t in x['tracks']+x['vias']if t['locked'] or t['net']in pol['preserve']}
    def sections(f):
        import re
        return [s.split('\n\t\t(filled_polygon')[0].strip()for s in re.findall(r'(?ms)^\t\((?!segment\b|via\b).*?(?=^\t\(|^\)$)',f.read_text())]
    data=dict(board=sha(pcb(d)),frozen=sections(pcb(d))==sections(pcb(base)) and all(o[k]==b[k]for k in ('parts','pads','layers','outline','keepouts')),
              project=all(sha(x)==sha(d/x.relative_to(base)) for x in base.rglob('*')if x.is_file()and x.suffix in ('.kicad_pro','.kicad_sch','.kicad_mod')),
              power=locked(o)==locked(b) and not any(r['lost']>1e-7 for r in copper if r['net']in pol['preserve']),
              planes=copper,lost=len(p-q),kept=len(p&q),gained=len(q-p),total=t,complete=t-len(s),splits=s,
              opens=len(after['unconnected_items']),new=list((new-old).elements()),parity=len(after.get('schematic_parity',[])),
              violations=collections.Counter(v['type'] for v in after['violations']),vias=len(b['vias']),length=sum(t['length']for t in b['tracks'])/1e6,
              same_face=all(t['net']not in pol['same_face']or t.get('layer')=='F.Cu'for t in b['vias']+b['tracks']),
              width=all(t['width']>=260000 for t in b['tracks'] if t['net'] in pol['supply']))
    data['ok']=all(data[k] for k in ('width','power','project','same_face','frozen'))and not any(data[k]for k in ('lost','opens','splits','new','parity'))
    write(d/'audit.json',data)
    return data

