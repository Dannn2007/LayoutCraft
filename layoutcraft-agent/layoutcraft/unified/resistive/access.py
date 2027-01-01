"""Sub-grid access to a routed reference trunk at legal width.
Search intervals between inflated obstacle events instead of rounding them to the maze.
"""
import math,collections,itertools
import shapely as sh
from layoutcraft.patch_maze import shape

def access(b,labels,pol):
    ref=pol['reference'];width=130000;r=width/2;gap=130500
    lab=labels[ref]
    pads=[p for p in b['pads'] if p['net']==ref and p['pin']]
    main=collections.Counter(lab[p['id']]for p in pads).most_common(1)[0][0]
    result=[];seen={main}
    for p in pads:
        if lab[p['id']]in seen:continue
        a=tuple(p['at']);window=sh.Point(a).buffer(6000000)
        choices=[]
        for z in p['shapes']:
            events=[];obs=[];targets=[]
            def avoid(g,offset):
                if not window.intersects(g):return
                hull=g.buffer(offset+r,quad_segs=64)
                obs.append(hull);events.append(hull.bounds)
            for t in b['tracks']:
                if t['layer']!=z:continue
                g=sh.LineString([t['a'],t['b']])
                if t['net']!=ref:avoid(g,t['width']/2+gap)
                elif lab.get(t['id'])==main and window.intersects(g):targets.append(g)
            for v in b['vias']:
                if v['net']!=ref:avoid(sh.Point(v['at']),max(v['width']/2,v['drill']/2+200000)+gap)
            for q in b['pads']:
                if q['net']==ref:continue
                if z in q['shapes']:avoid(shape(q['shapes'][z]),gap)
                if q['drill'][0]:avoid(sh.Point(q['at']),max(q['drill'])/2+200000+gap)
            for q in b['keepouts']:
                if q['layer']==z and q['tracks']:avoid(shape(q['polygons']),500)
            for q in b['planes']:
                if q['layer']==z and q['net']!=ref:avoid(shape(q['polygons']),gap+18000)
            obstacles=sh.union_all(obs)
            sh.prepare(obstacles)
            border=shape(b['outline']).buffer(-351000-r)
            for axis in (0,1):
                side=1-axis
                edges=sorted(set(round(row[i])for row in events for i in [axis,axis+2]))
                lanes={a[axis]}|{round((u+v)/2)for u,v in zip(edges,edges[1:])}
                for lane in sorted(lanes,key=lambda x:(abs(x-a[axis]),x)):
                    if abs(lane-a[axis])>3000000:continue
                    def point(q,t):return (q,t)if axis==0 else(t,q)
                    corner=point(lane,a[side])
                    if obstacles.intersects(sh.LineString([a,corner])):continue
                    for g in targets:
                        x,y=g.coords
                        if x[axis]==y[axis] or not min(x[axis],y[axis])<=lane<=max(x[axis],y[axis]):continue
                        dest=round(x[side]+(lane-x[axis])*(y[side]-x[side])/(y[axis]-x[axis]))
                        span=min(abs(lane-a[axis]),abs(dest-a[side]))
                        for cut in sorted({0,min(250000,span),min(120000,span),min(65000,span),span},reverse=True):
                            q=point(lane-int(math.copysign(cut,lane-a[axis])),a[side])
                            h=point(lane,a[side]+int(math.copysign(cut,dest-a[side])))
                            pts=[k for k,_ in itertools.groupby([a,q,h,point(lane,dest)])]
                            if len(pts)<2:continue
                            g2=sh.LineString(pts)
                            if g2.length>5500000 or obstacles.intersects(g2)or not border.covers(g2):continue
                            choices.append((g2.length+(300000 if cut==0 and span else 0),z,pts))
        if choices:
            _,z,path=min(choices)
            result.extend(dict(a=u,b=v,net=ref,layer=z,width=width)for u,v in zip(path,path[1:]))
            seen.add(lab[p['id']])
    return dict(add=result)

