package research.healthcare;

import java.util.*;

/** Explicit discrete multiobjective adaptations; not a reconstruction of the manuscript. */
public class Optimizers {
    public static final Set<String> NAMES=Set.of("MO_AOA","NSGA_II","PSO","ACO","ROUND_ROBIN",
        "MO_AOA_V1","MO_AOA_V2","MO_AOA_V3","MO_AOA_V4","MO_AOA_V5");
    /** Ablation flags for the MO-AOA variants (R3.1). Each variant toggles exactly one component
     * relative to the full method: V1 weighted sum, no archive, no repair; V2 Pareto, no repair;
     * V3 weighted sum + repair; V4 index-rounding operator; V5 random-only initialization. */
    boolean weightedSum=false;   // V1, V3: scalar equal-weight fitness, no Pareto archive
    boolean indexRounding=false; // V4: continuous update + rounding instead of reassignment
    boolean randomInit=false;    // V5: skip the heuristic seeds in the initial population
    public static class Solution {
        public final int[] map; public final double[] f;
        int rank; double crowd;
        Solution(int[] map,double[] f){this.map=map.clone();this.f=f.clone();}
    }
    /** wallSeconds = search wall-clock time (Table 6); cpuSeconds = CPU time of the single search thread, to detect OS sleep/contention. */
    /** repairs = capped (non-alarm) repair moves, alarmRepairs = uncapped alarm moves, both summed over all evaluations. */
    public record Result(List<Solution> archive,long repairs,long alarmRepairs,int evaluations,double cpuSeconds,double wallSeconds,List<Checkpoint> progress){}
    final ExperimentModel m; final Random rng; final boolean repair; final int maxRepairs;
    List<Solution> archive=new ArrayList<>(); int evaluations=0; long repairs=0, alarmRepairs=0;
    Optimizers(ExperimentModel m,boolean repair){this.m=m; rng=new Random(m.seed ^ 0x6A09E667F3BCC909L); this.repair=repair; maxRepairs=repair?(int)Math.round(m.n*m.repairFraction):0;}
    /** Constrained dominance: fewer critical misses (f[4]) always wins; with equal misses, Pareto dominance on f[0..3]. */
    public static boolean dominates(double[] a,double[] b){
        int c=ExperimentModel.OBJECTIVES;
        if(a.length>c&&b.length>c){if(a[c]<b[c])return true;if(a[c]>b[c])return false;}
        boolean strict=false;for(int k=0;k<c;k++){if(a[k]>b[k])return false;if(a[k]<b[k])strict=true;}return strict;
    }
    public static List<Solution> front(List<Solution> xs){
        List<Solution> out=new ArrayList<>();
        outer:for(Solution s:xs){for(Solution a:out)if(dominates(a.f,s.f)||Arrays.equals(a.f,s.f))continue outer;
            out.removeIf(a->dominates(s.f,a.f));out.add(s);}return out;
    }
    static void crowd(List<Solution> xs){
        for(Solution s:xs)s.crowd=0;
        if(xs.size()<3){for(Solution s:xs)s.crowd=Double.POSITIVE_INFINITY;return;}
        for(int k=0;k<4;k++){
            final int axis=k;List<Solution> sorted=new ArrayList<>(xs);sorted.sort(Comparator.comparingDouble(s->s.f[axis]));
            double range=sorted.get(sorted.size()-1).f[k]-sorted.get(0).f[k];if(range==0)continue;
            sorted.get(0).crowd=sorted.get(sorted.size()-1).crowd=Double.POSITIVE_INFINITY;
            for(int i=1;i<sorted.size()-1;i++)sorted.get(i).crowd+=(sorted.get(i+1).f[k]-sorted.get(i-1).f[k])/range;
        }
    }
    static List<Solution> select(List<Solution> pool,int limit){
        List<Solution> left=new ArrayList<>(pool), out=new ArrayList<>();int rank=0;
        while(!left.isEmpty()&&out.size()<limit){
            List<Solution> level=new ArrayList<>();
            for(Solution s:left){boolean dominated=false;for(Solution o:left)if(dominates(o.f,s.f)){dominated=true;break;}if(!dominated)level.add(s);}
            for(Solution s:level)s.rank=rank;crowd(level);level.sort(Comparator.comparingDouble((Solution s)->s.crowd).reversed());
            out.addAll(level.subList(0,Math.min(limit-out.size(),level.size())));left.removeAll(level);rank++;
        }return out;
    }
    /** Evaluates a candidate; the deadline repair (if enabled) rewrites the mapping in place before it is stored. */
    Solution evaluate(int[] map){
        map=map.clone();ExperimentModel.Evaluation e=m.evaluate(map,repair,maxRepairs);repairs+=e.repairs();alarmRepairs+=e.alarmRepairs();
        Solution s=new Solution(map,e.f());evaluations++;
        // External archive: insert unless dominated by or equal to a member; drop members the newcomer dominates.
        boolean rejected=false;for(Solution a:archive)if(dominates(a.f,s.f)||Arrays.equals(a.f,s.f)){rejected=true;break;}
        if(!rejected){
            archive.removeIf(a->dominates(s.f,a.f));archive.add(new Solution(map,s.f));
            if(archive.size()>m.capacity){crowd(archive);archive.sort(Comparator.comparingDouble((Solution x)->x.crowd).reversed());archive=new ArrayList<>(archive.subList(0,m.capacity));}
        }
        return s;
    }
    /** Per-iteration log for convergence (Fig. 5) and diversity (Table 9): archive objectives every hv_log_every iterations. */
    public record Checkpoint(int iteration,int evaluations,int archiveSize,double meanCrowding,double[][] front){}
    final List<Checkpoint> progress=new ArrayList<>();
    void checkpoint(int iteration){
        if(iteration!=0&&iteration!=m.iterations&&iteration%m.hvLogEvery!=0)return;
        List<Solution> copy=new ArrayList<>(archive);crowd(copy);
        double sum=0;int finite=0;for(Solution s:copy)if(Double.isFinite(s.crowd)){sum+=s.crowd;finite++;}
        double[][] front=new double[copy.size()][];for(int i=0;i<copy.size();i++)front[i]=copy.get(i).f.clone();
        progress.add(new Checkpoint(iteration,evaluations,copy.size(),finite==0?Double.NaN:sum/finite,front));
    }
    Solution leader(){crowd(archive);Solution a=archive.get(rng.nextInt(archive.size())), b=archive.get(rng.nextInt(archive.size()));return a.crowd>b.crowd?a:b;}
    /** Equal-weight scalar fitness for the weighted-sum variants (V1, V3): critical misses dominate
     * (lexicographically, as in the constrained dominance), then the mean of the four normalized objectives.
     * Objectives are already on comparable scales (cost, normalized latency, energy kWh, soft-miss fraction are
     * all O(1) here), so an equal-weight mean is used without further rescaling. Lower is better. */
    static double weightedFitness(double[] f){
        int c=ExperimentModel.OBJECTIVES;
        double misses=f.length>c?f[c]:0;
        double sum=0;for(int k=0;k<c;k++)sum+=f[k];
        return misses*1e6+sum/c;   // critical misses swamp the scalar term, matching feasibility-first selection
    }
    int[] randomMap(){int[] a=new int[m.n];for(int k=0;k<m.n;k++)a[k]=rng.nextInt(m.vms);return a;}
    public static int[] roundRobin(ExperimentModel m){int[] a=new int[m.n];for(int k=0;k<m.n;k++)a[k]=k%m.vms;return a;}
    /** Smooth weighted round-robin: VM j receives tasks in proportion to its MIPS. */
    public static int[] weightedRoundRobin(ExperimentModel m){
        int[] a=new int[m.n];double[] current=new double[m.vms];double total=Arrays.stream(m.mips).sum();
        for(int k=0;k<m.n;k++){int best=0;for(int j=0;j<m.vms;j++){current[j]+=m.mips[j];if(current[j]>current[best])best=j;}current[best]-=total;a[k]=best;}
        return a;
    }
    /** Greedy earliest finish time in arrival order, using the known arrivals and FCFS queues. */
    public static int[] earliestFinish(ExperimentModel m){
        int[] a=new int[m.n];double[] free=new double[m.vms];
        for(int k=0;k<m.n;k++){int best=0;double bestFinish=Double.POSITIVE_INFINITY;
            for(int j=0;j<m.vms;j++){double f=Math.max(m.arrival[k],free[j])+m.length[k]/m.mips[j];if(f<bestFinish){bestFinish=f;best=j;}}
            a[k]=best;free[best]=bestFinish;}
        return a;
    }
    /** Identical seeded start for every optimizer: the heuristics listed in init_heuristics (default RR,SWRR,EFT, in that order),
     * then population-|heuristics| uniform random mappings. Logged as iteration 0. */
    List<Solution> initialPopulation(){
        List<Solution> pop=new ArrayList<>();
        // V5 (randomInit): skip the RR/SWRR/EFT seeds and use a fully random initial population.
        if(!randomInit)for(String h:m.initHeuristics)pop.add(evaluate(switch(h){case "RR"->roundRobin(m);case "SWRR"->weightedRoundRobin(m);case "EFT"->earliestFinish(m);default->throw new IllegalArgumentException(h);}));
        while(pop.size()<m.population)pop.add(evaluate(randomMap()));
        checkpoint(0);return pop;
    }
    /** Discrete step size: a step of relative magnitude in [0,1] reassigns that fraction of phi*n tasks (at least one); phi = move_fraction for this algorithm. */
    double phi=Double.NaN;
    int moveCount(double magnitude){return Math.max(1,(int)Math.round(m.n*phi*Math.max(0,Math.min(1,magnitude))));}
    public static Result run(String name,ExperimentModel m){
        if(!NAMES.contains(name))throw new IllegalArgumentException("Unknown algorithm: "+name);
        // Variants V1 and V2 disable the deadline repair; all other algorithms (except ROUND_ROBIN) repair.
        boolean repair=!name.equals("ROUND_ROBIN")&&!name.equals("MO_AOA_V1")&&!name.equals("MO_AOA_V2");
        var threads=java.lang.management.ManagementFactory.getThreadMXBean();
        long started=System.nanoTime(),cpuStarted=threads.getCurrentThreadCpuTime();Optimizers o=new Optimizers(m,repair);
        // Variants reuse MO-AOA's move fraction; set the ablation flags.
        o.phi=m.moveFraction(name.startsWith("MO_AOA")?"MO_AOA":name);
        switch(name){
            case "MO_AOA_V1"->o.weightedSum=true;              // weighted sum, no archive, no repair
            case "MO_AOA_V3"->o.weightedSum=true;              // weighted sum + repair
            case "MO_AOA_V4"->o.indexRounding=true;            // index-rounding operator
            case "MO_AOA_V5"->o.randomInit=true;               // random-only initialization
            default->{}
        }
        switch(name){
            case "ROUND_ROBIN"->o.evaluate(roundRobin(m));
            case "NSGA_II"->o.nsga();
            case "ACO"->o.aco();
            case "PSO"->o.pso();
            default->o.aoa();                                  // MO_AOA and all MO_AOA_V* variants
        }
        return new Result(o.archive,o.repairs,o.alarmRepairs,o.evaluations,(threads.getCurrentThreadCpuTime()-cpuStarted)/1e9,(System.nanoTime()-started)/1e9,o.progress);
    }
    Solution tournament(List<Solution> pop){Solution a=pop.get(rng.nextInt(pop.size())),b=pop.get(rng.nextInt(pop.size()));return a.rank<b.rank||(a.rank==b.rank&&a.crowd>b.crowd)?a:b;}
    void nsga(){
        List<Solution> pop=select(initialPopulation(),m.population);
        for(int t=0;t<m.iterations;t++){
            List<Solution> union=new ArrayList<>(pop);
            for(int i=0;i<m.population;i++){
                Solution a=tournament(pop),b=tournament(pop);int[] child=a.map.clone();boolean cross=rng.nextDouble()<0.9;
                for(int k=0;k<m.n;k++){if(cross&&rng.nextBoolean())child[k]=b.map[k];if(rng.nextDouble()<1.0/m.n)child[k]=rng.nextInt(m.vms);}
                union.add(evaluate(child));
            }pop=select(union,m.population);checkpoint(t+1);
        }
    }
    /**
     * Discrete Archimedes optimization. Density, volume and acceleration are one scalar per object,
     * updated with the AOA equations (TF=exp(t/T-1), d=exp(1-t/T)-t/T, acceleration normalized to [0.1,1]).
     * The continuous step C*rand*acc*d is mapped to a number of reassigned tasks, moveCount(step/C2):
     * exploration copies those tasks' VMs from a random object; exploitation starts from an archive leader and,
     * per flag F, either takes the object's own VM (move toward it) or a random VM (move beyond the leader).
     * Dominated proposals are rejected.
     */
    void aoa(){
        final double C1=2,C2=6,C4=0.5;int p=m.population;
        Solution[] cur=initialPopulation().toArray(new Solution[0]);
        double[] density=new double[p],volume=new double[p],acc=new double[p];
        for(int i=0;i<p;i++){density[i]=rng.nextDouble();volume[i]=rng.nextDouble();acc[i]=rng.nextDouble();}
        // V4 (indexRounding): continuous position per object over VM indices, updated and rounded each step.
        double[][] position=null;
        if(indexRounding){position=new double[p][m.n];for(int i=0;i<p;i++)for(int k=0;k<m.n;k++)position[i][k]=cur[i].map[k];}
        for(int t=1;t<=m.iterations;t++){
            double phase=(double)t/m.iterations,tf=Math.exp(phase-1),d=Math.exp(1-phase)-phase;
            // Physical-property guidance object: scalar-best for the weighted-sum variants, otherwise a
            // random nondominated member of the current population (the full-method behaviour).
            int best;
            if(weightedSum){
                best=0;double bf=weightedFitness(cur[0].f);
                for(int i=1;i<p;i++){double fi=weightedFitness(cur[i].f);if(fi<bf){bf=fi;best=i;}}
            }else{
                List<Integer> nondominated=new ArrayList<>();
                for(int i=0;i<p;i++){boolean dominated=false;for(int j=0;j<p;j++)if(dominates(cur[j].f,cur[i].f)){dominated=true;break;}if(!dominated)nondominated.add(i);}
                best=nondominated.get(rng.nextInt(nondominated.size()));
            }
            double[] raw=new double[p];
            for(int i=0;i<p;i++){
                density[i]+=rng.nextDouble()*(density[best]-density[i]);volume[i]+=rng.nextDouble()*(volume[best]-volume[i]);
                int source=tf<=0.5?rng.nextInt(p):best;
                raw[i]=(density[source]+volume[source]*acc[source])/Math.max(1e-12,density[i]*volume[i]);
            }
            double min=Arrays.stream(raw).min().orElse(0),max=Arrays.stream(raw).max().orElse(1);
            for(int i=0;i<p;i++)acc[i]=0.1+0.9*(raw[i]-min)/Math.max(1e-12,max-min);
            for(int i=0;i<p;i++){
                int[] child;
                if(indexRounding){
                    // V4: continuous AOA position update toward a guide, then round to valid VM indices.
                    // This is the encoding the full method deliberately avoids; kept only for the ablation.
                    int[] guide=(tf<=0.5?cur[rng.nextInt(p)]:cur[best]).map;
                    double step=C1*rng.nextDouble()*acc[i]*d;
                    child=new int[m.n];
                    for(int k=0;k<m.n;k++){
                        position[i][k]+=step*(guide[k]-position[i][k])*rng.nextDouble();
                        int v=(int)Math.round(position[i][k]);
                        child[k]=Math.max(0,Math.min(m.vms-1,v));
                    }
                }else if(tf<=0.5){
                    int partner=rng.nextInt(p);child=cur[i].map.clone();
                    int count=moveCount(C1*rng.nextDouble()*acc[i]*d/C2);
                    for(int c=0;c<count;c++){int k=rng.nextInt(m.n);child[k]=cur[partner].map[k];}
                }else{
                    // Exploitation guide: an archive leader for the Pareto methods; the scalar-best current
                    // object for the weighted-sum variants (which keep no guiding archive).
                    int[] base=weightedSum?cur[best].map:leader().map;child=base.clone();
                    boolean beyond=2*rng.nextDouble()-C4<=0.5;
                    int count=moveCount(C2*rng.nextDouble()*acc[i]*d/C2);
                    for(int c=0;c<count;c++){int k=rng.nextInt(m.n);child[k]=beyond?rng.nextInt(m.vms):cur[i].map[k];}
                }
                Solution candidate=evaluate(child);
                // Acceptance: scalar-fitness improvement for the weighted-sum variants, dominance otherwise.
                boolean accept=weightedSum?weightedFitness(candidate.f)<=weightedFitness(cur[i].f)
                                          :!dominates(cur[i].f,candidate.f);
                if(accept){cur[i]=candidate;if(indexRounding)for(int k=0;k<m.n;k++)position[i][k]=child[k];}
            }checkpoint(t);
        }
    }
    /**
     * Discrete multiobjective PSO. Each task has a velocity in [0,0.2] = probability of changing its VM this step,
     * v=w*v+c1*r1*[pbest differs]+c2*r2*[leader differs]; a changed task takes the personal-best or leader VM in
     * proportion to the two attraction terms. Turbulence reassigns moveCount(1-t/T) random tasks to random VMs.
     */
    void pso(){
        final double C1=1.5,C2=1.5,VMAX=0.2;int p=m.population;
        Solution[] cur=initialPopulation().toArray(new Solution[0]),personal=cur.clone();double[][] velocity=new double[p][m.n];
        for(int t=1;t<=m.iterations;t++){
            double phase=(double)t/m.iterations,w=0.9-0.5*phase;
            for(int i=0;i<p;i++){
                Solution lead=leader();int[] child=cur[i].map.clone();
                for(int k=0;k<m.n;k++){
                    double cognitive=personal[i].map[k]!=child[k]?C1*rng.nextDouble():0,social=lead.map[k]!=child[k]?C2*rng.nextDouble():0;
                    velocity[i][k]=Math.min(VMAX,w*velocity[i][k]+cognitive+social);
                    if(cognitive+social>0&&rng.nextDouble()<velocity[i][k])child[k]=rng.nextDouble()*(cognitive+social)<cognitive?personal[i].map[k]:lead.map[k];
                }
                int turbulence=moveCount(1-phase);
                for(int c=0;c<turbulence;c++)child[rng.nextInt(m.n)]=rng.nextInt(m.vms);
                Solution candidate=evaluate(child);cur[i]=candidate;
                if(dominates(candidate.f,personal[i].f)||(!dominates(personal[i].f,candidate.f)&&rng.nextBoolean()))personal[i]=candidate;
            }checkpoint(t);
        }
    }
    /**
     * Multiobjective ant system. Each ant builds a mapping in arrival order and tracks its own FCFS queues, so the
     * heuristic is dynamic: eta_kj = 1/(finish_kj - arrival_k), the task's response time if placed on VM j now.
     * Selection probability is proportional to tau_kj^alpha * eta_kj^beta with alpha=1, beta=2.
     */
    void aco(){
        double[][] pheromone=new double[m.n][m.vms];for(double[] row:pheromone)Arrays.fill(row,1);
        initialPopulation();
        double[] weight=new double[m.vms],free=new double[m.vms];
        for(int t=0;t<m.iterations;t++){
            for(int ant=0;ant<m.population;ant++){
                int[] map=new int[m.n];Arrays.fill(free,0);
                for(int k=0;k<m.n;k++){
                    double sum=0;
                    for(int j=0;j<m.vms;j++){
                        double response=Math.max(m.arrival[k],free[j])+m.length[k]/m.mips[j]-m.arrival[k];
                        // tau^ALPHA * eta^BETA with ALPHA=1, BETA=2 (written out to avoid Math.pow in the hot loop).
                        weight[j]=pheromone[k][j]/(response*response);sum+=weight[j];
                    }
                    double q=rng.nextDouble()*sum;int chosen=m.vms-1;
                    for(int j=0;j<m.vms;j++){q-=weight[j];if(q<=0){chosen=j;break;}}
                    map[k]=chosen;free[chosen]=Math.max(m.arrival[k],free[chosen])+m.length[k]/m.mips[chosen];
                }evaluate(map);
            }
            for(double[] row:pheromone)for(int j=0;j<m.vms;j++)row[j]=Math.max(0.01,row[j]*0.8);
            for(Solution s:archive)for(int k=0;k<m.n;k++)pheromone[k][s.map[k]]+=1.0/archive.size();
            checkpoint(t+1);
        }
    }
    /** Healthcare-prioritized selection (paper §3.7): fewest critical misses, then highest soft SLA compliance
     * (monitoring + analytics), then lower normalized latency, then energy, then cost. */
    public static Solution representative(List<Solution> archive){
        return Collections.min(archive,Comparator.comparingDouble((Solution s)->s.f[4]).thenComparingDouble(s->s.f[3])
            .thenComparingDouble(s->s.f[1]).thenComparingDouble(s->s.f[2]).thenComparingDouble(s->s.f[0]));
    }
}
