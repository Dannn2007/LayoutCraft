from .geometry import *
from .conflict import Index
from .. import board as io

def decode(b,folder,file='local.txt'):
    m=io.read(folder/'meta.json')
    W=m['W'];N=W**2;ts=[]
    def point(a):
        return [round((j*m['pitch']+u)*1e6) for j,u in zip((a%W,a%N//W),m['off'])]
    for row in (folder/file).read_text().splitlines():
        i,*chain=map(int,row.split());u=chain[0];n=m['names'][i-1]
        for j,v in enumerate(chain[1:],1):
            if j+1<len(chain)and v*2==chain[j+1]+chain[j-1]:continue
            if u//N!=v//N:ts.append(thru(b,dict(net=n,at=point(u),width=560000,drill=300000)))
            elif u!=v:ts.append(track(n,b['layers'][u//N],point(u),point(v),m['widths'].get(n,130000)))
            u=v
    return ts

