"""Reuse the exhaustive graph generator. Replace the exact extremum oracle by the capped-count DP."""
import coupled as base
old=base.coupled
def dynamic(ab,cd,labels,exact=True):
 if not exact:return old(ab,cd,labels,False)
 ta,qa,pa=ab;tb,qb,pb=cd
 e0=next(e for r,e in tb if r==0)
 dims=[(s,e) for s,e in tb if s>0]
 best=-10**5
 for r,e in ta:
  groups=[lab&e for lab in labels if lab&e]
  if r+len(groups)-qb<=best:continue
  # All groups that can be deleted in the other phase use such a column.
  live=[g for g in groups if not g & ~e0]
  dp={(0,)*len(dims)}
  for g in live:
   dp={tuple(min(s,x+int(not (v&b))) for x,(s,v) in zip(state,dims)) for state in dp for b in base.bits(g)}
  phi=min(max([0]+[s-v for v,(s,_) in zip(state,dims)]) for state in dp)
  best=max(best,r+len(groups)-max(qb,len(live)+phi))
 return best
if __name__=='__main__':
 import inspect
 # Use the same experiment without changing the first results.
 base.coupled=dynamic
 exec(inspect.getsource(base.exercise).replace("small.json","dpcheck.json"),vars(base))
 base.exercise()
 assert base.read(base.X/'small.json')==base.read(base.X/'dpcheck.json')
