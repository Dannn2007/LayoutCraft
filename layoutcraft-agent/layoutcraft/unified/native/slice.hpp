// Reconstruct only the dependency cone needed by a final contradiction.
#include <unordered_map>
#include <unordered_set>
#include <functional>
#include <deque>
namespace slices {
using List=vector<int>;
int ending=0,source=0;bool logOn=false;
struct Event {int i;int p;};
struct Batch {int step,i;List sites;};
struct Certificate {string kind;List guard;vector<Batch> blocks;int requested=0;};
unordered_map<long long,int> why;
List labels;
inline long long key(int i,int p){return 3LL*N*i+p;}
void reset(bool record){why.clear();labels.clear();source=ending=0;logOn=record;}
void record(int i,int p){if(logOn&&source)why.emplace(key(i,p),int(labels.size())-1);}
void begin(int i){if(logOn){source=i;labels.push_back(i);}}
void end(){source=0;}
inline bool conflicts(int p,int z){
 if(p<0)return false;
 int dx=p%W-z%W,dy=p%N/W-z%N/W;
 return dx*dx+dy*dy<=(p>=NN&&z>=NN?256:(p>=NN||z>=NN?122:(p/N==z/N?47:-1)));
}
inline bool permanent(int i,int p){return (board[p].fixed==0||board[p].fixed==i)&&!(nets[i].front&&p>=NN);}
#include "quotient.hpp"
struct Context {
 vector<int> marks;int epoch=0;
 struct Boundary {List deps,disk,base;};
 // BFS on an undirected graph with vias represented by explicit degree-two resources.
 // Grow all terminal components concurrently and take the first exhausted one.
 Boundary cut(int i,int step,int probe,bool envelope){
  auto premise=[&](int u)->int{
   if(!permanent(i,u))return -3;
   if(owner[u]&~released)return -2;
   if(conflicts(probe,u))return -1;
   if(!envelope){auto it=why.find(key(i,u));if(it!=why.end()&&it->second<step)return it->second;}
   return -4;
  };
  auto attach=[&](Boundary& b,int v,int tag){
   if(tag==-2)b.base.push_back(v);
   else if(tag==-1)b.disk.push_back(v);
   else if(tag>=0)b.deps.push_back(v);
  };
  List T,plated;
  for(auto p:nets[i].pins){
   int v=p.x+p.y*W;if(p.mask==3)plated.push_back(v);
   T.push_back(v+((p.mask&1)?0:N));
  }
  if(envelope)T.resize(1);
  // Components are allowed to merge. Allocate marks lazily by generation.
  if(marks.size()!=size_t(3*N))marks.assign(3*N,0);
  int first=epoch+1;epoch+=T.size();
  vector<List> q(T.size());vector<Boundary> boundary(T.size());List root;
  for(int k=0;k<int(T.size());k++){
   int u=T[k];int r=premise(u);
   if(r!=-4){Boundary b;attach(b,u,r);return b;}
   if(marks[u]>=first)continue;
   marks[u]=first+k;q[k].push_back(u);root.push_back(k);
  }
  // Each terminal explores independently via reusable mark bits. Use independent
  // labels for sparse regions to avoid scanning repeated large components.
  if(T.size()>1){
   for(int k:root)marks[T[k]]=0;
  }
  vector<unordered_set<int>> seen(T.size());
  if(!envelope)for(int k:root)seen[k].insert(T[k]);
  for(size_t s=0;;s++){
   for(int k:root){
    auto& Q=q[k];auto& b=boundary[k];
    if(s==Q.size()){
     if(!envelope){
      bool outside=false;for(int t:T)if(!seen[k].count(t))outside=true;
      if(!outside)throw runtime_error("cut failed");
     }
     return std::move(b);
    }
    int a=Q[s];
    auto visit=[&](int u){
     int t=premise(u);
     if(t!=-4){attach(b,u,t);return;}
     if(envelope){if(marks[u]>=first)return;marks[u]=first+k;}
     else if(!seen[k].insert(u).second)return;
     Q.push_back(u);
    };
    if(a>=NN){visit(a-N);visit(a-NN);}
    else{
     for(int d:moves)visit(a+d);
     int p=a%N;
     if(!nets[i].front)visit(p+NN);
     if(!plated.empty()&&find(plated.begin(),plated.end(),p)!=plated.end())visit(a<N?a+N:a-N);
    }
   }
  }
 }
 static void uniqueList(List& a){sort(a.begin(),a.end());a.erase(unique(a.begin(),a.end()),a.end());}
 Certificate make(const List& ids,string verdict){
  Certificate c;
  if(verdict!="single"&&verdict!="point"){
   c.kind="frontier";
   for(int i:ids){
    auto b=cut(i,0,-1,true);
    c.guard.insert(c.guard.end(),b.base.begin(),b.base.end());
   }
  }else{
   c.kind="slice";int m=labels.size();assert(ending);
   vector<set<int>> need(m+1);need[m].insert(-1);
   for(int k=m;k>=0;k--){
    int i=k==m?ending:labels[k];
    if(need[k].empty())continue;
    Packed packed(i,k,need[k]);List dependencies;
    while(!need[k].empty()){
     int p=*need[k].begin();
     Boundary b;packed.separate(p,b.disk,b.deps,b.base);
     c.guard.insert(c.guard.end(),b.base.begin(),b.base.end());
     uniqueList(b.disk);uniqueList(b.deps);
     for(int d:b.deps){int j=why.at(key(i,d));assert(j<k&&labels[j]!=i);need[j].insert(d);}
     Batch a{k,i,{}};
     for(auto it=need[k].begin();it!=need[k].end();){
      int v=*it;bool match=true;
      for(int z:b.disk)if(!conflicts(v,z)){match=false;break;}
      if(match){a.sites.push_back(v);it=need[k].erase(it);}else ++it;
     }
     assert(!a.sites.empty());c.requested+=a.sites.size();
     c.blocks.push_back(std::move(a));
    }
   }
   reverse(c.blocks.begin(),c.blocks.end());
  }
  uniqueList(c.guard);
  for(int u:c.guard)assert(owner[u]&~released);
  return c;
 }
};
}
