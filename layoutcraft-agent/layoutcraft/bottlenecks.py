"""Distinct failed searches, not raw A* hits or just the final error."""
from collections import Counter,defaultdict
from .project import digest

def blocking(log,net):
    return sorted({k for r in log.get("local_repairs",[]) if r.get("target")==net
                   for k in list(r.get("blockers") or {})+list(r.get("protected") or []) if k!=net})

def diagnose(d,rows,history=()):
    counts=Counter()
    layouts=defaultdict(set)
    overlaps=defaultdict(Counter)
    peaks=defaultdict(int)
    evidence=[]
    def record(i,n,attempts,peak,blocked):
        if not n or len(d["nets"].get(n,[]))<2:return
        counts[n]+=attempts
        layouts[n].add(i)
        peaks[n]=max(peak,peaks[n])
        overlaps[n].update(blocked)
    for phase in history:
        for e in phase.get("failures",[]):
            evidence.append(e)
            record(e["id"],e["net"],1,e["completed"],e["blocked"])
    for row in rows:
        log=row.get("search_log") or {}
        events=log.get("restarts") or []
        if not events and row["status"]=="NO_ROUTE":
            n=row.get("net") or log.get("target")
            events=[dict(net=n,completed=log.get("completed",0),blocked=blocking(log,n))]
        for event in events:
            n=event.get("net")
            if not n:continue
            e=dict(id=row["id"],net=n,completed=event.get("completed",0),blocked=sorted(set(event.get("blocked",[]))))
            evidence.append(e)
            record(e["id"],n,1,e["completed"],e["blocked"])
    ranked=[]
    for n,k in counts.items():
        members=sorted(r for r,it in d["items"].items() if n in it["pins"].values())
        recurring={b:j for b,j in overlaps[n].most_common(5) if j>=2}
        g=d["joint"]["groups"]
        kind=("power_access" if n in g["ground"]+g["supply"] else
              "shared_corridor" if recurring else "bank_escape" if any(
              len(d["items"][r]["pins"])>=16 for r in members) else "span")
        ranked.append(dict(net=n,attempts=k,layouts=len(layouts[n]),deepest=peaks[n],refs=members,
                           recurring_blockers=recurring,hypothesis=kind))
    ranked.sort(key=lambda q:(-q["layouts"],-q["attempts"],-q["deepest"],q["net"]))
    promote=[q["net"] for q in ranked if q["attempts"]>=2 and q["net"] not in d["c"]["planes"]]
    return dict(ranked=ranked,promote=promote,evidence=digest(evidence)),evidence

