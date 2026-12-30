"""Verify the sharp paired formula on all completions of the specified graphs."""
from data import *
from functools import lru_cache
bc=int.bit_count
def bits(n):
 while n:
  a=n&-n;n^=a;yield a
def subsets(n):
 i=n
 while True:
  yield i
  if i==0:break
  i=(i-1)&n
def profile(U,E,labels,A,forbid):
 # U,E bitmasks for internal and external groups' options; forbid is a list of neighbor masks.
 def ok(s):return all(not s&forbid[b.bit_length()-1] for b in bits(s))
 def groups(s):
  return [s&l for l in labels if s&l]
 rows=[]
 for t in subsets(U):
  if ok(t):
   avail=E
   for b in bits(t):avail&=~forbid[b.bit_length()-1]
   rows.append((bc(t),avail))
 q=max(k+max(bc(e&A),int(bool(e))) for k,e in rows)
 p=max(k+len(groups(e)) for k,e in rows)
 return rows,q,p
def coupled(ab,cd,labels,exact=True):
 # ab and cd are phase profiles. Computes upper endpoint of f_a - f_c.
 ta,qa,pa=ab;tb,qb,pb=cd
 best=-10**5
 for count,e in ta:
  pieces=[g&e for g in labels if g&e]
  h=count+len(pieces)
  if h-qb<=best:continue
  top=min([h-qb]+[count-k+sum(bool(x&~z) for x in pieces) for k,z in tb])
  if top<=best:continue
  if not exact:best=top;continue
  # discard dominated columns with more compatibility to the other phase
  choices=[]
  for g in pieces:
   columns={}
   for b in bits(g):
    incidence=sum(1<<i for i,(_,s) in enumerate(tb) if s&b)
    columns[incidence]=b
   choices.append([v for t,v in columns.items() if not any((w!=t and w&t==w) for w in columns)])
  for pick in itertools.product(*choices):
   z=sum(pick)
   other=max(qb,max(k+bc(z&left) for k,left in tb))
   best=max(best,h-other)
   if best==top:break
 return best
def exercise():
 # two internal vertices (same group or distinct), two external groups of two vertices each.
 counter=collections.Counter();step=0;examples={}
 for same in [True,False]:
  labels=([3] if same else [1,2])+[12,48]
  for a in [0,4|16]:
   unknown=[(i,j) for i in [2,3] for j in [4,5] if not (a>>i&1 and a>>j&1)]
   fixed=[(i,j) for i in [0,1] for j in range(2,6)]+([] if same else [(0,1)])
   for mask in range(1<<len(fixed)):
    F=[0]*6
    def link(i,j):F[i]|=1<<j;F[j]|=1<<i
    for group in labels:
     for i,j in itertools.combinations([b.bit_length()-1 for b in bits(group)],2):link(i,j)
    for i,(x,y) in enumerate(fixed):
     if mask>>i&1:link(x,y)
    f=F.copy();worlds=[]
    for z in range(1<<len(unknown)):
     F=f.copy()
     for j,(x,y) in enumerate(unknown):
      if z>>j&1:link(x,y)
     vals=[0]*64
     for s in range(1,64):
      b=s&-s;vals[s]=max(vals[s-b],1+vals[(s-b)&~F[b.bit_length()-1]])
     worlds.append(vals)
    pre=profile(3,60,labels,a,f)
    for deleted in range(64):
     post=profile(3&~deleted,60&~deleted,labels,a,f)
     dd=[v[63]-v[63^deleted] for v in worlds]
     actual=(min(dd),max(dd))
     exact=(-coupled(post,pre,labels),coupled(pre,post,labels))
     fast=(max(0,-coupled(post,pre,labels,False)),coupled(pre,post,labels,False))
     indep=(max(0,pre[1]-post[2]),pre[2]-post[1])
     assert exact==actual and indep[0]<=fast[0]<=exact[0]<=exact[1]<=fast[1]<=indep[1]
     assert sorted(set(dd))==list(range(actual[0],actual[1]+1))
     counter['profiles']+=1;counter['worlds']+=len(dd);counter['improves']+=exact!=indep
     counter['fast_sharp']+=fast==exact
     counter['fast_improves']+=fast!=indep
     counter['exact_known']+=actual[0]==actual[1]
     if a and same and pre[1]==3:
      counter['full']+=1;assert actual==(3-post[2],3-post[1])
     if not min(dd[0],dd[-1])==min(dd) or not max(dd[0],dd[-1])==max(dd):
      counter['endpoints_fail']+=1
     for key,condition in [('extreme',dd[0]==dd[-1] and min(dd)<max(dd)),('fast_loose',fast!=exact),('strict',actual[0]==actual[1] and actual!=indep and actual[0]>0)]:
      if condition and key not in examples:examples[key]=dict(groups=labels,A=a,forbid=f,unknown=unknown,deleted=deleted,D=dd,actual=actual,fast=fast,naive=indep)
 print(dict(counter),examples,flush=True)
 (X/'small.json').write_text(json.dumps(dict(counts=counter,examples=examples),indent=2))
if __name__=='__main__':exercise()
