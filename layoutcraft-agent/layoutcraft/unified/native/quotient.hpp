// Per-stage quotient of a resource graph by components no requested probe can touch.
struct Packed {
 int id,stage;
 struct Component {List adj,base,deps;int singleton=-1;bool taken=false;};
 vector<Component> g;
 List label,ends;
 vector<unsigned char> zone,plate;
 vector<Bits> seen;
 long long operations=0;
 // >=0: assigned component; -1: permanently forbidden; -2: environmental;
 // -3: previous inference; -4: allowed and not yet assigned
 Packed(int i,int k,const set<int>& probes):id(i),stage(k),label(3*N,-4),zone(3*N),plate(N){
  for(int u=0;u<3*N;u++){
   if(!permanent(i,u))label[u]=-1;
   else if(owner[u]&~released)label[u]=-2;
  }
  for(auto [j,t]:why)if(t<k&&j/(3*N)==i&&label[j%(3*N)]==-4)label[j%(3*N)]=-3;
  for(int p:probes)if(p>=0){
   auto mark=[&](int base,const List& disk){for(int d:disk){
    int z=base+d;
    if(z>=0&&z<3*N&&conflicts(p,z))zone[z]=1;
   }};
   if(p<NN){mark(p,tt);mark(p%N+NN,tv);}
   else{mark(p%N,tv);mark(p%N+N,tv);mark(p,vv);}
  }
  for(auto p:nets[id].pins){
   int a=p.x+W*p.y;if(p.mask==3)plate[a]=1;
   ends.push_back(a+((p.mask&1)?0:N));
  }
  // Assign IDs to all singleton resources in the changing region.
  for(int a=0;a<3*N;a++)if(label[a]==-4&&zone[a]){
   label[a]=g.size();g.emplace_back();g.back().singleton=a;
  }
  int fixedStart=g.size();
  List q;
  for(int a=0;a<3*N;a++)if(label[a]==-4){
   int h=label[a]=g.size();g.emplace_back();q={a};
   for(size_t z=0;z<q.size();z++)neighbors(q[z],[&](int v){
    if(label[v]==-4){label[v]=h;q.push_back(v);}
    else if(label[v]!=h)attach(h,v);
   });
  }
  for(int h=0;h<fixedStart;h++)neighbors(g[h].singleton,[&](int v){attach(h,v);});
  for(auto& c:g)if(c.adj.size()>12){
   sort(c.adj.begin(),c.adj.end());c.adj.erase(unique(c.adj.begin(),c.adj.end()),c.adj.end());
  }
  seen.resize(g.size());
 }
 template<class Fun>void neighbors(int u,Fun visit){
  if(u>=NN){visit(u-NN);visit(u-N);}
  else{
   for(int d:moves)visit(u+d);
   if(!nets[id].front)visit(u%N+NN);
   if(plate[u%N])visit(u<N?u+N:u-N);
  }
 }
 void attach(int h,int v){
  int t=label[v];
  if(t==-2)g[h].base.push_back(v);
  else if(t==-3)g[h].deps.push_back(v);
  else if(t>=0)g[h].adj.push_back(t);
 }
 void separate(int probe,List& disk,List& deps,List& base){
  auto blocked=[&](int u){return g[u].singleton>=0&&conflicts(probe,g[u].singleton);};
  vector<List> q(ends.size());List starts;vector<long long> sizes(ends.size());
  fill(seen.begin(),seen.end(),0);
  for(int e:ends){
   int j=label[e];
   if(j<0||blocked(j)){
    if(j==-2)base.push_back(e);else if(j==-3)deps.push_back(e);else if(j>=0)disk.push_back(e);return;
   }
   if(!seen[j]){
    int k=starts.size();starts.push_back(j);q[k].push_back(j);seen[j]=bit(k);
   }
  }
  if(starts.size()<2)throw runtime_error("not separated");
  // Interleave searches by cost of their external condition sets.
  vector<int> head(starts.size());int which=0;
  while(true){
   which=0;for(int k=1;k<int(starts.size());k++)if(sizes[k]<sizes[which])which=k;
   int k=which;if(head[k]==int(q[k].size()))break;
   int u=q[k][head[k]++];auto& c=g[u];
   sizes[k]+=1+c.adj.size()+(c.taken?0:c.base.size()+c.deps.size());
   for(int j:c.adj)if(!(seen[j]&bit(k))&&!blocked(j)){q[k].push_back(j);seen[j]|=bit(k);}
   operations+=1+c.adj.size();if(operations>9000000)throw runtime_error("bound");
  }
  bool outside=false;for(int j:starts)if(!(seen[j]&bit(which)))outside=true;
  if(!outside)throw runtime_error("not separated");
  for(int u:q[which]){
   auto& c=g[u];
   if(!c.taken){
    base.insert(base.end(),c.base.begin(),c.base.end());
    deps.insert(deps.end(),c.deps.begin(),c.deps.end());c.taken=true;
   }
   for(int j:c.adj)if(blocked(j))disk.push_back(g[j].singleton);
  }
 }
};
