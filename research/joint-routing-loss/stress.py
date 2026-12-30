"""Different external signatures, three external groups, nonempty partial anchors."""
from coupled import *
from dpcheck import dynamic
rng=random.Random(702817)
summary=collections.Counter()
for run in range(800):
 labels=[3,12,48,64,128];u=15;v=240
 a=rng.choice((0,16,32,16+64,16+128,32+64+128))
 f=[0]*8
 def edge(F,i,j):F[i]|=1<<j;F[j]|=1<<i
 pairs=[]
 for i,j in itertools.combinations(range(8),2):
  if any(g>>i&1 and g>>j&1 for g in labels):edge(f,i,j)
  elif i<4:
   if rng.random()<.43:edge(f,i,j)
  elif not (a>>i&1 and a>>j&1):pairs.append((i,j))
 x=rng.randrange(1,256);values=[]
 for m in range(1<<len(pairs)):
  F=f.copy()
  for k,(i,j) in enumerate(pairs):
   if m>>k&1:edge(F,i,j)
  @lru_cache(None)
  def alpha(mask):
   if not mask:return 0
   bit=mask&-mask
   return max(alpha(mask-bit),1+alpha((mask-bit)&~F[bit.bit_length()-1]))
  values.append(alpha(255)-alpha(255^x))
 p=profile(u,v,labels,a,f);q=profile(u&~x,v&~x,labels,a,f)
 expected=(min(values),max(values))
 assert expected==(-dynamic(q,p,labels),dynamic(p,q,labels))==(-coupled(q,p,labels),coupled(p,q,labels))
 assert max(0,-coupled(q,p,labels,False))<=expected[0]<=expected[1]<=coupled(p,q,labels,False)
 assert len(set(values))==1+max(values)-min(values)
 summary['cases']+=1;summary['completions']+=len(values)
print(summary)
