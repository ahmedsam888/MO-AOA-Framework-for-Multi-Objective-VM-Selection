package research.healthcare;

import java.nio.file.*;
import java.util.*;

/** Numerical checks, executed explicitly before generating experimental data. */
public class ValidationChecks {
    static void near(double expected,double actual,double tolerance,String label){
        if(Math.abs(expected-actual)>tolerance)throw new AssertionError(label+": expected "+expected+", got "+actual);
    }
    static void check(boolean condition,String label){if(!condition)throw new AssertionError(label);}
    /** Overwrite a model's tasks with hand-set values (gen = arrival unless a delay is given). */
    static void set(ExperimentModel m,int i,int cls,long length,double gen,double arrival,double deadline){
        m.cls[i]=cls;m.length[i]=length;m.gen[i]=gen;m.arrival[i]=arrival;m.deadline[i]=deadline;
    }
    static Path variant(String... replacements)throws Exception{
        String text=Files.readString(Path.of("experiment.properties"));
        for(int k=0;k<replacements.length;k+=2)text=text.replaceAll("(?m)^"+replacements[k]+"=.*$",replacements[k]+"="+replacements[k+1]);
        Path p=Files.createTempFile("validation",".properties");Files.writeString(p,text);p.toFile().deleteOnExit();return p;
    }
    public static void main(String[] args)throws Exception{
        Path config=Path.of("experiment.properties");
        int M=ExperimentModel.MONITORING,A=ExperimentModel.ALARM;

        // 1. Known FCFS timing on one 1,000-MIPS VM: 100 MI = 0.1 s; the second task queues behind the first.
        ExperimentModel m=new ExperimentModel(2,1,42,config);
        set(m,0,M,100,.01,.01,.12);set(m,1,M,100,.011,.011,.15);
        double[] expected=m.evaluate(new int[]{0,0});
        HealthcareSimulation.Measurement measured=HealthcareSimulation.simulate(m,new int[]{0,0});
        near(.11,measured.finish()[0],.00002,"first finish");near(.21,measured.finish()[1],.00002,"queued finish");
        near(.2,measured.busy()[0],.00002,"busy seconds");near(.5,measured.objectives()[3],0,"soft deadline miss fraction");
        near((10*.21+20*.2)/3_600_000,measured.objectives()[2],1e-9,"integrated power");
        near(((.11-.01)/(.12-.01)+(.21-.011)/(.15-.011))/2,measured.objectives()[1],1e-4,"normalized latency");
        for(int k=0;k<5;k++)near(expected[k],measured.objectives()[k],k==1?1e-3:1e-7,"analytical vs simulated objective "+k);

        // 2. Network delay: created at 0, reaches the cloud at 0.08 s, 0.1 s service -> 180 ms end-to-end, 0.9 of a 200 ms deadline.
        ExperimentModel d=new ExperimentModel(1,1,42,config);set(d,0,M,100,0,.08,.2);
        HealthcareSimulation.Measurement delayed=HealthcareSimulation.simulate(d,new int[]{0});
        near(180,d.latencyMs(delayed.finish())[0],.02,"end-to-end latency includes the network delay");
        near(.9,delayed.objectives()[1],1e-4,"normalized latency with delay");
        check(delayed.start()[0]>=.08-1e-9,"task cannot start before it reaches the cloud");

        // 3. Deadline repair. Three tasks queue on slow VM 0 (VM 1: 2,000 MIPS); tasks 1 and 2 would miss.
        ExperimentModel r=new ExperimentModel(3,2,42,config);
        double[] at={.01,.011,.012},dl={.12,.15,.15};
        for(int i=0;i<3;i++)set(r,i,M,100,at[i],at[i],dl[i]);
        int[] repaired={0,0,0};ExperimentModel.Evaluation ev=r.evaluate(repaired,true,1);
        check(ev.repairs()==1&&ev.alarmRepairs()==0&&Arrays.equals(repaired,new int[]{0,1,0}),"Repair cap/target: "+Arrays.toString(repaired));
        near(1.0/3,ev.f()[3],1e-12,"soft misses after one capped repair");
        check(Arrays.equals(ev.f(),r.evaluate(repaired)),"Repaired mapping must re-evaluate identically");
        int[] unchanged={0,0,0};check(r.evaluate(unchanged,false,5).repairs()==0&&Arrays.equals(unchanged,new int[]{0,0,0}),"Repair disabled");
        // Same tasks as alarms: late alarms are always repaired, even with cap 0.
        for(int i=0;i<3;i++)r.cls[i]=A;
        int[] alarmMap={0,0,0};ExperimentModel.Evaluation ea=r.evaluate(alarmMap,true,0);
        check(ea.alarmRepairs()==2&&ea.repairs()==0&&ea.f()[4]==0,"Alarm repair outside the cap: "+Arrays.toString(alarmMap)+" "+Arrays.toString(ea.f()));
        check(r.evaluate(new int[]{0,0,0})[4]==2,"Two critical misses without repair");
        for(int i=0;i<3;i++)r.cls[i]=M;
        check(Optimizers.earliestFinish(r)[1]==1,"EFT choice");
        int[] w=Optimizers.weightedRoundRobin(new ExperimentModel(30,3,42,config));int[] counts=new int[3];for(int j:w)counts[j]++;
        // Weights 1:2:4 give 4 full cycles (4,8,16) plus the first two picks of a cycle (VM 2, then VM 1).
        check(Arrays.equals(counts,new int[]{4,9,17}),"Weighted RR shares: "+Arrays.toString(counts));

        // 4. Constrained dominance and the selection rule.
        check(Optimizers.dominates(new double[]{9,9,9,1,0},new double[]{1,1,1,0,1}),"Fewer critical misses always wins");
        check(!Optimizers.dominates(new double[]{1,1,1,0,1},new double[]{9,9,9,1,0}),"More critical misses never dominates");
        check(Optimizers.dominates(new double[]{1,1,1,0,2},new double[]{1,2,1,0,2})&&!Optimizers.dominates(new double[]{1,2,0,0,2},new double[]{2,1,1,0,2}),"Pareto dominance at equal misses");
        List<Optimizers.Solution> archive=new ArrayList<>();int[] dummy={0};
        for(double[] f:new double[][]{{1,1,1,0,1},{1,1,1,.1,0},{1,2,1,.05,0},{2,1,1,.05,0}})archive.add(new Optimizers.Solution(dummy,f));
        check(Optimizers.representative(archive).f[0]==2,"Selection: fewest critical misses, then soft SLA, then latency");

        // 5. Workload generator at the configured utilization.
        ExperimentModel big=new ExperimentModel(20000,100,7,config),again=new ExperimentModel(20000,100,7,config);
        check(Arrays.equals(big.arrival,again.arrival)&&Arrays.equals(big.cls,again.cls)&&Arrays.equals(big.length,again.length),"Workload reproducible per seed");
        near(232000,big.capacityMips,0,"fleet capacity");near(1731,big.meanLength,1e-9,"E[L]");
        double[] share={0.10,0.60,0.30},lmin={20,50,1000},lmax={100,200,10000},dmin={.2,.5,5},dmax={.3,.5,30};
        double span=Arrays.stream(big.gen).max().orElseThrow()-Arrays.stream(big.gen).min().orElseThrow();
        near(big.lambda,big.n/span,0.1*big.lambda,"realized total rate");
        for(int c=0;c<3;c++)near(share[c],(double)big.count(c)/big.n,c==A?0.03:0.02,"class share "+ExperimentModel.CLASS_NAMES[c]);
        for(int i=0;i<big.n;i++){
            int c=big.cls[i];double delay=big.arrival[i]-big.gen[i],rel=big.relativeDeadline(i);
            check(big.length[i]>=lmin[c]&&big.length[i]<=lmax[c],"length bounds");
            check(rel>=dmin[c]-1e-12&&rel<=dmax[c]+1e-12,"deadline bounds");
            check(delay>=.06-1e-12&&delay<=.1+1e-12,"network delay bounds");
            check(i==0||big.arrival[i]>=big.arrival[i-1],"tasks indexed in cloud-arrival order");
        }
        // Modulated classes keep their mean rate (single-class workloads, long horizons). Burst modulation makes
        // counts over-dispersed, so average three seeds of several thousand seconds each.
        for(String scope:new String[]{"all","alarms"}){
            for(String[] single:new String[][]{{"1,0,0","alarm"},{"0,0,1","analytics"},{"0,1,0","monitoring"}}){
                Path p=variant("class_share",single[0],"utilization","0.01","burst_scope",scope);double rateSum=0,target=0;int streams=0;
                for(long s=11;s<14;s++){ExperimentModel x=new ExperimentModel(single[1].equals("monitoring")?60000:300000,100,s,p);
                    rateSum+=x.n/Arrays.stream(x.gen).max().orElseThrow();target=x.lambda;streams=x.monitoringStreams;}
                // Monitoring realizes S/T x (pi_N + factor*pi_B) in surge mode, S/T otherwise; S is rounded, so allow its rounding.
                double tolerance=0.04*target+(single[1].equals("monitoring")?0.5*(scope.equals("all")?11.0/7:1):0);
                near(target,rateSum/3,tolerance,"mean rate, "+single[1]+", burst_scope="+scope);
                if(single[1].equals("monitoring"))check(streams==(int)Math.round(target*(scope.equals("all")?7.0/11:1)),"monitoring stream count, burst_scope="+scope);
            }
        }
        // Surge: bursts raise the instantaneous load of every class by the same factor.
        ExperimentModel surge=new ExperimentModel(20000,100,7,config);
        check(surge.burstScope.equals("all")&&surge.burstFactor==5,"configured surge workload");

        // 6. Fractional MI under dense arrivals (analytic vs CloudSim on a real workload).
        ExperimentModel random=new ExperimentModel(300,10,43,config);int[] map=new int[random.n];for(int i=0;i<map.length;i++)map[i]=i%random.vms;
        ExperimentModel.Evaluation predicted=random.evaluate(map,false,0);HealthcareSimulation.Measurement actual=HealthcareSimulation.simulate(random,map);
        near(random.latencyMs(predicted.finish())[0],random.latencyMs(actual.finish())[0],.2,"fractional MI under dense arrivals");
        near(predicted.f()[1],actual.objectives()[1],1e-3*Math.abs(actual.objectives()[1]),"normalized latency, analytic vs CloudSim");

        // 7. Optimizers: bounds, budgets, reproducibility, constrained-nondominated archives.
        ExperimentModel small=new ExperimentModel(20,10,44,config);
        for(String name:Optimizers.NAMES){
            Optimizers.Result a=Optimizers.run(name,small),b=Optimizers.run(name,small);
            check(!a.archive().isEmpty()&&a.archive().size()<=small.capacity,"Archive bounds");
            check(a.evaluations()==(name.equals("ROUND_ROBIN")?1:small.population*(small.iterations+1)),"Evaluation budget");
            check(a.archive().size()==b.archive().size(),"Seed reproducibility");
            check(a.archive().stream().mapToDouble(s->s.f[4]).distinct().count()==1,"Archive members share the minimum critical-miss count");
            for(int i=0;i<a.archive().size();i++){
                check(Arrays.equals(a.archive().get(i).map,b.archive().get(i).map),"Mapping reproducibility");
                for(int j:a.archive().get(i).map)check(j>=0&&j<small.vms,"Invalid mapping");
                for(var s:a.archive())check(!Optimizers.dominates(s.f,a.archive().get(i).f),"Dominated archive member");
            }
        }
        System.out.println("PASS: known timing, network delay, queued execution, deadlines, energy units, normalized latency, deadline and alarm repair, constrained dominance, selection rule, seeding heuristics, clinical workload generator (rates, shares, MMPP, periodic streams, bounds), dense-arrival precision, mapping bounds, Pareto archives, equal search budgets, deterministic seeds.");
    }
}
