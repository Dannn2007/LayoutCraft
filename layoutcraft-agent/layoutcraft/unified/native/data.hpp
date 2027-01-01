#include "maze.hpp"
using Clock=chrono::steady_clock;
inline Bits bit(int i){return Bits(1)<<i;}
inline int pop(Bits m){return __builtin_popcountll(m);}
inline int indexOf(Bits m){return __builtin_ctzll(m);}
vector<int> members(Bits x){
 vector<int> a;
 for(;x;x&=x-1)a.push_back(indexOf(x));
 return a;
}
void occupy(Net& n){
 n.tracks.clear();n.holes.clear();n.shadow.clear();
 for(auto p:n.pins)for(int l=0;l<2;l++)if(p.mask&bit(l))n.tracks.push_back(p.x+p.y*W+l*N);
 for(auto& a:n.paths){
  for(int v:a)n.tracks.push_back(v);
  for(int i=1;i<int(a.size());i++)if(abs(a[i]-a[i-1])==N)n.holes.push_back(pos(a[i]));
 }
}
Bits blockers(const Net& n){
 Bits r=0;for(int x:n.tracks)r|=owner[x];
 for(int h:n.holes)r|=owner[NN+h];
 return r;
}
Bits active=0,mobile=0,locked=0;
int goal;double secondsCap;
Clock::time_point start;
double elapsed(){return chrono::duration<double>(Clock::now()-start).count();}
bool over(){return elapsed()>=secondsCap;}
vector<Net> work;
