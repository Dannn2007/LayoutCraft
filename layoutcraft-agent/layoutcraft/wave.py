"""Native wave search. Every call uses local scratch, with a portable Python fallback."""
from pathlib import Path
from functools import lru_cache
from tempfile import TemporaryDirectory
import ctypes as ct,subprocess,shutil,sys,time
import numpy as np
from .router import NoRoute
from . import grid

@lru_cache(maxsize=1)
def library():
    cc=shutil.which('clang++') or shutil.which('g++')
    if not cc:return None
    try:
        with TemporaryDirectory(prefix='lc-wave-') as tmp:
            obj=Path(tmp)/'wave.so'
            subprocess.run([cc,'-std=c++17','-O3','-fPIC','-dynamiclib' if sys.platform=='darwin' else '-shared',
                            str(Path(__file__).with_suffix('.cpp')),'-o',str(obj)],timeout=20,check=True,capture_output=True)
            fn=ct.CDLL(str(obj)).wave
            i,b=ct.c_int,ct.c_void_p
            fn.argtypes=[i,i,b,b,b,i,b,i,i,b,i,b,b,ct.c_double]
            fn.restype=i
            return fn
    except (OSError,subprocess.SubprocessError):return None

def blockers(space,front):
    # Attribute only the attempted frontier, not every track on the board.
    for z,index in enumerate([*space.lines,space.holes]):
        for shape,margin,owner in index.rows:
            if owner not in space.routed:continue
            key=shape,margin+(10000 if z!=2 else 500),space.step
            if key not in space.cache:continue
            i,j,k,l,occupied=space.cache[key]
            hits=int(front[z,j:l,i:k][occupied].sum())
            if hits:space.hits[owner]+=hits

def path(space,starts,goals,deadline,attempt):
    fn=library()
    if fn is None:
        space.stats['fallback']=True
        return grid.path(space,starts,goals,deadline,attempt)
    if not hasattr(space,"masks"):space.masks=grid.raster(space)
    w,h,layers,cost=space.masks
    area=w*h
    mask=np.frombuffer(layers,dtype='uint8').reshape(3,h,w).copy()
    for z in {0,1}-space.faces:mask[z,:,:]=1
    for x,y in space.new_vias:
        x,y=x//space.step,y//space.step
        r=space.via_spacing/space.step
        u,v=int(max(0,x-r)),int(max(0,y-r))
        i,j=int(min(w,x+r+1)),int(min(h,y+r+1))
        mask[2,v:j,u:i]|=((np.arange(u,i)-x)**2+(np.arange(v,j)[:,None]-y)**2<=r*r)
    def indices(points):
        return np.array(sorted(x+w*y+area*z for x,y,z in points if not mask[z,y,x]),dtype='int32')
    a,b=indices(starts),indices(goals)
    if not len(a) or not len(b):raise NoRoute("No accessible grid contact",space.net)
    # For a single trapped terminal, explore its side first.
    flip=len(a)==1 and len(b)>1
    if flip:a,b=b,a
    via=630 if space.avoid_vias else (300,230,390)[attempt%3]
    via=getattr(space,"via_price",via)
    if len(space.faces)<2 or not space.policy['via_allowed'] or space.available()==0:via=0
    front=np.zeros_like(mask)
    out=np.empty(65536,dtype='int32')
    visits=np.zeros(2,dtype='int32')
    if time.monotonic()>deadline:raise TimeoutError("Wave deadline")
    n=fn(w,h,mask.ctypes.data,cost,a.ctypes.data,len(a),b.ctypes.data,len(b),via,
         out.ctypes.data,len(out),front.ctypes.data,visits.ctypes.data,deadline-time.monotonic())
    for k,v in zip(('relaxed','heading'),visits):space.stats[k]+=int(v)
    space.stats["waves"]+=1
    if n==-2:raise TimeoutError("Wave deadline")
    if n<=0:
        blockers(space,front)
        raise NoRoute({0:'Blocked wave',-3:'Bounded wave exhausted'}.get(n,'Invalid wave state'),space.net)
    result=[(i%w,(i%area)//w,i//area) for i in out[:n].tolist()]
    return result[::-1] if flip else result

