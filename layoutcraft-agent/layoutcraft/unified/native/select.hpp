// One candidate is a whole net tree. Future domains are bitsets. M<=62, paths/net<=62.
using Bits=uint64_t;
using Domains=array<Bits,64>;
inline int countbits(Bits x){return __builtin_popcountll(x);}
inline int lowIndex(Bits x){return __builtin_ctzll(x);}
inline Bits one(int i){return Bits(1)<<i;}
struct Plan {
 vector<Path> paths;
 vector<int> occupied;
 Domains ban{};
 int cost=0;
};
struct Sol {
 array<int,64> pick;
 int full=0, ground=0, cost=0, terminals=0;
 Sol(){pick.fill(-1);}
 int value()const{return full*2+ground*(2*M+1);}
 bool better(const Sol& other)const{
  if(value()!=other.value())return value()>other.value();
  if(balanced&&terminals!=other.terminals)return terminals>other.terminals;
  return cost<other.cost;
 }
};
struct Bank{
 vector<Plan> options[64];
 Domains root{},last{};
 Sol best,top;
 int upper=0,visits=0,hit=0,mode,partial,limit=24000;
 int volume(){int x=0;for(int i=1;i<=M;i++)x+=options[i].size(); return x;}
 Bank(int mode,int partial):mode(mode),partial(partial){assert(M<63);}
 void offer(const Net& n){
  int i=n.id,k=options[i].size();
  if(k>=62||n.paths.empty())return;
  Plan p;
  p.occupied=n.tracks;
  for(int h:n.holes)p.occupied.push_back(h+NN);
  sort(p.occupied.begin(),p.occupied.end());
  p.occupied.erase(unique(p.occupied.begin(),p.occupied.end()),p.occupied.end());
  for(int r=0;r<k;r++)if(options[i][r].occupied==p.occupied){last[i]=one(r);return;}
  p.paths=n.paths;
  p.cost=n.holes.size()*500;
  for(auto& seq:n.paths)for(size_t j=1;j<seq.size();j++){
   int d=abs(seq[j]-seq[j-1]);
   if(d==N)continue;
   p.cost+=d==1||d==W?10:14;
   if(j>1 && seq[j]-seq[j-1]!=seq[j-1]-seq[j-2])p.cost+=30;
  }
  // paint(n) just wrote the current spacing mask. Conflicts are symmetric.
  for(int j=1;j<=M;j++)if(i!=j)for(int b=0;b<(int)options[j].size();b++){
   auto& q=options[j][b];
   for(int u:q.occupied)if(guardStamp[u]==tag){
    p.ban[j]|=one(b);q.ban[i]|=one(k);break;
   }
  }
  options[i].push_back(std::move(p));root[i]|=one(k);last[i]=one(k);
 }
 void apply(Domains& d,Sol& s,int i,int k){
  const auto& p=options[i][k];
  if(balanced)s.terminals+=nets[i].pins.size();
  s.pick[i]=k;s.full+=(i!=partial);s.ground+=(i==partial);s.cost+=p.cost;
  for(int j=1;j<=M;j++)d[j]&=~p.ban[j];
  d[i]=0;
 }
 int choose(const Domains& d){
  int sel=0,small=999,impact=-1;
  for(int i=1;i<=M;i++)if(d[i]){
   int size=countbits(d[i])+(i==partial?-100:0);
   if(size>small)continue;
   int z=0;
   for(Bits m=d[i];m;m&=m-1){
    auto& p=options[i][lowIndex(m)];
    for(int j=1;j<=M;j++)z+=countbits(p.ban[j]&d[j]);
   }
   if(size<small||z>impact){sel=i;small=size;impact=z;}
  }
  return sel;
 }
 // Least-constraining order by empty domains, fractional loss, and cost.
 vector<int> order(const Domains& d,int i){
  vector<tuple<int,int,int,int>> rank;
  for(Bits m=d[i];m;m&=m-1){
   int k=lowIndex(m);const auto& p=options[i][k];
   int kill=0,loss=0;
   for(int j=1;j<=M;j++)if(d[j]){
    auto x=d[j]&p.ban[j];
    if(x==d[j])kill+=j==partial?(2*M+1):2;
    loss+=1024*countbits(x)/countbits(d[j]);
   }
   rank.emplace_back(kill,loss,p.cost,k);
  }
  sort(rank.begin(),rank.end());
  vector<int> ans;
  for(auto t:rank)ans.push_back(get<3>(t));
  return ans;
 }
 Sol greedy(Domains d){
  Sol s;
  while(int i=choose(d)){
   int k=order(d,i).front();
   apply(d,s,i,k);
  }
  return s;
 }
 bool incompatible(const Domains& d,int i,int j)const{
  if(countbits(d[i])>countbits(d[j]))swap(i,j);
  for(auto m=d[i];m;m&=m-1)if(d[j]&~options[i][lowIndex(m)].ban[j])return false;
  return true;
 }
 // Disjoint clique cover on the graph of residual net incompatibilities.
 int bound(const Domains& d)const{
  Bits rest=0;int score=0;
  for(int j=1;j<=M;j++)if(d[j])rest|=one(j);
  while(rest){
   int i=lowIndex(rest);rest&=~one(i);
   int weight=i==partial?(2*M+1):2;
   Bits clique=one(i);
   for(Bits cand=rest;cand;cand&=cand-1){
    int j=lowIndex(cand);bool yes=true;
    for(Bits c=clique;c;c&=c-1)if(!incompatible(d,j,lowIndex(c))){yes=false;break;}
    if(yes){rest&=~one(j);clique|=one(j);weight=max(weight,j==partial?(2*M+1):2);}
   }
   score+=weight;
  }
  return score;
 }
 void explore(Domains d,Sol s){
  if(top.value()==upper||hit)return;
  if(++visits>limit){hit=1;return;}
  if(s.better(top))top=s;
  if(s.value()+bound(d)<=top.value())return;
  int i=choose(d);
  if(!i)return;
  // A more permissive option dominates for cardinality (not minimum length).
  vector<Domains> tried;
  for(int k:order(d,i)){
   Domains r=d; Sol t=s; apply(r,t,i,k);
   bool dominated=false;
   for(const auto& older:tried){
    bool contained=true;
    for(int j=1;j<=M;j++)if(r[j]&~older[j]){contained=false;break;}
    if(contained){dominated=true;break;}
   }
   if(dominated)continue;
   tried.push_back(r);
   explore(r,t);
   if(top.value()==upper||hit)return;
   bool free=true;
   for(int j=1;j<=M;j++)if(j!=i&&r[j]!=d[j]){free=false;break;}
   if(free)return;
  }
  d[i]=0;
  explore(d,s);
 }
 Sol solve(){
  upper=visits=hit=0;
  Sol g=greedy(root);
  Sol latest=greedy(last);
  if(latest.better(g))g=latest;
  top=g.better(best)?g:best;
  if(mode==2){
   upper=bound(root);
   explore(root,Sol());
  }
  return top;
 }
 void commit(Sol s){best=s;}
 void save(){
  ofstream out(folder+"/paths.txt");
  ofstream audit(folder+"/bank.txt");
  ofstream shapes(folder+"/trees.bin",ios::binary);
  for(int i=1;i<=M;i++)for(auto& p:options[i]){
   int head[]={i,int(p.occupied.size()),p.cost};
   shapes.write((char*)head,sizeof(head));
   shapes.write((char*)p.occupied.data(),p.occupied.size()*sizeof(int));
  }
  audit<<M<<" "<<partial<<" "<<best.value()<<"\n";
  for(int i=1;i<=M;i++){
   audit<<i<<" "<<options[i].size()<<" "<<best.pick[i]<<"\n";
   for(auto& p:options[i]){
    for(int j=1;j<=M;j++)audit<<p.ban[j]<<" ";
    audit<<"\n";
   }
   if(best.pick[i]<0)continue;
   auto& p=options[i][best.pick[i]];
   for(int j=1;j<=M;j++)if(best.pick[j]>=0)assert(!(p.ban[j]&one(best.pick[j])));
   for(auto& seq:p.paths){
    out<<i; for(int x:seq)out<<" "<<x;
    out<<"\n";
   }
  }
 }
};
