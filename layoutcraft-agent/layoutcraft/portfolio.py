"""One schematic, shared evidence, immutable kernel incumbent, independent repair trials."""
from copy import copy,deepcopy
from math import dist
from pathlib import Path
from time import monotonic
import json
from .project import MM,canonical,digest,save,sha
from .agent import Agent
from .models import Models, StopRun
from .kernel import Kernel
from .geometry import pads,errors,mst
from .protection import holes,mechanical,compare,cost
from .compact import finish
from .rulebook import signature

def read(path):return json.loads(path.read_text())

SIGNAL="""Independently inspect these measured PCB nets. There are no suggested findings.
Find one specific weak return reference, long detour or excess transitions. Choose a repair.
Return ONLY one JSON object with keys net, metric, fix, reason. Copy net exactly.
metric must be gap_mm, length_mm or vias and have positive value. fix must be reserve or priority.
reserve routes the chosen net early then discourages other signals on its opposite side.
priority changes the escape order. reason is your short explanation of observed issue and expected effect.
Do not invent specifications. Return {} if you have no finding."""
LOCAL="""Independently inspect measured signal lengths, reference gaps and pin locations in mm.
Choose a net for which moving or rotating an endpoint might shorten the connection or reduce reference gaps.
Return ONLY one JSON object with keys net, metric, fix, reason. Copy net exactly.
metric must be length_mm or gap_mm with positive value. fix must be slide or orient.
slide tests moving an endpoint toward its peers. orient tests 90/180/270 degree rotations and small translations.
reason is your short explanation of observed issue and expected effect. No invented specifications.
Return {} if you have no finding."""
PROMPTS={'signal':SIGNAL,'placement':LOCAL}
OPS={'signal':('priority','reserve'),'placement':('slide','orient')}

def packet(d,p,m,stage):
    """Build a new observation from measured nets. No proposal, prior vote, score or actor IDs."""
    pp=list(pads(d,p["poses"]))
    data=[]
    for n,x in m['pdn']['critical'].items():
        sites=[dict(pin=t['ref']+'.'+t['pin'],xy=[round(t[k]/MM,3) for k in ('x','y')]) for t in pp if t['net']==n]
        data.append(dict(net=n,tier=x['tier'],length_mm=x['length_mm'],gap_mm=x['gap_mm'],
                         vias=x['vias'],covered_pct=x['covered_pct'],pads=sites))
    return dict(size_mm=[x/MM for x in p['size']],nets=data,
                locked=sorted(d["c"]["fixed"]),bound_edges=d["c"]["sides"]) 

def bind(msg,frame,stage):
    if msg=={}:return {}
    if not isinstance(msg,dict) or set(msg)!={'net','metric','fix','reason'}:raise ValueError('proposal fields')
    if not all(type(v)==str and 0<len(v.strip())<=400 for v in msg.values()):raise ValueError('proposal type')
    rows={r['net']:r for r in frame['nets']}
    n,k=msg['net'],msg['metric']
    if msg['fix'] not in OPS[stage] or n not in rows or k not in ('length_mm','gap_mm','vias') or rows[n][k]<=0:
        raise ValueError('unsupported repair or absent evidence')
    if stage=='placement' and k=='vias':raise ValueError('wrong metric')
    return dict(**msg,observed=rows[n][k],evidence_hash=digest(frame))

def proposal(d,plan,p,action):
    """One bounded, local change. The model does not set coordinates, rules or verdicts."""
    net,fix=action["net"],action["fix"]
    if net not in d["nets"]:raise ValueError("Unknown net")
    order=list(dict.fromkeys(d['c']['critical']+[net]+d["route_first"]))
    d['route_first']=order
    d['repair_target']=dict(net=net,fix=fix)
    if fix in OPS['signal']:
        q=deepcopy(p)
        q['search']['style']=(q['search']['style']+1)%3 if fix=='priority' else q['search']['style']
        return finish(d,plan,q,q['search']['decouple'])
    locked=set(d['c']['fixed'])|set(holes(d))
    endpoints={r for r,_ in d['nets'][net] if r not in locked and len(d['items'][r]['pins'])<16}
    def span(v):
        points=[(t['x'],t['y']) for t in pads(d,v['poses']) if t['net']==net]
        return sum(dist(a,b) for a,b in mst(points))
    rows=[]
    for r in sorted(endpoints):
        x,y,a=p['poses'][r]
        for da in ([0] if fix=='slide' else [90,180,270]):
            for dx,dy in [(0,0),*((i*j,k*j) for j in (.5,1,2,3,4) for i,k in [(1,0),(0,1),(-1,0),(0,-1)])]:
                pose=[x+int(dx*MM),y+int(dy*MM),(a+da)%360]
                if pose==[x,y,a]:continue
                child={**p,'poses':{**p['poses'],r:pose}}
                if errors(d,child):continue
                mech=mechanical(d,child)
                if mech["excess_mm"]>p["mechanical"]["excess_mm"]+.1:continue
                rows.append((span(child),abs(dx)+abs(dy),r,pose))
    for _,_,r,pose in sorted(rows)[:10]:
        child=deepcopy(p)
        child['poses'][r]=pose
        child['search'].update(parent=p['id'],moved=r)
        result=finish(d,plan,child,child['search']['decouple'])
        if result:return result
    raise ValueError('No legal local placement')

class Repair(Agent):
    def design_schemes(self,base,raw,extra):
        src=self.parent
        d=self.d=read(src/'design.json')
        if any(digest(d[k])!=digest(base[k]) for k in ['source_hash','items','nets','context']):
            raise ValueError('Source or installed footprint changed')
        self.plan=read(src/'plan.json')
        self.engineering=read(src/'engineering.json')
        self.source_plan=read(src/'source-plan.json')
        self.manuals=read(src/'manuals.json')
        self.kernel=Kernel(d,self.plan)
        before=read(src/'delivery/snapshot.json')['candidate']
        p=proposal(d,self.plan,before,self.action)
        if not p:raise ValueError('Repair infeasible')
        for name in ('engineering','manuals','plan','source-plan','circuit-policy','rule-constraints'):
            save(self.path/(name+'.json'),read(src/(name+'.json')))
        save(self.path/'design.json',d)
        self.manifest.update(parent_board=sha(src/read(src/'manifest.json')['pcb']),
            intervention=self.action,scheme=self.engineering['selected'],strategy=self.plan["strategy"],
            manuals_hash=digest(self.manuals),circuit_hash=digest(d['circuit_policy']),
            router=d['router'],rules_signature=signature(d),contract_hash=digest(d['c']),
            design_sha256=sha(self.path/'design.json'),engineering_sha256=sha(self.path/'engineering.json'))
        self.add([p])
        self.preferred=p['id']

def entry(root,key):
    path=root/key
    ma=read(path/'manifest.json')
    row=dict(status=ma['status'],reason=ma['reason'],manifest=sha(path/'manifest.json'),writes=ma['writes'],calls=ma['calls'])
    if ma['status']!='DELIVERED':return row
    v=ma['verification']
    if v['status']!='PASS' or v['board_sha256']!=sha(path/ma['pcb']) or sha(path/'design.json')!=ma['design_sha256']:
        raise ValueError("Unverified board")
    if sha(path/'delivery/snapshot.json')!=ma['snapshot_sha256']:raise ValueError('Snapshot changed')
    m=v['rules']['joint']
    if not m.get('pdn') or 'critical' not in m['pdn']:raise ValueError('Protected comparison needs a single known two-layer ground')
    return dict(**row,pcb=key+'/'+ma['pcb'],board=v["board_sha256"],snapshot=ma["snapshot_sha256"],
                geometry=v['readback_hash'],cost=cost(m),source=ma['source_hash'],metrics=m)

def choose(rows,baseline,key,reference,action=None):
    candidate=rows[key]
    record=dict(incumbent=baseline,candidate=key,selected=baseline,blocked=[])
    if candidate['status']!='DELIVERED':
        record['blocked']=['status:'+candidate['status']]
        return record
    if baseline is None:
        record['selected']=key
        return record
    prev=rows[baseline]
    errors=record['blocked']
    for name in dict.fromkeys([reference,baseline]):
        if not name:continue
        origin=rows[name]
        if candidate['source']!=origin['source']:raise ValueError('Changed schematic')
        errors.extend(name+':'+s for s in compare(origin['metrics'],candidate['metrics']))
    if action:
        new=candidate["metrics"]["pdn"]["critical"].get(action["net"],{}).get(action['metric'])
        record["target_after"]=new
        if new is None or new>=action['observed']:errors.append('target_not_improved')
    if candidate['cost']>=prev['cost']:errors.append('no_cost_gain')
    if not errors:record['selected']=key
    return record

def run(opts):
    """Each stage runs once. K, K+A, K+A+B share the exact preceding artifact."""
    from .report import render
    root=Path(opts.out).resolve()
    root.mkdir(parents=True,exist_ok=False)
    def log(stream,**event):
        with (root/(stream+'.jsonl')).open('a') as f:f.write(canonical(event)+'\n')
    source=sha(opts.schematic)
    def contracts():
        sch=Path(opts.schematic)
        return [sha(p) if p and Path(p).exists() else None for p in
                [sch,opts.contract,opts.rules_profile,sch.with_suffix('.kicad_pro'),sch.with_suffix('.kicad_dru')]]
    frozen=contracts()
    rows={}
    reviews=[]
    comparisons=[]
    outputs={}
    book=dict(version=14,source=source,inputs=frozen,results=rows,outputs=outputs,
              reviews=reviews,comparisons=comparisons,status='STARTED')
    path=root/'portfolio.json'
    save(path,book)
    def trial(key,parent=None,action=None):
        if contracts()!=frozen:raise ValueError('Inputs changed')
        o=copy(opts)
        o.out=str(root/key)
        o.no_b=True
        if key!='a':o.driver='rules'
        if action:
            o.optimize_rounds=0
            o.writes=min(3,opts.writes)
            agent=Repair(o)
            agent.parent=root/parent
            agent.action=action
        else:agent=Agent(o)
        agent.run()
        if contracts()!=frozen:raise ValueError('Inputs changed')
        rows[key]=entry(root,key)
        save(path,book)
        if rows[key]['status']=='DELIVERED':render(agent)
        return rows[key]['status']=='DELIVERED'
    baseline='kernel' if trial('kernel') else None
    outputs['kernel']=baseline
    save(path,book)
    winner=baseline
    if opts.driver!='rules':
        trial('a')
        choice=choose(rows,winner,'a',baseline)
        winner=outputs['a']=choice['selected']
        comparisons.append(choice)
        save(path,book)
    if winner and not opts.no_b and opts.driver!='rules':
        # B sees a single measured board. Two independent diagnostics, with no prior opinion.
        parent=winner
        d=read(root/parent/'design.json')
        p=read(root/parent/'delivery/snapshot.json')['candidate']
        m=rows[parent]['metrics']
        models=Models(opts,log,monotonic()+opts.seconds)
        for stage,prompt in PROMPTS.items():
            if not m['pdn']['critical'] or models.count['B']>=opts.reviews:break
            frame=packet(d,p,m,stage)
            save(root/(stage+'.json'),frame)
            repair={}
            for i in range(2):
                if models.count['B']>=opts.reviews:break
                text=prompt if not i else prompt+' Return valid JSON with exactly the four requested keys. Use a measured net and a valid fix.'
                try:answer=models.ask("B",stage,text,frame,lambda msg:bind(msg,frame,stage))
                except StopRun:answer=[]
                if isinstance(answer,dict):
                    repair=answer
                    break
            key='b-'+stage
            reviews.append(dict(stage=stage,source_board=rows[parent]['board'],request=digest(frame),action=repair))
            save(path,book)
            if not repair:continue
            trial(key,parent,repair)
            choice=choose(rows,winner,key,baseline,repair)
            if parent!=winner and rows[key]['status']=='DELIVERED':
                blockers=compare(rows[parent]['metrics'],rows[key]['metrics'])
                if blockers:
                    choice['blocked'].extend('a_control:'+x for x in blockers)
                    choice['selected']=winner
            winner=choice['selected']
            comparisons.append(choice)
            save(path,book)
        book['review_calls']=models.count['B']
        outputs['ab']=winner
    book.update(status='DELIVERED' if winner else 'STOPPED',winner=winner)
    if winner:book['pcb']=rows[winner]['pcb']
    if (root/'decisions.jsonl').exists():book['decision_hash']=sha(root/'decisions.jsonl')
    save(path,book)
    return book

def audit(root,verify):
    """Recompute the evidence, B action and branch decision, including rejected legal boards."""
    b=read(root/'portfolio.json')
    rows=b['results']
    proofs={}
    if set(rows)-{'kernel','a','b-signal','b-placement'}:raise ValueError('Unknown branch')
    for key,r in rows.items():
        if entry(root,key)!=r:raise ValueError('Branch changed')
        if r['status']=='DELIVERED':
            if r['source']!=b['source']:raise ValueError('Mismatched schematic')
            proofs[key]=verify(root/key)
    k='kernel' if 'kernel' in proofs else None
    outs={'kernel':k}
    claims=[]
    current=k
    if 'a' in rows:
        claims.append(choose(rows,current,'a',k))
        current=outs['a']=claims[-1]['selected']
    parent=current
    if 'review_calls' in b:
        journal=root/'decisions.jsonl'
        if journal.exists() and sha(journal)!=b.get('decision_hash'):raise ValueError('Reviewer ledger changed')
        log=[json.loads(s) for s in journal.read_text().splitlines()] if journal.exists() else []
        if b['review_calls']!=len(log):raise ValueError('B budget')
        if [x['stage'] for x in b['reviews']]!=list(PROMPTS)[:len(b['reviews'])]:raise ValueError('Review order')
        if set(key for key in rows if key.startswith("b-"))!={'b-'+v['stage'] for v in b['reviews'] if v['action']}:
            raise ValueError('Repair branch mismatch')
        for r in b['reviews']:
            stage=r['stage']
            key='b-'+stage
            d=read(root/parent/'design.json')
            p=read(root/parent/'delivery/snapshot.json')['candidate']
            frame=packet(d,p,rows[parent]['metrics'],stage)
            if (r['source_board']!=rows[parent]['board'] or frame!=read(root/(stage+'.json')) or
                    digest(frame)!=r['request']):raise ValueError('Review evidence changed')
            action=r['action']
            if not action:continue
            raw={z:action[z] for z in ['net','metric','fix','reason']}
            if action!=bind(raw,frame,stage) or not any(x.get('accepted')==action and x['stage']==stage
                    and x['request_hash']==digest(frame) for x in log):raise ValueError('Changed repair')
            if key in proofs:
                plan=read(root/parent/'plan.json')
                expected=proposal(d,plan,p,action)
                if (expected!=read(root/key/'delivery/snapshot.json')['candidate'] or
                    d!=read(root/key/'design.json')):raise ValueError('Repair geometry or policy changed')
            result=choose(rows,current,key,k,action)
            if parent!=current and key in proofs:
                reasons=compare(rows[parent]['metrics'],rows[key]['metrics'])
                if reasons:
                    result['blocked'].extend('a_control:'+x for x in reasons)
                    result['selected']=current
            claims.append(result)
            current=result['selected']
        outs['ab']=current
    if not current or b['status']!='DELIVERED' or b['outputs']!=outs or b['comparisons']!=claims or b['winner']!=current or b['pcb']!=rows[current]['pcb']:
        raise ValueError('Invalid selection')
    return dict(status='PASS',outputs=outs,pcb=b['pcb'],proofs={k:v['readback_hash'] for k,v in proofs.items()})

