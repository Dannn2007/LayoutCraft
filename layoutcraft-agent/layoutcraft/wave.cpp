// Bounded wave from the targets, then heading-aware search. Stateless per branch.
// The Python caller independently rechecks every emitted edge and via.
#include <vector>
#include <queue>
#include <algorithm>
#include <chrono>
#include <tuple>
#include <cstdint>
using namespace std;
using Q = tuple<int,int,int>;
extern "C" int wave(int w,int h,const uint8_t *mask,const uint8_t *cost,
                    const int *start,int ns,const int *goal,int ng,int via,
                    int *path,int capacity,uint8_t *front,int *visits,double seconds) {
 try {
    const int a=w*h, n=2*a, INF=1000000000;
    if(w<3 || h<3 || w>2000000 || h>2000000 || int64_t(w)*h>2000000 || ns<1 || ng<1)return -4;
    auto begin=chrono::steady_clock::now();
    auto overtime=[&](){return chrono::duration<double>(chrono::steady_clock::now()-begin).count()>seconds;};
    int offset[]={1,w+1,w,w-1,-1,-w-1,-w,1-w};
    vector<int> back(n,INF);
    vector<uint8_t> flags(n);
    priority_queue<Q,vector<Q>,greater<Q>> heap;
    auto mark=[&](int i){if(front[i]<255)++front[i];};
    for(int j=0;j<ns;++j){int i=start[j];if(i<0||i>=n||mask[i])return -4;flags[i]|=1;}
    for(int j=0;j<ng;++j){
        int i=goal[j];if(i<0||i>=n||mask[i])return -4;
        flags[i]|=2;back[i]=0;heap.emplace(0,0,i);
    }
    int bound=INF;
    // No heading or corner penalty here. Clamp unsettled distances at the
    // frontier when the nearest source is reached.
    while(!heap.empty()){
        auto [f,g,i]=heap.top();heap.pop();
        if(g!=back[i])continue;
        if((++visits[0]&4095)==0 && overtime())return -2;
        if(flags[i]&1){bound=g;break;}
        int surcharge=cost?cost[i]:0;
        auto relax=[&](int j,int price){
            if(j<0||j>=n)return;
            if(mask[j]){mark(j);return;}
            if(price<back[j]){back[j]=price;heap.emplace(price,price,j);}
        };
        for(int k=0;k<8;k++)relax(i+offset[k],g+(k%2?14:10)+surcharge);
        if(via && !mask[n+i%a])relax(i<a?i+a:i-a,g+via);
        else if(via)mark(n+i%a);
    }
    if(bound==INF)return 0;
    heap={};
    vector<int> best(n*9,INF),prev(n*9,-1);
    auto push=[&](int i,int k,int g,int p){
        if(i<0||i>=n||mask[i])return;
        int s=9*i+k;
        if(g>=best[s])return;
        best[s]=g;prev[s]=p;
        heap.emplace(g+min(back[i],bound)*11/10,g,s);
    };
    for(int j=0;j<ns;++j)push(start[j],8,0,-1);
    while(!heap.empty()){
        auto [f,g,s]=heap.top();heap.pop();
        if(g!=best[s])continue;
        if((++visits[1]&4095)==0 && overtime())return -2;
        if(visits[1]>2400000)return -3;
        int i=s/9,k=s%9;
        if(flags[i]&2){
            int m=0;
            while(s>=0){if(m==capacity)return -3;path[m++]=s/9;s=prev[s];}
            reverse(path,path+m);return m;
        }
        for(int t=k==8?0:k-1;t<=(k==8?7:k+1);++t){
            int dir=(t+8)%8,j=i+offset[dir];
            if(j<0||j>=n||flags[j]&1)continue;
            if(mask[j]){mark(j);continue;}
            push(j,dir,g+(dir%2?14:10)+(k!=8&&dir!=k?7:0)+(cost?cost[j]:0),s);
        }
        if(via && (k!=8 || prev[s]<0) && !mask[n+i%a]){
            int j=i<a?i+a:i-a;
            if(!(flags[j]&1))push(j,8,g+via,s);
        }
    }
    return 0;
 } catch(...){return -4;}
}

