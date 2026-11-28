package research.healthcare;

import java.io.IOException;
import java.nio.file.*;
import java.util.*;

/**
 * Compares the analytical FCFS evaluator used during search with CloudSim on random mappings, for every reported
 * quantity: cost, mean end-to-end latency (ms), normalized latency, energy, soft SLA violation and critical misses.
 * Mapping r (r=0..count-1) assigns each task, with probability lambda_r=r/(count-1), to a VM sampled in
 * proportion to MIPS, otherwise to a uniform random VM. This spans uniform-random to speed-biased random
 * mappings so the comparison covers a wide range of loads. No deadline repair is applied.
 * Args: tasks vms seed output.csv [config] [count] [scheduler]. scheduler=precise (default; the experiment's
 * PreciseSpaceShared + PreciseDatacenter) or stock (CloudSim 8.5.7 CloudletSchedulerSpaceShared + DatacenterSimple).
 * Prints one summary line per metric.
 */
public class EvaluatorAgreement {
    public static void main(String[] args) throws IOException {
        Locale.setDefault(Locale.US);
        int n=Integer.parseInt(args[0]), vms=Integer.parseInt(args[1]); long seed=Long.parseLong(args[2]);
        Path out=Path.of(args[3]); Path config=Path.of(args.length>4?args[4]:"experiment.properties");
        int count=args.length>5?Integer.parseInt(args[5]):20;
        String scheduler=args.length>6?args[6]:"precise";
        if(!scheduler.equals("precise")&&!scheduler.equals("stock"))throw new IllegalArgumentException("scheduler must be precise or stock");
        boolean stock=scheduler.equals("stock");
        ExperimentModel m=new ExperimentModel(n,vms,seed,config);
        Random rng=new Random(seed ^ 0xA5A5A5A5L);
        double total=Arrays.stream(m.mips).sum();
        String[] names={"cost","latency_ms","norm_latency","energy_kwh","sla_violation","critical_misses"};
        int metrics=names.length;
        double[][] analytic=new double[count][], simulated=new double[count][];
        StringBuilder csv=new StringBuilder("mapping,mix");
        for(String name:names)csv.append(",analytic_").append(name).append(",sim_").append(name);
        csv.append('\n');
        for(int r=0;r<count;r++){
            double lambda=count==1?0:(double)r/(count-1);
            int[] map=new int[n];
            for(int i=0;i<n;i++){
                if(rng.nextDouble()<lambda){double q=rng.nextDouble()*total;int j=0;while(j<vms-1&&(q-=m.mips[j])>0)j++;map[i]=j;}
                else map[i]=rng.nextInt(vms);
            }
            ExperimentModel.Evaluation e=m.evaluate(map,false,0);
            HealthcareSimulation.Measurement s=stock?HealthcareSimulation.simulate(m,map,org.cloudsimplus.schedulers.cloudlet.CloudletSchedulerSpaceShared::new,false)
                               :HealthcareSimulation.simulate(m,map);
            analytic[r]=row(m,e.f(),e.finish());simulated[r]=row(m,s.objectives(),s.finish());
            csv.append(String.format("%d,%.4f",r,lambda));
            for(int k=0;k<metrics;k++)csv.append(String.format(",%.12g,%.12g",analytic[r][k],simulated[r][k]));
            csv.append('\n');
        }
        Files.writeString(out,csv);
        for(int k=0;k<metrics;k++){
            double[] a=new double[count],s=new double[count];for(int r=0;r<count;r++){a[r]=analytic[r][k];s[r]=simulated[r][k];}
            double mae=0,mare=0,maxre=0;
            for(int r=0;r<count;r++){double e=Math.abs(a[r]-s[r]);mae+=e;double re=s[r]==0?(e==0?0:Double.POSITIVE_INFINITY):e/Math.abs(s[r]);mare+=re;maxre=Math.max(maxre,re);}
            System.out.printf("AGREEMENT scheduler=%s tasks=%d rho=%.2f seed=%d mappings=%d metric=%s pearson_r=%.9f mean_abs_error=%.6g mean_rel_error=%.6g max_rel_error=%.6g sim_min=%.6g sim_max=%.6g%n",
                scheduler,n,m.utilization,seed,count,names[k],pearson(a,s),mae/count,mare/count,maxre,Arrays.stream(s).min().orElse(0),Arrays.stream(s).max().orElse(0));
        }
    }
    /** cost, mean end-to-end latency (ms), normalized latency, energy, soft SLA violation, critical misses. */
    static double[] row(ExperimentModel m,double[] f,double[] finish){return new double[]{f[0],m.latencyMs(finish)[0],f[1],f[2],f[3],f[4]};}
    static double pearson(double[] x,double[] y){
        double mx=Arrays.stream(x).average().orElse(0),my=Arrays.stream(y).average().orElse(0),sxy=0,sxx=0,syy=0;
        for(int i=0;i<x.length;i++){sxy+=(x[i]-mx)*(y[i]-my);sxx+=(x[i]-mx)*(x[i]-mx);syy+=(y[i]-my)*(y[i]-my);}
        return sxx==0||syy==0?Double.NaN:sxy/Math.sqrt(sxx*syy);
    }
}
