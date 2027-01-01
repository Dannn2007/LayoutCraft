"""Determine the first 5 um phase erosion permitting escape of all GNDPWR pads.
This is an optimistic single-net connectivity test with 8-neighbour moves.
"""
from grid import *
from scipy.ndimage import label
import contextlib,io
for microns in range(25,151,5):
    with contextlib.redirect_stdout(io.StringIO()):make(microns/1000)
    pins=json.load(open('pins.json'))
    idx,term=next((i+1,nodes) for i,(net,nodes) in enumerate(pins) if net==profile['escape_rail'])
    obs=np.fromfile('fixed.bin',dtype=np.int16).reshape((3,h,w))
    ok=(obs==0)|(obs==idx)
    a,c=label(ok[0],np.ones((3,3)))
    b,d=label(ok[1],np.ones((3,3)))
    valid=ok.all(axis=0)
    parent=list(range(c+d+2))
    def find(x):
        while parent[x]!=x:x=parent[x]
        return x
    def join(i,j):parent[find(i)]=find(j)
    for pair in np.unique(a[valid]*(d+1)+b[valid]):
        i,j=divmod(pair,d+1)
        join(i,c+j)
    cc=set()
    for ref,x,y,l in term:
        if l==3:join(a[y,x],c+b[y,x])
    for ref,x,y,l in term:cc.add(find(a[y,x] if l&1 else c+b[y,x]))
    print(microns,len(cc),flush=True)
    if len(cc)==1:
        Path('margin.txt').write_text(str(microns/1000))
        break
else:raise RuntimeError('no single-net escape')
