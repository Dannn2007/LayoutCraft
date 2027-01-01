// Standalone checker. Reconstruct the proof using only public grid data, not solver headers.
#include <vector>
#include <string>
#include <fstream>
#include <sstream>
#include <cassert>
#include <iostream>
#include <algorithm>
#include <cstdint>
using namespace std;
using V=vector<int>;using M=uint64_t;
int w,h,n,m;vector<short> fixedMap;vector<M> ban,plates;
vector<int> front;vector<V> terminals;
M bit(int i){return 1ULL<<i;}
bool clash(int p,int q){
 if(p<0)return false;
 int x=p%w-q%w,y=p%n/w-q%n/w;
 return x*x+y*y<=((p>=2*n&&q>=2*n)?256:((p>=2*n||q>=2*n)?122:((p/n==q/n)?47:-1)));
}
vector<int> zone,marked;int epoch=0;
bool separate(int i,const V& sites){
 assert(!sites.empty());epoch++;
 int p=sites.front();
 if(p>=0)for(int dx=-16;dx<=16;dx++)for(int dy=-16;dy<=16;dy++)for(int l=0;l<3;l++){
  int x=p%w+dx,y=p%n/w+dy;if(x<0||x>=w||y<0||y>=h)continue;
  int q=x+y*w+n*l;
  if(all_of(sites.begin(),sites.end(),[&](int s){return clash(s,q);}))zone[q]=epoch;
 }
 auto ok=[&](int x){return (fixedMap[x]==0||fixedMap[x]==i)&&!(ban[x]&bit(i))&&zone[x]!=epoch;};
 auto& T=terminals[i];
 for(int u:T)if(!ok(u))return true;
 // One full-grid BFS from first terminal. No quotient graph or spatial indexes.
 V q{T[0]};marked[T[0]]=epoch;
 for(size_t k=0;k<q.size();k++){
  int u=q[k];
  auto step=[&](int v){if(marked[v]!=epoch&&ok(v)){marked[v]=epoch;q.push_back(v);}};
  for(int x=-1;x<=1;x++)for(int y=-1;y<=1;y++){
   int a=u%w+x,b=u%n/w+y;if(a>=0&&a<w&&b>=0&&b<h)step(a+b*w+(u/n)*n);
  }
  if((plates[u%n]&bit(i))||(!front[i]&&ok(u%n+2*n)))step(u<n?u+n:u-n);
 }
 for(int u:T)if(marked[u]!=epoch)return true;
 return false;
}
void frontier(int i,const vector<char>& B){
 // With only K blocked, no terminal can escape to an old blocked resource.
 epoch++;int s=terminals[i][0];
 if(ban[s]&bit(i))return;
 V q{s};marked[s]=epoch;
 for(size_t k=0;k<q.size();k++){
  int u=q[k];assert(!B[u]);
  auto step=[&](int v){if(marked[v]!=epoch&&(fixedMap[v]==0||fixedMap[v]==i)&&!(ban[v]&bit(i))){marked[v]=epoch;q.push_back(v);}};
  if(u>=2*n){step(u-2*n);step(u-n);continue;}
  for(int x=-1;x<=1;x++)for(int y=-1;y<=1;y++){
   int a=u%w+x,b=u%n/w+y;if(a>=0&&a<w&&b>=0&&b<h)step(a+b*w+(u/n)*n);
  }
  if(plates[u%n]&bit(i))step(u<n?u+n:u-n);
  if(!front[i])step(2*n+u%n);
 }
}
int main(int argc,char**argv){
 ifstream pins("pins.txt");pins>>w>>h>>m;n=w*h;assert(w>0&&h>0&&m<=62);
 zone.resize(3*n);marked.resize(3*n);fixedMap.resize(3*n);ban.resize(3*n);
 plates.resize(n);terminals.resize(m+1);front.resize(m+1);
 ifstream f("fixed.bin",ios::binary);f.read((char*)fixedMap.data(),6*n);assert(f);
 for(int i=1;i<=m;i++){
  int j,k;pins>>j>>k>>front[i];assert(j==i);
  while(k--){int x,y,l;pins>>x>>y>>l;int u=x+w*y;
   if(l==3)plates[u]|=bit(i);
   for(int a=0;a<2;a++)if(l&(1<<a))terminals[i].push_back(u+a*n);
  }
 }
 ifstream C(argv[1]);string kind,s;int t;M group;
 C>>kind>>t>>group;group|=bit(t);getline(C,s);getline(C,s);istringstream K(s);int v;
 while(K>>v)ban.at(v)=group;
 if(kind=="frontier"){
  vector<char> B(3*n);cin.read(B.data(),B.size());assert(cin);
  for(int i=1;i<=m;i++)if(group&bit(i))frontier(i,B);
  cout<<"0 0\n";return 0;
 }
 assert(kind=="slice");bool last=false;int prev=-1,same=0,k=0,total=0;
 while(getline(C,s)){
  istringstream L(s);int stage,i;L>>stage>>i;assert(L&&!last&&stage>=prev&&(group&bit(i)));
  assert(stage!=prev||same==i);prev=stage;same=i;V sites;
  while(L>>v)sites.push_back(v);
  assert(separate(i,sites));k++;
  if(sites==V{-1})last=true;
  else for(int p:sites){ban.at(p)|=group&~bit(i);total++;}
 }
 assert(last);cout<<k<<" "<<total<<"\n";
}
