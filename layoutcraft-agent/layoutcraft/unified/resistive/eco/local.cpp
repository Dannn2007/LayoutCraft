// Two-layer octilinear A*. Soft turn cost is heuristic (one label per cell).
#include <algorithm>
#include <cstdio>
#include <queue>
#include <vector>
#include <functional>
#include <cmath>
using namespace std;
int main(){
 int w,h,a,c,via,bend; if(scanf("%d%d%d%d%d%d",&w,&h,&a,&c,&via,&bend)!=6)return 2;getchar();
 int m=w*h; vector<unsigned char> f(3*m);
 if(fread(f.data(),1,f.size(),stdin)!=f.size())return 2;
 vector<int> prev(m*2,-1),g(m*2,1<<29);
 using item=pair<int,int>;priority_queue<item,vector<item>,greater<item>> q;
 auto H=[&](int k){
  int x=abs(k%w-c%w), y=abs(k%m/w-c%m/w);
  return 10*max(x,y)+4*min(x,y)+(k/m!=c/m?via:0);
 };
 if(f[a]||f[c])return 0;
 g[a]=0;q.push({H(a),a});
 while(!q.empty()){
  int s=q.top().first,u=q.top().second;q.pop();if(g[u]+H(u)!=s)continue;
  if(u==c){for(int i=u;i!=-1;i=prev[i])printf("%d ",i);return 0;}
  auto push=[&](int j,int cost){
   if(f[j] || g[u]+cost>=g[j])return;
   g[j]=g[u]+cost;prev[j]=u;q.push({g[j]+H(j),j});
  };
  if(!f[2*m+u%m])push(u<m?u+m:u-m,via);
  if(! (u%w) || u%w==w-1 || u%m<w || u%m>=m-w)continue;
  for(int y=-1;y<=1;y++)for(int x=-1;x<=1;x++)if(y||x){
   int j=u+y*w+x;
   push(j,(x&&y?14:10)+((prev[u]<0||prev[u]/m!=u/m||j-u==u-prev[u])?0:bend));
  }
 }
}
