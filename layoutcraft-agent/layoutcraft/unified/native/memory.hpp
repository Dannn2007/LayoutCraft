// Cache entries refer to one immutable pin map and one target. Only exterior
// blocking nets are evidence. A net required by the old proof cannot block itself.
struct AntiPlan {
 int target;
 Bits original;
 slices::Certificate proof;
 map<Bits,int> clauses;
 vector<Bits> minimal;
 bool dirty=true;
 Bits external(Bits occupants)const{return occupants&~(original|bit(target));}
 void updateOwner(Bits oldSet,Bits newSet){
  Bits a=external(oldSet),b=external(newSet);
  if(a==b)return;
  auto it=clauses.find(a);assert(it!=clauses.end()&&it->second>0);
  if(!--it->second)clauses.erase(it);
  ++clauses[b];dirty=true;
 }
 bool rejects(Bits x){
  if(dirty){
   minimal.clear();
   // An escape condition containing a locked net or >3 owners cannot be met.
   for(auto [a,count]:clauses)if(!(a&locked)&&pop(a)<=3){
    bool keep=true;
    for(Bits earlier:minimal)if(!(earlier&~a)){keep=false;break;}
    if(keep)minimal.push_back(a);
   }
   dirty=false;
  }
  for(Bits a:minimal)if(!(a&~x))return false;
  return true;
 }
};
struct ProofIndex {
 vector<AntiPlan> data;
 unordered_map<int,VI> subscribers;
 int changes=0,hits=0,rechecks=0;
 void changed(int p,Bits before,Bits after){
  auto it=subscribers.find(p);
  if(it!=subscribers.end())for(int j:it->second){
   data[j].updateOwner(before,after);++changes;
  }
 }
 void save(slices::Certificate c){
  int k=data.size();
  AntiPlan e{goal,released,std::move(c),{},{}};
  ofstream f(folder+"/cut-"+to_string(k)+".cert");
  f<<e.proof.kind<<" "<<goal<<" "<<released<<"\n";
  for(int p:e.proof.guard){
   Bits m=e.external(owner[p]);assert(m);
   ++e.clauses[m];subscribers[p].push_back(k);f<<p<<" ";
  }
  f<<"\n";
  for(auto& b:e.proof.blocks){f<<b.step<<" "<<b.i;for(int v:b.sites)f<<" "<<v;f<<"\n";}
  data.push_back(std::move(e));
 }
 int lookup(int target,Bits mask){
  for(int k=int(data.size())-1;k>=0;k--){
   auto& e=data[k];
   if(e.target==target&&e.rejects(mask)){++hits;return k;}
  }
  return -1;
 }
 bool replay(const VI& ids){
  for(int k=int(data.size())-1;k>=0;k--){
   auto& e=data[k];
   if(e.target!=goal || e.original!=released)continue;
   try{
    auto newProof=slices::replay(ids,e.proof);
    save(std::move(newProof));++rechecks;return true;
   }catch(const runtime_error&){return false;}
  }
  return false;
 }
} memoryIndex;
