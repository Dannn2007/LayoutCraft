"""Deduplicate sealed results, not proposals or similar scores."""
from .project import digest
from .review_session import load


def enabled(w):
    return w.manifest.get("phase6",{}).get("version",1)>=2


def state_key(w,folder,result):
    if result.get("status")!="PASS" or not result.get("variant"):
        return None
    design=load(w.folder(result["layout"])/"design.json")
    geometry=load(folder/result["variant"]/"readback.json")
    return digest([geometry,design["c"],design.get("protect"),result.get("trial")])


def duplicate(w,folder,result):
    key=state_key(w,folder,result)
    if key:
        for old in sorted(w.jobs.glob("*/seal.json")):
            j=int(old.parent.name)
            if j>=int(folder.name):
                continue
            path,r=w.checked(j)
            if state_key(w,path,r)==key:
                return j
    return None


def experiment(kind,parent,request):
    # Varying prose or giving an already successful identical search more time
    # does not change a route. Different released nets, attempts and poses do.
    return digest([kind,parent,{k:v for k,v in request.items() if k not in ("expectation","seconds")}])


def guard(w,kind,parent,request):
    if kind not in ("resume","route"):
        return
    key=experiment(kind,parent,request)
    for old in sorted(w.jobs.glob("*/seal.json")):
        path,r=w.checked(int(old.parent.name))
        if r.get("status")=="SEARCH_FAILED":
            before=load(path/"request.json")
            if key==experiment(before["kind"],before["parent"],before["payload"]):
                raise ValueError(f'REPEATED_FAILURE: the same search failed in job {r["job"]}. Inspect its evidence or change a search input.')
        if not r.get("duplicate_of"):
            continue
        if parent==r["job"] and kind=="resume":
            raise ValueError(f'NO_CHANGE: use original job {r["duplicate_of"]} as parent')
        before=load(path/"request.json")
        if key==experiment(before["kind"],before["parent"],before["payload"]):
            raise ValueError(f'NO_CHANGE: job {r["job"]} already reproduced job {r["duplicate_of"]}. Change an actual variable or keep the original.')

def failures(w,diag,ex):
    if getattr(ex,"contact_check",None):
        diag["contact_check"]=ex.contact_check
    repeated=[]
    for old in sorted(w.jobs.glob("*/seal.json")):
        _,r=w.checked(int(old.parent.name))
        before=r.get("diagnostic",{})
        if r.get("status")=="SEARCH_FAILED" and diag.get("reason") and all(
                before.get(k)==diag.get(k) for k in ("net","reason")):
            repeated.append(r["job"])
    if repeated:
        diag.update(repeated_jobs=repeated,repeat_count=len(repeated),
                    limit="Repeated symptom, not proof of a specific root cause. Check which changes actually affected it.")
