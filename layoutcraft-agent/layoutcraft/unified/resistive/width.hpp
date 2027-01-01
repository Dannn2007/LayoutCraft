#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <cmath>
#include <vector>
#include <algorithm>
#include <queue>
#include <string>
#include <random>
#include <ctime>
using namespace std;
struct Pin {int x,y,mask;};
using Path=vector<int>;
struct Net {
 int id,front;
 vector<Pin> pins;
 vector<Path> paths;
 vector<int> tracks,holes,shadow,core,rim;
 int clash=0;
};
int W,H,N,NN,M,roundno;
bool balanced=false,exchangeMode=false;
int moves[8];
struct Cell {int core=0,fixed=0, occupied=0,hist=0,self=0;};
vector<Cell> board;
struct Search {int stage=0,dist=0,prev=-1;};
vector<Search> trees;
int stamp=0, tag=1;
vector<int> guardStamp;
vector<int> disk(double dist){
 vector<int> s;
 int r=ceil(dist/pitch);
 for(int x=-r;x<=r;x++)for(int y=-r;y<=r;y++)if(pitch*hypot(x,y)<dist-1e-7)s.push_back(x+y*W);
 return s;
}
vector<int> tt,tv,vv,puff,wide;
vector<Net> nets;
string folder;
int via_cost=50, turn_cost=3, conflict=4;
double greed=1.08;
mt19937 gen;
inline int pos(int node){return node>=N?node-N:node;}
vector<int> occupied2,set2;
vector<unsigned long long> mask2;
bool thick[64]={};
vector<int> tm,tb,vm;
void update(Net& n,int weight){
 for(int u:n.rim)occupied2[u]+=weight;
 for(int u:n.shadow)board[u].occupied+=weight;for(int u:n.core)board[u].core+=weight;
}
void paint(Net& n){
 n.shadow.clear();n.rim.clear();
 const auto &foot=thick[n.id]?tm:tt, &via=thick[n.id]?vm:tv;
 const auto &edge=thick[n.id]?tb:tm;
 ++tag;
 auto mark=[&](int u){
  if(u>=0&&u<3*N && guardStamp[u]!=tag){
   n.shadow.push_back(u);
   guardStamp[u]=tag;
  }
 };
 for(int u:n.tracks){
  for(int f:foot)mark(u+f);
  int v=pos(u)+NN;
  for(int f:via)mark(v+f);
 }
 for(int p:n.holes){
  for(int f:tv){mark(p+f);mark(p+N+f);}
  for(int f:vv)mark(p+NN+f);
 }
 ++tag;
 auto rad=[&](int u){if(u>=0&&u<NN && guardStamp[u]!=tag){n.rim.push_back(u);guardStamp[u]=tag;}};
 for(int u:n.tracks)for(int k:edge)rad(u+k);
 for(int p:n.holes)for(int k:vm){rad(p+k);rad(p+N+k);}
 ++tag;
 static auto r=disk(.116),rv=disk(.31),rvv=disk(.50);
 n.core.clear();
 auto cmark=[&](int u){if(u>=0&&u<3*N&&guardStamp[u]!=tag){n.core.push_back(u);guardStamp[u]=tag;}};
 for(int u:n.tracks){
    for(int f:r)cmark(u+f);
    for(int f:rv)cmark(NN+pos(u)+f);
 }
 for(int u:n.holes){
    for(int f:rv){cmark(u+f);cmark(u+N+f);}
    for(int f:rvv)cmark(u+NN+f);
 }
 update(n,1);
}
struct Item{
 int score,cost,node;
 bool operator<(Item const& rhs)const{
  return score==rhs.score ? cost<rhs.cost : score>rhs.score;
 }
};
inline int oct(int dx,int dy){return 10*max(dx,dy)+4*min(dx,dy);}
using Bits=uint64_t;
vector<Bits> owner;
Bits released=0;
vector<Bits> forbid;
inline int allowed(int id,int j){
 if(thick[id]&&j<NN)return (!set2[j]||set2[j]==id)&&!(mask2[j]&~released);
 return (board[j].fixed==0||board[j].fixed==id)&&!(owner[j]&~released)&&(forbid.empty()||!(forbid[j]&(Bits(1)<<id)));}
vector<short> risk;
int reference,penalty,unreached;
bool planeFallback=false;
inline int electrical(int id,int a){return id==reference?0:(risk[a]*penalty+50)/100;}
bool connect(Net& net,Path& tree,Pin dst){
 int id=net.id;
 int end=dst.x+dst.y*W;
 ++stamp;
 priority_queue<Item> q;
 auto relax=[&](int a,int cost,int parent){
  auto& p=trees[a];
  if(p.stage==stamp && p.dist<=cost)return;
  p={stamp,cost,parent};
  int u=pos(a);
  int estimate=oct(abs(u%W-dst.x),abs(u/W-dst.y));
  if(!(dst.mask & (a<N?1:2)))estimate+=10*via_cost;
  q.push({cost+int(greed*estimate),cost,a});
 };
 for(int s:tree)relax(s,0,-1);
 int target=-1;
 while(!q.empty()){
  auto cur=q.top();q.pop();
  int a=cur.node;
  if(cur.cost!=trees[a].dist) continue;
  int p=pos(a);
  if(p==end&&(dst.mask&(a<N?1:2))){target=a;break;}
  int last=trees[a].prev;
  for(int i=0;i<8;i++){
   int m=moves[i],b=a+m;
   if(!allowed(id,b)||b==last)continue;
   int base=cur.cost+(i<4?10:14);
   if(trees[b].stage==stamp&&trees[b].dist<=base)continue;
   auto &c=board[b];int occ=thick[id]?occupied2[b]:c.occupied;
   if(occ && conflict<0)continue;
   int bend=last!=-1 && abs(a-last)<N && a-last!=m ? turn_cost*10:0;
   int price=base+bend+c.hist+electrical(id,b)+(occ*3+c.core*20)*conflict;
   relax(b,price,a);
  }
  if(net.front||!allowed(id,p+NN)||board[NN+p].self)continue;
  int b=a<N?a+N:a-N;
  if(!allowed(id,b)||b==last)continue;
  auto &v=board[NN+p];
  if(conflict<0 && (v.occupied||(thick[id]?occupied2[b]:board[b].occupied)))continue;
  relax(b,cur.cost+10*via_cost+electrical(id,p+NN)*7+v.hist+board[b].hist+conflict*(19*v.occupied+84*v.core+3*(thick[id]?occupied2[b]:board[b].occupied)+20*board[b].core),a);
 }
 if(target<0)return false;
 Path path;
 for(int a=target;a>=0;a=trees[a].prev)path.push_back(a);
 for(int a:path){
  tree.push_back(a);
  net.tracks.push_back(a);
  if(trees[a].prev>=0&&abs(trees[a].prev-a)==N){
   int p=pos(a);
   net.holes.push_back(p);
   for(int f:vv)if(p+f>=0&&p+f<N)board[NN+p+f].self++;
  }
 }
 if(path.size()>1)net.paths.push_back(path);
 return true;
}
vector<Net> permanent;
bool route(Net& n,int start){
 auto& base=permanent[n.id];
 n.tracks.clear();n.holes.clear();n.paths.clear();
 vector<Pin> rest=n.pins;
 Path tree;
 auto add=[&](Pin p){
  for(int l=0;l<2;l++)if(p.mask&(1<<l)){
   tree.push_back(p.x+p.y*W+l*N);
   n.tracks.push_back(tree.back());
  }
 };
 if(!base.tracks.empty()){
  tree=base.tracks;
  for(int d=rest.size()-1;d>=0;d--){
   Pin p=rest[d];int a=p.x+p.y*W;
   for(int x:tree)if(pos(x)==a&&(p.mask&(x>=N?2:1))){rest.erase(rest.begin()+d);break;}
  }
 }else{add(rest[start]);rest.erase(rest.begin()+start);}
 bool ok=true;
 while(!rest.empty()){
  int k=0,mn=1000000000;
  for(int j=0;j<(int)rest.size();j++){
   Pin p=rest[j];
   for(int v:tree){
    int u=pos(v);
    int dist=oct(abs(u%W-p.x),abs(u/W-p.y))+((p.mask&(v<N?1:2))?0:via_cost*6);
    if(dist<mn){k=j;mn=dist;}
   }
  }
  if(!connect(n,tree,rest[k])){
   if(false)fprintf(stderr,"no path net %d at %d %d, nodes %d left %ld\n",n.id,rest[k].x,rest[k].y,int(tree.size()),rest.size());
   if(planeFallback && n.id==reference){
    ++unreached;rest.erase(rest.begin()+k);continue;
   }
   ok=false;break;
  }
  add(rest[k]);
  rest.erase(rest.begin()+k);
 }
 for(int v:n.holes)for(int d:vv)if(v+d>=0&&v+d<N)board[NN+v+d].self--;
 for(int a:n.holes)for(int b:n.holes)if(a!=b&&hypot(a%W-b%W,a/W-b/W)*pitch<.799999)ok=false;
 return ok;
}
#include <chrono>
#include <array>
#include <cassert>
#include <fstream>
#include <tuple>
#include <set>
#include <sstream>
#include <iostream>
#include <map>
#include <unordered_set>
#include <numeric>
#include <limits>
void init(){
 auto f=fopen("pins.txt","r");
 assert(f && fscanf(f,"%d%d%d",&W,&H,&M)==3 && M<=62 && W>=20 && H>=20 && W<3000 && H<3000);
 N=W*H;NN=N*2;board.resize(N*3);trees.resize(NN);guardStamp.resize(3*N);
 int dirs[]={1,-1,W,-W,W+1,W-1,-W-1,-W+1};
 copy(dirs,dirs+8,moves);
 tt=disk(.26);tv=disk(.546);vv=disk(.800);
 puff=disk(.098);wide=disk(.21);
 auto g=fopen("fixed.bin","rb");vector<short> b(N*3);
 if(!g||fread(b.data(),sizeof(short),N*3,g)!=3*N)abort();
 fclose(g);
 for(int j=0;j<3*N;j++)board[j].fixed=b[j];
 nets.resize(M+1);
 
 for(int i=1;i<=M;i++){
  int id,a,fr;assert(fscanf(f,"%d%d%d",&id,&a,&fr)==3 && id==i && a>=2 && a<=62);
  auto& n=nets[id];n.id=id;n.front=fr;n.pins.resize(a);
  for(auto&p:n.pins)assert(fscanf(f,"%d%d%d",&p.x,&p.y,&p.mask)==3 && p.x>0 && p.y>0 && p.x<W-1 && p.y<H-1 && p.mask>=1 && p.mask<=3);
  
 }
 fclose(f);
}

void bandInit(){
 ifstream f("wide.bin",ios::binary);vector<short> static2(NN);f.read((char*)static2.data(),NN*2);assert(f);
 set2.assign(static2.begin(),static2.end());occupied2.assign(NN,0);mask2.assign(NN,0);
 ifstream s("classes");double width;int id;
 s>>width;while(s>>id)thick[id]=true;
 tm=disk(.195+width*.5);tb=disk(.13+width);vm=disk(.481+width*.5);
}
