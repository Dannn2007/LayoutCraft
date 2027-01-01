// Optional two-layer post-routing pass. Freeze all other owners on the
// discrete grid. Only install a replacement after every pin is reached.
namespace refine {
double length(const Net& n){
 double mm=0;
 for(const auto& p:n.paths)for(size_t j=1;j<p.size();j++){
  int d=abs(p[j]-p[j-1]);
  if(d!=N)mm+=(d==1||d==W?.05:.05*sqrt(2.0));
 }
 return mm;
}
int minimum(const Net& n){
 bool front=false,back=false;
 for(auto p:n.pins){
  if(p.mask==3)return 0;
  front|=p.mask==1;back|=p.mask==2;
 }
 return front&&back;
}
bool improves(int vias0,double len0,int vias1,double len1,double slack){
 if(vias1>=vias0)return false;
 return len1-len0<=min({slack,.20*len0+1.,5.5*(vias0-vias1)})+1e-8;
}
void polish(Bits protect,double until){
 secondsCap=until;
 clearHistory();
 conflict=-1;turn_cost=2;greed=1.06;
 VI order=members(active&~protect);
 double total=0;for(int i:members(active))total+=length(nets[i]);
 double slack=.05*total;
 ofstream log(folder+"/refine.csv");
 log<<"net,before_vias,after_vias,before_mm,after_mm\n";
 stable_sort(order.begin(),order.end(),[](int a,int b){
  return nets[a].holes.size()>nets[b].holes.size();
 });
 for(int pass=0;pass<2&&!over();++pass){
  for(int i:order){
   if(over())break;
   const auto& original=nets[i];
   int floor=minimum(original);
   if(int(original.holes.size())<=floor)continue;
   released=bit(i);
   double before=length(original),bestmm=before;
   int originalCount=original.holes.size(),bestCount=originalCount;
   Net best;
   via_cost=pass?140:250;
   // Change root on multipin nets. The second pass revisits nets after
   // neighbours freed space. Never use a route found after the deadline.
   int count=original.pins.size();
   int tries=count==2?1:min(count,3);
   for(int k=0;k<tries&&!over();k++){
    Net candidate;candidate.id=i;candidate.pins=original.pins;candidate.front=original.front;
    int root=(pass*max(1,count/4)+k*count/tries)%count;
    if(!route(candidate,root)||over()||candidate.paths.empty())continue;
    int v=candidate.holes.size();
    double mm=length(candidate);
    if(!improves(originalCount,before,v,mm,slack))continue;
    if(v>bestCount||(v==bestCount&&mm>=bestmm))continue;
    if(blockers(candidate)&~released)continue;
    best=std::move(candidate);bestmm=mm;bestCount=v;
    if(v==floor)break;
   }
   if(bestCount>=originalCount)continue;
   paint(best);update(best,-1);
   assert(!(blockers(best)&~bit(i)));
   for(int u:original.shadow)owner[u]&=~bit(i);
   for(int u:best.shadow)owner[u]|=bit(i);
   nets[i]=std::move(best);slack-=bestmm-before;
   log<<i<<","<<originalCount<<","<<bestCount<<","<<before<<","<<bestmm<<"\n";
  }
 }
 released=0;
}
// Incomplete networks may still have several mutually reachable pads.
// Incremental forest extension is never counted as a full tree. No cached
// infeasibility information is consulted after polish or forest extension.
void extend(double until){
 secondsCap=until;conflict=-1;turn_cost=2;via_cost=90;greed=1.05;
 ofstream out(folder+"/forest.txt");
 for(int i=1;i<=M&&!over();i++){
  auto& n=nets[i];
  if((active&bit(i))||n.pins.size()<3)continue;
  Net a;a.id=i;a.front=n.front;
  vector<Pin> remaining=n.pins;
  while(remaining.size()>1&&!over()){
   Path tree;
   auto add=[&](Pin p){
    for(int l=0;l<2;l++)if(p.mask&(1<<l)){
     int v=p.x+p.y*W+l*N;
     tree.push_back(v);a.tracks.push_back(v);
    }
   };
   add(remaining.back());remaining.pop_back();
   bool any=true;
   while(any&&!remaining.empty()&&!over()){
    any=false;
    vector<pair<int,int>> order;
    for(int k=0;k<int(remaining.size());k++){
     Pin t=remaining[k];int dist=numeric_limits<int>::max();
     for(int u:tree)dist=min(dist,oct(abs(u%W-t.x),abs(pos(u)/W-t.y)));
     order.emplace_back(dist,k);
    }
    sort(order.begin(),order.end());
    for(auto [dd,k]:order){
     if(over())break;
     if(connect(a,tree,remaining[k])){
      add(remaining[k]);remaining.erase(remaining.begin()+k);any=true;break;
     }
    }
   }
  }
  for(int v:a.holes)for(int d:vv)if(v+d>=0&&v+d<N)board[NN+v+d].self=0;
  if(a.paths.empty()||blockers(a))continue;
  bool ok=true;
  for(int u:a.holes)for(int v:a.holes)
   if(u!=v&&hypot(u%W-v%W,u/W-v/W)<16)ok=false;
  if(!ok)continue;
  paint(a);update(a,-1);
  for(int v:a.shadow)owner[v]|=bit(i);
  for(auto& p:a.paths){out<<i;for(int u:p)out<<" "<<u;out<<"\n";}
 }
}
}
