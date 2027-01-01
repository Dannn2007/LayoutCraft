// Exact sensitivity oracle on the optimistic grid. A probe occupies one point or via.
// Query all placements at once by contracting edges safe on a rectangle of placements.
struct Edge{int a,b;};
struct Rect{int xl,yl,xr,yr;};
struct Link {int a,b,prev;};
struct UF {
 vector<int> parent; vector<Link> history;
 UF(int n):parent(n,-1){}
 int find(int a){while(parent[a]>=0)a=parent[a];return a;}
 void link(Edge e){
  int a=find(e.a),b=find(e.b);if(a==b)return;
  if(parent[a]>parent[b])swap(a,b);
  history.push_back({a,b,parent[b]});
  parent[a]+=parent[b];parent[b]=a;
 }
 void rollback(size_t sz){
  while(history.size()>sz){
   Link l=history.back();history.pop_back();
   parent[l.b]=l.prev;parent[l.a]-=l.prev;
  }
 }
};
struct Coord{short x,y,l;};
vector<Coord> coord;
struct Spatial{
 UF uf;
 vector<int> terminals;
 vector<Edge> edges;
 // ban v for every other net if it alone would disconnect this one
 vector<Bits>& ban;
 Bits targets; int who; int added=0;
 vector<unsigned char> ok;
 int r2[3];
 vector<Edge> cache[32];
 Spatial(vector<Bits>& b,int id,Bits interact):uf(3*N),ban(b),targets(interact&~bit(id)),who(id),ok(3*N){
  for(int a=0;a<3*N;a++)if(allowed(id,a)&&!(b[a]&bit(id)))ok[a]=1;
  for(int u=0;u<N;u++)ok[NN+u]&=ok[u]&ok[N+u];
  edges.reserve(N*2);
  for(int u=0;u<NN;u++)if(ok[u]){
   for(int z:{1,W-1,W,W+1})if(ok[u+z])edges.push_back({u,u+z});
  }
  if(!nets[id].front)for(int u=0;u<N;u++)if(ok[NN+u]){
   edges.push_back({u,NN+u});edges.push_back({u+N,NN+u});
  }
  for(auto p:nets[id].pins){
   int u=p.x+W*p.y;
   if(p.mask==3&&ok[u]&&ok[u+N])edges.push_back({u,u+N});
   int v=u+((p.mask&1)?0:N);
   if(!ok[v]){terminals.clear();return;}
   terminals.push_back(v);
  }
 }
 bool linked(){
  if(terminals.empty())return false;
  int a=uf.find(terminals[0]);for(int t:terminals)if(uf.find(t)!=a)return false;
  return true;
 }
 bool intact(){
  for(auto e:edges)uf.link(e);
  bool v=linked();uf.rollback(0);return v;
 }
 // tt: d^2 < (0.344/0.05)^2=47.3344, tv: <122.3236, vv: <256.6404.
 // The constants exactly match disk() in maze.hpp.
 inline int state(int v,const Rect& q){
  const auto &p=coord[v];int r=r2[p.l];if(r<0)return -1;
  int dx=max(0,max(q.xl-p.x,p.x-q.xr));
  int dy=max(0,max(q.yl-p.y,p.y-q.yr));
  if(dx*dx+dy*dy>r)return -1; // never blocked
  dx=max(p.x-q.xl,q.xr-p.x);dy=max(p.y-q.yl,q.yr-p.y);
  return dx*dx+dy*dy<=r?1:0;
 }
 void visit(int layer,Rect q,const vector<Edge>& es,int depth){
  size_t back=uf.history.size();
  auto& next=cache[depth];next.clear();
  for(auto e:es){
   int a=state(e.a,q);if(a>0)continue;
   int b=state(e.b,q);if(b>0)continue;
   if(a+b==-2)uf.link(e);
   else if(uf.find(e.a)!=uf.find(e.b))next.push_back(e);
  }
  if(!linked()){
   size_t mid=uf.history.size();
   for(auto e:next)uf.link(e);
   bool possible=linked();uf.rollback(mid);
   if(!possible){
    for(int y=q.yl;y<=q.yr;y++)for(int x=q.xl;x<=q.xr;x++){
     int u=layer*N+y*W+x;
     if((ban[u]&targets)!=targets){
      for(Bits c=targets&~ban[u];c;c&=c-1)
       if(allowed(indexOf(c),u)){slices::record(indexOf(c),u);ban[u]|=c&-c;added++;}
     }
    }
   }else{
    assert(q.xr>q.xl||q.yr>q.yl);
    if(q.xr-q.xl>=q.yr-q.yl){
     int m=(q.xl+q.xr)/2;
     visit(layer,{q.xl,q.yl,m,q.yr},next,depth+1);
     visit(layer,{m+1,q.yl,q.xr,q.yr},next,depth+1);
    }else{
     int m=(q.yl+q.yr)/2;
     visit(layer,{q.xl,q.yl,q.xr,m},next,depth+1);
     visit(layer,{q.xl,m+1,q.xr,q.yr},next,depth+1);
    }
   }
  }
  uf.rollback(back);
 }
 void propagate(){
  for(int l=0;l<3;l++){
   r2[0]=l==0?47:l==1?-1:122;
   r2[1]=l==1?47:l==0?-1:122;
   r2[2]=l==2?256:122;
   visit(l,{0,0,W-1,H-1},edges,0);
  }
 }
};
void coords(){
 coord.resize(3*N);
 for(int i=0;i<3*N;i++)coord[i]={(short)(i%W),(short)((i%N)/W),(short)(i/N)};
}
