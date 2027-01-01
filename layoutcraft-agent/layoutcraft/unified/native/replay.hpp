// Verify a cached dependency sequence on a new graph. A failure is not a refutation.
namespace slices {
Certificate replay(const VI& ids,const Certificate& old){
 if(old.kind!="slice")throw runtime_error("no reusable proof");
 Certificate c;c.kind="slice";reset(false);
 int rounds=0;
 for(int a=0;a<int(old.blocks.size());){
  int b=a,i=old.blocks[a].i,stage=old.blocks[a].step;
  set<int> need;
  while(b<int(old.blocks.size())&&old.blocks[b].step==stage){
   assert(old.blocks[b].i==i);
   for(int u:old.blocks[b++].sites)need.insert(u);
  }
  if(++rounds>10)throw runtime_error("bound");
  bool last=b==int(old.blocks.size());
  if(last){assert(need.size()==1&&*need.begin()==-1);}else{assert(*need.begin()>=0);}
  Packed graph(i,stage,need);
  for(int p:need)if(p>=0)for(int j:ids)if(i!=j)why.emplace(key(j,p),stage);
  while(!need.empty()){
   int p=*need.begin();List disk,deps;
   graph.separate(p,disk,deps,c.guard);Context::uniqueList(disk);
   Batch rec{stage,i,{}};
   for(auto it=need.begin();it!=need.end();){
    bool common=true;for(int z:disk)if(!conflicts(*it,z)){common=false;break;}
    if(common){rec.sites.push_back(*it);it=need.erase(it);}else ++it;
   }
   assert(rec.sites.size());c.requested+=rec.sites.size();c.blocks.push_back(std::move(rec));
  }
  a=b;
 }
 Context::uniqueList(c.guard);return c;
}
}
