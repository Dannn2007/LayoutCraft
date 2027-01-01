// Component graph and automatic extraction of mandatory via groups.
using VI=vector<int>;using Mask=vector<Bits>;
int ds(int a,int b){a%=N;b%=N;int dx=a%W-b%W,dy=a/W-b/W;return dx*dx+dy*dy;}
struct Demand {int i;VI p;};
struct Room {
 int layer=-1;VI points,term;
 map<int,VI> next; // coordinates of interlayer links to the other component
 vector<VI> outside,ports;
};
struct Plane {
 int id;vector<Room> r;
 VI lab;
 bool ok=true,plated=false;
 Plane(int i,const Mask& ban):id(i),lab(NN,-1){
  auto allow=[&](int a){return allowed(i,a)&&!(ban[a]&bit(i));};
  vector<int> roots;
  for(auto p:nets[i].pins){
   if(p.mask==3)plated=true;
   for(int l=0;l<2;l++)if(p.mask&(1<<l)){
    int a=p.x+p.y*W+l*N;if(!allow(a)){ok=false;return;} roots.push_back(a);
   }
  }
  assert(!roots.empty());
  // Explore only the full connected component of the first terminal.
  auto add=[&](int u){
   int c=r.size();r.emplace_back();r.back().layer=u/N;
   auto& q=r.back().points;
   lab[u]=c;q.push_back(u);
   for(size_t k=0;k<q.size();k++){
    int a=q[k];
    for(int m:moves){
     int v=a+m;
     if(lab[v]<0&&allow(v)){lab[v]=c;q.push_back(v);}
    }
   }
  };
  if(plated)return; // conservative: propagation supports plated pins, this projection skips them
  add(roots[0]);
  if(!nets[i].front)for(int c=0;c<int(r.size());c++){
   for(size_t k=0;k<r[c].points.size();k++){
    int a=r[c].points[k],z=a%N,b=a<N?a+N:a-N;
    if(!allow(z+NN)||!allow(b))continue;
    if(lab[b]<0)add(b);
    r[c].next[lab[b]].push_back(z);
   }
  }
  for(int a:roots){
   if(lab[a]<0){ok=false;return;}
   auto& t=r[lab[a]];t.term.push_back(a%N);t.ports.push_back({a%N});
  }
  int size=r.size();
  if(size>1500){r.clear();return;} // optional acceleration only
  for(int c=0;c<size;c++){
   VI seen(size);seen[c]=1;
   for(auto& e:r[c].next)if(!seen[e.first]){
    VI q{e.first},g;seen[e.first]=1;int count=0;
    for(size_t h=0;h<q.size();h++){
     auto& side=r[q[h]];count+=side.term.size();
     for(auto& d:side.next){
      if(d.first==c)g.insert(g.end(),d.second.begin(),d.second.end());
      else if(!seen[d.first]){seen[d.first]=1;q.push_back(d.first);}
     }
    }
    assert(g.size());
    sort(g.begin(),g.end());r[c].outside.push_back(g);
    if(count>0&&count<int(roots.size()))r[c].ports.push_back(g);
   }
  }
 }
 void demands(vector<Demand>& a)const{
  for(auto& c:r)for(size_t z=c.term.size();z<c.ports.size();z++)
   if(c.ports[z].size()<=600)a.push_back({id,c.ports[z]});
 }
};
bool compatible(int i,int a,int j,int b){return i==j?(a==b||ds(a,b)>=256):ds(a,b)>256;}
bool oneOnly(const VI& g,int i,const vector<Demand>& need){
 if(g.size()>220)return false;
 for(int k=0;k<int(g.size());k++)for(int h=0;h<k;h++){
  int a=g[k],b=g[h];if(ds(a,b)<256)continue;
  bool coexist=true;
  for(auto& d:need){
   bool some=false;
   for(int z:d.p)if(compatible(i,a,d.i,z)&&compatible(i,b,d.i,z)){some=true;break;}
   if(!some){coexist=false;break;}
  }
  if(coexist)return false;
 }
 return true;
}
// Work only in a local box covering both supports, with an explicit empty border.
struct Map {
 int w,h,x0,y0,n;VI step;
 Map(const Room& a,const Room& b){
  x0=W;y0=H;int xr=0,yr=0;
  for(auto p:{&a,&b})for(int u:p->points){
   int x=u%W,y=(u%N)/W;x0=min(x0,x);y0=min(y0,y);xr=max(xr,x);yr=max(yr,y);
  }
  x0-=5;y0-=5;w=xr-x0+6;h=yr-y0+6;n=w*h;step={1,-1,w,-w,w+1,w-1,1-w,-w-1};
 }
 int loc(int u)const{return (u%W-x0)+w*((u%N)/W-y0);}
};
using U=vector<unsigned char>;
struct Side {
 const Map& m;U in,dist;VI safe,dual,port;
 Side(const Map& M0,const Room& c):m(M0),in(m.n),dist(m.n,5),safe(m.n),dual(m.n,-1){
  for(int v:c.points)in[m.loc(v)]=1;
 }
 void regions(const Side& o){
  int w=m.w;VI q;U large=in;
  for(int a=0;a<m.n;a++){
   if(o.in[a]){dist[a]=0;q.push_back(a);}
   if(in[a])for(int dx:{1,-1})for(int dy:{w,-w})if(in[a+dx+dy])large[a+dx]=large[a+dy]=1;
  }
  for(size_t j=0;j<q.size();j++){
   int u=q[j];if(dist[u]==3)continue;
   for(int v:{u+1,u-1,u+w,u-w})if(dist[v]==5){dist[v]=dist[u]+1;q.push_back(v);}
  }
  int label=0;
  for(int u=0;u<m.n;u++)if(in[u]&&dist[u]>3&&!safe[u]){
   q={u};safe[u]=++label;
   for(size_t j=0;j<q.size();j++)for(int d:m.step){
    int v=q[j]+d;if(in[v]&&dist[v]>3&&!safe[v]){safe[v]=label;q.push_back(v);}
   }
  }
  // Dual cells keyed by their top-left vertex. No toroidal edges.
  for(int u=0;u<m.n;u++)if(dual[u]<0){
   q={u};dual[u]=u;
   for(size_t j=0;j<q.size();j++){
    int a=q[j],x=a%w,y=a/w;
    auto go=[&](int t,int p,int s){
     if(dual[t]<0&&!(large[p]&&large[s])){dual[t]=u;q.push_back(t);}
    };
    if(x>0&&y+1<m.h)go(a-1,a,a+w);
    if(y>0&&x+1<w)go(a-w,a,a+1);
    if(x+1<w&&y+1<m.h){go(a+1,a+1,a+w+1);go(a+w,a+w,a+w+1);}
   }
  }
 }
 bool linked(const VI& g)const{
  int h=safe[m.loc(g[0])];if(!h)return false;
  for(int a:g)if(safe[m.loc(a)]!=h)return false;
  return true;
 }
 void extract(const Room& c,int i,const vector<Demand>& need){
  for(auto& g:c.outside)if(!linked(g)&&!oneOnly(g,i,need))return;
  for(auto& g:c.ports)if(g.size()==1||linked(g))port.push_back(m.loc(g.front()));
 }
 VI path(int a,int b)const{
  VI q{a},prev(m.n,-1);prev[a]=a;
  for(size_t j=0;j<q.size()&&prev[b]==-1;j++)for(int d:m.step){
   int v=q[j]+d;if(in[v]&&prev[v]<0){prev[v]=q[j];q.push_back(v);}
  }
  assert(prev[b]>=0);q.clear();
  for(int v=b;v!=a;v=prev[v])q.push_back(v);
  q.push_back(a);return q;
 }
};
int odd(const Plane& A,const Plane& B,const vector<Demand>& need,ostream& diag){
 for(auto& a:A.r)if(a.ports.size()>=2)for(auto& b:B.r)if(b.ports.size()>=2&&a.layer==b.layer){
  bool touch=false;
  for(int u:a.points)if(B.lab[u]==int(&b-B.r.data())){touch=true;break;}
  if(!touch)continue; // conservative
  Map m(a,b);int w=m.w;Side s(m,a),t(m,b);
  s.regions(t);s.extract(a,A.id,need);if(s.port.size()<2)continue;
  t.regions(s);t.extract(b,B.id,need);if(t.port.size()<2)continue;
  for(int k=0;k<int(s.port.size());k++)for(int j=0;j<k;j++){
   int x=s.port[k],y=s.port[j];
   if(t.dual[x-1-w]!=t.dual[y-1-w])continue;
   auto P=s.path(x,y);U h(m.n),v(m.n);
   for(size_t r=1;r<P.size();r++){
    int a=P[r-1],b=P[r],c=a-a%w+b%w;if(c!=a)h[min(a,c)]^=1;if(c!=b)v[min(c,b)]^=1;
   }
   for(int f=0;f<int(t.port.size());f++)for(int g=0;g<f;g++){
    int u=t.port[f],z=t.port[g];if(s.dual[u]!=s.dual[z])continue;
    auto Q=t.path(u,z);int n=0;
    for(size_t r=1;r<Q.size();r++){
     int a=Q[r-1],b=Q[r],c=a-a%w+b%w;if(c!=a)n+=v[max(a,c)];if(c!=b)n+=h[max(c,b)];
    }
    if(n%2){
     diag<<"odd "<<A.id<<" "<<B.id<<" layer "<<a.layer<<" cross "<<n<<" reps";
     for(int p:{x,y,u,z})diag<<" "<<p%w+m.x0<<","<<p/w+m.y0;
     diag<<"\n";return n;
    }
   }
  }
 }
 return 0;
}
