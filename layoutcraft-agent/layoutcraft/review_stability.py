"""Two fresh requests with no access to the previous vote. Match evidence, never displayed indices."""
import json
from .project import digest

def mirrored(packet):
    evidence=packet["evidence"]
    menu=evidence["menu"]
    keys=sorted(menu)
    reordered={a:menu[b] for a,b in zip(keys,reversed(keys))}
    return {**packet,"evidence":{**evidence,"menu":reordered}}

def consensus(packet,first,other,second):
    if mirrored(packet)!=other:raise ValueError("Reviewer evidence changed between calls")
    def key(data,finding):
        ref,=finding["evidence"]
        return digest(data["evidence"]["menu"][ref.removeprefix("menu.")])
    keep={key(other,x) for x in second}
    return [x for x in first if key(packet,x) in keep]

def replay(run,entries):
    if len(entries)%2:raise ValueError("Missing paired opinion")
    output=[]
    for i in range(0,len(entries),2):
        a,b=entries[i:i+2]
        if (a["stage"],a["state_version"])!=(b["stage"],b["state_version"]):
            raise ValueError("Mixed reviewer states")
        p,q=[json.loads((run/f"review-input-{k}.json").read_text()) for k in (i+1,i+2)]
        kept=consensus(p,a.get("accepted",[]),q,b.get("accepted",[]))
        output.append({**a,"accepted":kept})
    return output
