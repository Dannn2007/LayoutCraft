"""Finite-domain slot search. Infeasibility applies only to the supplied slot partition."""
from math import hypot,ceil
from .project import MM,digest
from .geometry import transform

def stamp(obj):
    obj["kernel_version"]="planner-0.7"
    return dict(obj,hash=digest(obj))

def solve(problem,budget=10000):
    """Minimum cost injective assignment. Costs and dimensions are nonnegative."""
    domains=problem["domains"]
    k=problem.get("top",1)
    if not 1<=k<=32 or any(v["cost"]<0 for opts in domains.values() for v in opts):
        raise ValueError("Invalid CSP cost or top-K")
    count=0
    expired=False
    def search(active,first=False):
        best=[]
        def dfs(remaining,occupied,total,solution):
            nonlocal count,expired
            if expired or (first and best): return
            count+=1
            if count>budget:
                expired=True
                return
            if not remaining:
                best.append({"assignment":dict(solution),"cost":total})
                best.sort(key=lambda b:b["cost"])
                del best[k:]
                return
            available={r:[v for v in domains[r] if v["slot"] not in occupied] for r in remaining}
            if any(not options for options in available.values()): return
            lower=total+sum(min(v["cost"] for v in options) for options in available.values())
            if len(best)==k and lower>=best[-1]["cost"]: return
            r=min(remaining,key=lambda key:(len(available[key]),key))
            seen=set()
            for val in sorted(available[r],key=lambda x:x["cost"]):
                key=(val["slot"],val.get("orientation"),val.get("shape"))
                if key in seen: continue
                seen.add(key)
                solution[r]=val
                dfs([i for i in remaining if i!=r],occupied|{val["slot"]},total+val["cost"],solution)
                del solution[r]
        dfs(active,set(),0,{})
        return best
    active=sorted(domains)
    best=search(active)
    mus=[]
    if not best and not expired:
        core=active[:]
        for key in active:
            trial=[r for r in core if r!=key]
            if not search(trial,True) and not expired: core=trial
        if not expired:
            mus=[{"block":r,"domain":[v["slot"] for v in domains[r]],
                  "measurements":problem.get("excluded",{}).get(r,[]),"relaxable":"partition only"} for r in core]
    status=("solved_feasible" if best else "budget_exceeded") if expired else ("solved_optimal" if best else "infeasible")
    return stamp(dict(status=status,solutions=best,mus=mus,visited=count,scope="finite slot assignment only"))

def cut(rect,n,vertical,ratio=.5):
    if n==1: return [rect]
    a=n//2
    axis=int(vertical)
    x=rect[axis]+round((rect[axis+2]-rect[axis])*(ratio if n==2 else a/n))
    l,r=rect[:],rect[:]
    l[axis+2]=x
    r[axis]=x
    return cut(l,a,not vertical)+cut(r,n-a,not vertical)

def inside(b,s):
    return s[0]<=b[0] and s[1]<=b[1] and b[2]<=s[2] and b[3]<=s[3]

def fast_plans(d,plan,size,variant):
    blocks=plan["blocks"]
    if not 1<=len(blocks)<=8: raise ValueError("E_CAPACITY: maximum 8 blocks")
    c=d["c"]
    W,H=size
    proposals=[]
    seen=set()
    conflicts=[]
    for axis in (variant=="vertical",variant!="vertical"):
        for ratio in (.5,.4,.6):
            slots=cut([0,0,W,H],len(blocks),axis,ratio)
            if digest(slots) in seen: continue
            seen.add(digest(slots))
            domains={}
            excluded={}
            for j,(name,refs) in enumerate(blocks.items()):
                domains[name]=[]
                excluded[name]=[]
                dims=[d["items"][r]["bbox"] for r in refs]
                min_area=sum((b[2]-b[0])*(b[3]-b[1]) for b in dims)
                min_span=max(min(b[2]-b[0],b[3]-b[1]) for b in dims)
                for i,s in enumerate(slots):
                    x,y,u,v=s
                    width,height=u-x,v-y
                    deficit=None
                    if width*height<min_area or min(width,height)<min_span:
                        deficit="envelope"
                    if any(not inside(transform(d["items"][r]["bbox"],c["fixed"][r]),s) for r in refs if r in c["fixed"]):
                        deficit="locked"
                    if any({"left":x,"top":y,"right":W-u,"bottom":H-v}[c["sides"][r]]>c["edge"]+MM
                           for r in refs if r in c["sides"]): deficit="edge_side"
                    if deficit:
                        excluded[name].append({"slot":i,"reason":deficit,"width_um":width//1000,
                            "height_um":height//1000,"min_span_um":min_span//1000})
                        continue
                    preferred=len(slots)-j-1 if variant=="reverse" else j
                    area=width*height
                    for ori in (0,90):
                        penalty=int((width>=height)!=(ori==0))
                        domains[name].append(dict(slot=i,orientation=ori,
                            cost=abs(preferred-i)+min_area/area+.02*penalty,slack_mm2=(area-min_area)/MM**2))
            result=solve(dict(domains=domains,top=5,excluded=excluded))
            if result["mus"]: conflicts.append(result["mus"])
            for row in result["solutions"]:
                mapping={name:slots[val["slot"]] for name,val in row["assignment"].items()}
                owners={r:g for g,rs in blocks.items() for r in rs}
                wiring=0
                for nodes in d["nets"].values():
                    pts=[mapping[owners[r]] for r,_ in nodes]
                    wiring+=sum(max(xs)-min(xs) for xs in ([p[i]+p[i+2] for p in pts] for i in (0,1)))/(2*MM)
                zones=[list(mapping)[i:i+6] for i in range(0,len(mapping),6)]
                proposals.append(dict(slots=mapping,zones=zones,coarse_score=round(row["cost"]+wiring*.03,5),
                                      directions={r:v['orientation'] for r,v in row["assignment"].items()},
                                      slack_pool_mm2=round(sum(v["slack_mm2"] for v in row["assignment"].values()),4)))
    proposals.sort(key=lambda p:p["coarse_score"])
    filtered={}
    for p in proposals: filtered.setdefault(digest(p['slots']),p)
    return list(filtered.values())[:5],conflicts
