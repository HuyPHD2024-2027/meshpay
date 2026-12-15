// Half-second asynchronous Epidemic approximation. A bit identifies (payment, kind):
// group request, eight individual returns, then background confirmation traffic.
#include <algorithm>
#include <array>
#include <bitset>
#include <cmath>
#include <cstring>
#include <iostream>
#include <numeric>
#include <random>
#include <vector>
using namespace std;
constexpr int N=240, nodes=24, TICKS=360;
constexpr double DT=0.5, PI=3.14159265358979323846;
using Store=bitset<N*10>;
struct Point {double x,y;};
struct Edge {int i,j; double capacity;};

int main(){
    int seed, first, last, refuse, mode, ne, nc, np, ns;
    double setup, beta, link_rate[17], size[10], weights[8];
    cin>>seed>>first>>last>>refuse>>mode>>ne>>nc>>np>>ns>>setup>>beta;
    for(auto &p:link_rate) cin>>p;
    for(auto &b:size) cin>>b;
    for(auto &w:weights) cin>>w;
    double total=accumulate(weights,weights+8,0.);
    Point initial[nodes], velocity[nodes];
    vector<array<Point,nodes>> traj;
    if(mode==0){
        for(int i=0;i<nodes;i++) cin>>initial[i].x>>initial[i].y>>velocity[i].x>>velocity[i].y;
    }else{
        traj.resize(181);
        for(int t=0;t<=180;t++)
            for(int i=0;i<nodes;i++) cin>>traj[t][i].x>>traj[t][i].y;
    }
    vector<Point> errors(ne), connections(nc);
    vector<double> processing(np), residual(ns);
    for(auto &v:errors) cin>>v.x>>v.y;
    for(auto &c:connections) cin>>c.x>>c.y;
    for(auto &p:processing) cin>>p;
    for(auto &s:residual) cin>>s;
    if(!cin) return 1;
    vector<double> conn_ok_delays;
    for(const auto &c:connections) if(c.x>0.5) conn_ok_delays.push_back(c.y);
    if(conn_ok_delays.empty()) conn_ok_delays.push_back(0.0);
    for(int rep=first;rep<last;rep++){
        mt19937 rng(seed*10000+rep);
        auto pick=[&](auto &v){return v[rng()%v.size()];};
        Point pos[nodes], v[nodes];
        if(mode==0){
            for(int i=0;i<nodes;i++){
                pos[i]=initial[i];
                auto e=pick(errors);
                v[i]={velocity[i].x+e.x,velocity[i].y+e.y};
            }
        }
        Store store[nodes], own[nodes];
        int source[N];
        double latency[N], votes[N]={};
        fill_n(latency,N,-1.);
        for(int p=0;p<N;p++){
            source[p]=rng()%16;
            own[source[p]].set(10*p).set(10*p+9);
        }
        vector<pair<int,int>> ready[TICKS+1];
        bool prev_active[nodes][nodes]={};
        for(int tick=0;tick<TICKS;tick++){
            if(tick<240) store[source[tick]].set(10*tick);
            for(auto [i,b]:ready[tick]) store[i].set(b);
            Point x[nodes];
            if(mode==0){
                if(tick>0){
                    for(int i=0;i<nodes;i++){
                        pos[i].x+=v[i].x*DT;
                        pos[i].y+=v[i].y*DT;
                        bool hit=false;
                        if(pos[i].x<=0.0){pos[i].x=0.0; hit=true;}
                        else if(pos[i].x>=200.0){pos[i].x=200.0; hit=true;}
                        if(pos[i].y<=0.0){pos[i].y=0.0; hit=true;}
                        else if(pos[i].y>=160.0){pos[i].y=160.0; hit=true;}
                        if(hit){
                            double sp=hypot(v[i].x,v[i].y);
                            double ang=2.0*PI*generate_canonical<double,32>(rng);
                            double vx=sp*cos(ang), vy=sp*sin(ang);
                            if(pos[i].x<=0.0 && vx<0.0) vx=-vx;
                            if(pos[i].x>=200.0 && vx>0.0) vx=-vx;
                            if(pos[i].y<=0.0 && vy<0.0) vy=-vy;
                            if(pos[i].y>=160.0 && vy>0.0) vy=-vy;
                            v[i]={vx,vy};
                        }
                    }
                }
                for(int i=0;i<nodes;i++) x[i]=pos[i];
            }else{
                int t0=min(tick/2,180), t1=min(t0+1,180);
                double a=(tick%2)*0.5;
                for(int i=0;i<nodes;i++)
                    x[i]={(1.0-a)*traj[t0][i].x+a*traj[t1][i].x,
                          (1.0-a)*traj[t0][i].y+a*traj[t1][i].y};
            }
            vector<Edge> edges;
            int degree[nodes]={};
            bool curr_active[nodes][nodes]={};
            for(int i=0;i<nodes;i++){
                for(int j=0;j<i;j++){
                    double dx=x[i].x-x[j].x,dy=x[i].y-x[j].y,d2=dx*dx+dy*dy;
                    int band=min(int(sqrt(d2)/5.0),16);
                    double p_tick=1.0-sqrt(max(0.0,1.0-link_rate[band]));
                    double p_edge=prev_active[i][j]?min(0.80,2.3*link_rate[band]):p_tick;
                    if(generate_canonical<double,32>(rng)>=p_edge) continue;
                    double conn_delay=prev_active[i][j]?0.0:pick(conn_ok_delays);
                    double available=prev_active[i][j]
                        ?DT-max(.001,0.5*(setup+pick(residual)))
                        :DT-conn_delay-max(.001,setup+0.5*pick(residual));
                    if(available<=0) continue;
                    curr_active[i][j]=curr_active[j][i]=true;
                    edges.push_back({i,j,available/beta});
                    degree[i]++; degree[j]++;
                }
            }
            shuffle(edges.begin(),edges.end(),rng);
            for(auto [i,j,cap]:edges){
                // Share each station's service budget across its simultaneous peers.
                cap=min(262144.,cap/max(degree[i],degree[j]));
                if(rng()%2) swap(i,j);
                for(int dir=0;dir<2;dir++,swap(i,j)){
                    Store diff=store[i]&~store[j];
                    if(refuse&(1<<i)) diff &= own[i];
                    int count=0;
                    for(auto b=diff._Find_first();b<diff.size() && count<64;b=diff._Find_next(b)){
                        if((cap-=size[b%10])<0) break;
                        store[j].set(b);
                        count++;
                        int p=b/10,k=b%10;
                        if(j>=16 && k==0){
                            int d_ticks=int(floor(pick(processing)/DT));
                            if(d_ticks==0) store[j].set(10*p+j-15);
                            else if(tick+d_ticks<TICKS) ready[tick+d_ticks].push_back({j,10*p+j-15});
                        }
                        if(j==source[p] && k>0 && k<9 && latency[p]<0){
                            votes[p]+=weights[k-1];
                            if(3*votes[p]>2*total){
                                latency[p]=(tick+1)*DT-p*.5;
                                store[j].set(10*p+9);
                            }
                        }
                    }
                }
            }
            memcpy(prev_active,curr_active,sizeof(prev_active));
        }
        for(double l:latency) cout<<l<<" ";
        cout<<"\n";
    }
}
