// Equal-owner connected regions can be contracted before testing any release set.
struct RegionGraph {
 vector<Bits> tag;
 vector<vector<int>> adj;
 vector<int> terminals;
 vector<int> seen,q;
 int clockno=0, tests=0;
 long long edges=0;
 void build(int id=0,const vector<int>* hard=nullptr){
  int subject=id?id:goal;
  vector<int> label(3*N,-1),stack;
  const auto& n=nets[subject];vector<int> bridges;
  vector<char> plated(N);
  for(auto p:n.pins)if(p.mask==3)plated[p.x+W*p.y]=1;
  int size=n.front?NN:3*N;
  for(int a=0;a<size;a++)if((board[a].fixed&&board[a].fixed!=subject)||(owner[a]&locked))label[a]=-2;
  if(hard)for(int x:*hard)label[x]=-2;
  auto neighbors=[&](int a,auto visit){
   if(a>=NN){visit(a-N);visit(a-NN);return;}
   for(int m:moves)visit(a+m);
   int u=pos(a);
   if(!n.front)visit(u+NN);
   if(plated[u])visit(a<N?a+N:a-N);
  };
  for(int v=0;v<size;v++)if(label[v]==-1){
   int k=tag.size();tag.push_back(owner[v]&~bit(subject));adj.emplace_back();
   label[v]=k;stack.push_back(v);
   while(!stack.empty()){
    int u=stack.back();stack.pop_back();
    neighbors(u,[&](int b){
     if(b<0||b>=size||label[b]==-2)return;
     if(label[b]<0&&(owner[b]&~bit(subject))==tag[k]){label[b]=k;stack.push_back(b);}
     else if(label[b]>=0&&label[b]!=k)adj[k].push_back(label[b]);
    });
   }
   auto& a=adj[k];sort(a.begin(),a.end());a.erase(unique(a.begin(),a.end()),a.end());
   for(int j:a){adj[j].push_back(k);edges++;}
  }
  for(auto p:n.pins){
   int u=p.x+W*p.y+((p.mask&1)?0:N);if(label[u]<0){terminals.clear();return;}
   terminals.push_back(label[u]);
  }
  seen.assign(tag.size(),0);
 }
 // A false return yields a set of old nets hitting every path out of a component.
 bool reach(Bits unlock,Bits& cut){
  tests++;cut=0;if(terminals.empty())return false;++clockno;
  for(int t:terminals)if(tag[t]&~unlock){cut=tag[t]&~unlock;return false;}
  q.clear();q.push_back(terminals[0]);seen[terminals[0]]=clockno;
  for(size_t i=0;i<q.size();i++){
   int x=q[i];for(int v:adj[x])if(seen[v]!=clockno){
    Bits hold=tag[v]&~unlock;
    if(hold){if(!(cut&hold))cut|=hold&-hold;continue;}
    seen[v]=clockno;q.push_back(v);
   }
  }
  for(int t:terminals)if(seen[t]!=clockno)return false;
  return true;
 }
 vector<Bits> cuts,feasible;
 bool complete=false;
 int lower=0;
 void learn(Bits cut){
  Bits dummy;
  for(int i:members(cut)){
   auto c=cut&~bit(i);
   if(!reach(mobile&~c,dummy))cut=c;
  }
  assert(!reach(mobile&~cut,dummy));
  cuts.push_back(cut);
 }
 // Generate the exact same ordered family as exhaustive classify(), up to
 // three provisional reroutes. A frontier vertex has a conjunction of owners:
 // removing a single owner may not open it. Branch on minimal conjunctions.
 void frontier(){
  build();
  using Key=pair<int,Bits>;
  priority_queue<Key,vector<Key>,greater<Key>> pending;
  unordered_set<Bits> queued;
  auto offer=[&](Bits m){
   if(!(m&~mobile)&&pop(m)<=3&&queued.insert(m).second)pending.emplace(pop(m),m);
  };
  offer(0);
  while(!pending.empty()){
   if(over())return;
   auto [cost,s]=pending.top();pending.pop();
   Bits cut;
   if(reach(s,cut)){
    feasible.push_back(s);
    // Geometry may still fail when the displaced routes must be restored.
    if(cost<3)for(int i:members(mobile&~s))offer(s|bit(i));
    continue;
   }
   if(cost==3||terminals.empty())continue;
   Bits forced=0;for(int v:terminals)forced|=tag[v]&~s;
   if(forced){offer(s|forced);continue;}
   vector<Bits> alternatives;
   for(int u:q)for(int v:adj[u]){
    Bits m=tag[v]&~s;
    if(!m||cost+pop(m)>3)continue;
    bool dominated=false;
    for(Bits a:alternatives)if(!(a&~m)){dominated=true;break;}
    if(!dominated){
     alternatives.erase(remove_if(alternatives.begin(),alternatives.end(),
          [=](Bits a){return !(m&~a);}),alternatives.end());
     alternatives.push_back(m);
    }
   }
   for(Bits m:alternatives)offer(s|m);
  }
  lower=feasible.empty()?4:pop(feasible[0]);
  complete=true;
 }
 void classify(){
  build();
  auto ids=members(mobile);
  vector<Bits> all{0};
  for(int i:ids){
   int n=all.size();
   for(int j=0;j<n;j++)if(pop(all[j])<3)all.push_back(all[j]|bit(i));
  }
  sort(all.begin(),all.end(),[](Bits a,Bits b){return make_pair(pop(a),a)<make_pair(pop(b),b);});
  lower=0;
  for(Bits s:all){
   if(over())return;
   if(feasible.empty())lower=pop(s);
   bool skip=false;
   for(Bits c:cuts)if(!(s&c)){skip=true;break;}
   if(skip)continue;
   Bits c;
   if(reach(s,c))feasible.push_back(s);
   else learn(c);
  }
  if(feasible.empty())lower=4;
  complete=true;
 }
};
