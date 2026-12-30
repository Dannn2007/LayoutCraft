#pragma once
#include "data.hpp"
#include "select.hpp"
#include <map>
#include <iostream>
#include <iomanip>
#include <numeric>
#include <iterator>
#include <array>
#include <sstream>
#include <algorithm>
#include <chrono>
#include <utility>
#include <cmath>
using namespace std;
struct Q {int i,x,j,y;};
struct Case {
 Bank b{2,0}; Domains D{},a{};Bits mask=0; int num=0,miss=0; vector<Q> jobs;
 Case(string name){
  string path="../LC-kernel-audit/joint/"+name+"/";
  ifstream f(path+"bank.txt"), t(path+"trees.bin",ios::binary),qs("queries/"+name);
  int partial,val;f>>M>>partial>>val;assert(f&&!partial&&M<63);
  mask=one(M+1)-2;nets.assign(M+1,{});
  for(int i=1;i<=M;i++){
   int z,k,r;f>>z>>k>>r;assert(z==i&&k<63&&r<k);D[i]=one(k)-1;a[i]=r<0?0:one(r);miss+=(r<0);
   for(int u=0;u<k;u++){
    int h[3];assert(t.read((char*)h,sizeof h));assert(h[0]==i);t.seekg(h[1]*4,ios_base::cur);
    Plan p;p.cost=h[2];for(int j=1;j<=M;j++)assert(f>>p.ban[j]);
    b.options[i].push_back(std::move(p));num++;
   }
  }
  assert(2*(M-miss)==val);
  for(int i=1;i<=M;i++)for(int u=0;u<(int)b.options[i].size();u++)for(int j=1;j<=M;j++){
   Bits x=b.options[i][u].ban[j];
   assert((x&~D[j])==0); if(a[i]==one(u))assert(!(x&a[j]));
   for(;x;x&=x-1)assert(b.options[j][lowIndex(x)].ban[i]&one(u));
  }
  Q q;while(qs>>q.i>>q.x>>q.j>>q.y){q.i++;q.j++; if(q.j)assert(!(b.options[q.i][q.x].ban[q.j]&one(q.y)));jobs.push_back(q);}
  assert(jobs.size()>=size_t(num));
 }
 Domains domain(Q q,bool after=true)const {
  Domains r=D; r[q.i]=r[q.j]=0;
  if(after)for(int j=1;j<=M;j++)r[j]&=~(b.options[q.i][q.x].ban[j]|(q.j?b.options[q.j][q.y].ban[j]:0));
  return r;
 }
 Bits groups(Q q)const{return mask&~(one(q.i)|one(q.j));}
 int warm(const Domains& d)const{int r=0;for(int i=1;i<=M;i++)r+=bool(d[i]&a[i]);return r;}
};
inline double tick(){return chrono::duration<double>(Clock::now().time_since_epoch()).count();}
