package research.healthcare;

import org.cloudsimplus.core.CloudSimPlus;
import org.cloudsimplus.brokers.DatacenterBrokerSimple;
import org.cloudsimplus.cloudlets.*;
import org.cloudsimplus.datacenters.DatacenterSimple;
import org.cloudsimplus.hosts.*;
import org.cloudsimplus.resources.*;
import org.cloudsimplus.schedulers.cloudlet.CloudletSchedulerSpaceShared;
import org.cloudsimplus.utilizationmodels.UtilizationModelFull;
import org.cloudsimplus.vms.*;
import java.io.*;
import java.nio.file.*;
import java.util.*;
import java.util.zip.GZIPOutputStream;

public class HealthcareSimulation {
    public record Measurement(double[] objectives,double[] start,double[] finish,double[] busy,double[] lease,double horizon){}
    public static Measurement simulate(ExperimentModel m,int[] mapping){return simulate(m,mapping,PreciseSpaceShared::new,true);}
    /** scheduler/preciseDatacenter allow comparing against stock CloudSim schedulers; experiments use the defaults above. */
    public static Measurement simulate(ExperimentModel m,int[] mapping,java.util.function.Supplier<org.cloudsimplus.schedulers.cloudlet.CloudletScheduler> scheduler,boolean preciseDatacenter){
        CloudSimPlus simulation=new CloudSimPlus(m.minEvent);
        List<Host> hosts=new ArrayList<>();
        double maxMips=Arrays.stream(m.mips).max().orElseThrow();
        for(int h=0;h<(m.vms+7)/8;h++){
            List<Pe> cores=new ArrayList<>();for(int p=0;p<8;p++)cores.add(new PeSimple(maxMips));
            hosts.add(new HostSimple(65536,100000,1000000,cores));
        }
        if(preciseDatacenter)new PreciseDatacenter(simulation,hosts);else new DatacenterSimple(simulation,hosts);
        DatacenterBrokerSimple broker=new DatacenterBrokerSimple(simulation);
        final long[] events={0};
        simulation.addOnEventProcessingListener(event->{if(++events[0]>Math.max(1_000_000L,1000L*m.n))throw new IllegalStateException("Event limit at time "+simulation.clock()+" completed="+broker.getCloudletFinishedList().size());});
        List<Vm> vms=new ArrayList<>();
        for(int j=0;j<m.vms;j++)vms.add(new VmSimple(j,m.mips[j],1).setRam(2048L<<(j%3)).setBw(1000).setSize(10000).setCloudletScheduler(scheduler.get()));
        // Default policy keeps VMs until broker shutdown, including future submissions.
        broker.submitVmList(vms);
        List<Cloudlet> tasks=new ArrayList<>();
        for(int i=0;i<m.n;i++){
            if(mapping[i]<0||mapping[i]>=m.vms)throw new IllegalArgumentException("Invalid VM mapping");
            Cloudlet c=new CloudletSimple(i,m.length[i],1).setFileSize(1).setOutputSize(1).setUtilizationModel(new UtilizationModelFull());
            c.setSubmissionDelay(m.arrival[i]);tasks.add(c);
        }
        broker.submitCloudletList(tasks);
        for(int i=0;i<m.n;i++)if(!broker.bindCloudletToVm(tasks.get(i),vms.get(mapping[i])))throw new IllegalStateException("Binding failed");
        simulation.start();
        List<Cloudlet> finished=broker.getCloudletFinishedList();
        if(finished.size()!=m.n)throw new IllegalStateException("Incomplete workload: "+finished.size()+"/"+m.n);
        double[] start=new double[m.n],end=new double[m.n],busy=new double[m.vms],lease=new double[m.vms];boolean[] seen=new boolean[m.n];
        double horizon=0;
        for(Cloudlet c:finished){
            int i=(int)c.getId(),j=(int)c.getVm().getId();
            if(seen[i]||j!=mapping[i])throw new IllegalStateException("Duplicate/wrong mapping");seen[i]=true;
            start[i]=c.getStartTime();end[i]=c.getFinishTime();
            if(start[i]<m.arrival[i]-1e-8||end[i]<start[i])throw new IllegalStateException("Invalid timing");
            busy[j]+=end[i]-start[i];lease[j]=Math.max(lease[j],end[i]);horizon=Math.max(horizon,end[i]);
        }
        // Each used VM is leased from t=0 to its last task finish; unused VMs have lease 0.
        for(int j=0;j<m.vms;j++)if(busy[j]>lease[j]+1e-6)throw new IllegalStateException("Overlapping single-core tasks");
        return new Measurement(m.objectives(end,lease,busy),start,end,busy,lease,horizon);
    }
    /** Reporting columns shared by heuristics.csv and raw.csv. */
    static final String METRICS_HEADER="cost,latency_ms,norm_latency,energy_kwh,sla,critical_misses,critical_miss_rate,alarms,latency_ms_alarm,latency_ms_monitoring,latency_ms_analytics";
    static String metrics(ExperimentModel m,double[] f,double[] finish){
        double[] ms=m.latencyMs(finish);int alarms=m.count(ExperimentModel.ALARM);
        return String.format("%.12g,%.12g,%.12g,%.12g,%.9f,%d,%.9f,%d,%.9g,%.9g,%.9g",f[0],ms[0],f[1],f[2],100*(1-f[3]),(int)f[4],alarms==0?0:f[4]/alarms,alarms,ms[1],ms[2],ms[3]);
    }
    public static void main(String[] args)throws Exception{
        Locale.setDefault(Locale.US);
        int n=args.length>0?Integer.parseInt(args[0]):5000,vms=args.length>1?Integer.parseInt(args[1]):100;
        long seed=args.length>2?Long.parseLong(args[2]):42;
        Path out=Path.of(args.length>3?args[3]:"results");
        String algorithm=args.length>4?args[4]:"ROUND_ROBIN";
        Path config=Path.of(args.length>5?args[5]:"experiment.properties");
        ExperimentModel m=new ExperimentModel(n,vms,seed,config);Files.createDirectories(out);
        String prefix=algorithm+"-t"+n+"-v"+vms+"-s"+seed;
        Path workload=out.resolve("workload-t"+n+"-s"+seed+".csv");if(!Files.exists(workload))m.saveWorkload(workload);
        Path heuristics=out.resolve("heuristics-t"+n+"-s"+seed+".csv");
        if(!Files.exists(heuristics)){
            // CloudSim-simulated reference values for the three seeding heuristics (no repair).
            String[] names={"ROUND_ROBIN","WEIGHTED_RR","EFT"};
            int[][] maps={Optimizers.roundRobin(m),Optimizers.weightedRoundRobin(m),Optimizers.earliestFinish(m)};
            StringBuilder text=new StringBuilder("heuristic,tasks,seed,rho,"+METRICS_HEADER+"\n");
            for(int h=0;h<names.length;h++){
                Measurement r=simulate(m,maps[h]);
                text.append(String.format("%s,%d,%d,%s,%s%n",names[h],n,seed,rho(m),metrics(m,r.objectives(),r.finish())));
            }
            Files.writeString(heuristics,text);
        }
        Optimizers.Result optimized=Optimizers.run(algorithm,m);
        // The archive keeps its analytic objectives (used for HV/IGD). Only the selected mapping is run in CloudSim;
        // its simulated metrics are reported and must agree with the analytic ones.
        List<Optimizers.Solution> archive=optimized.archive();
        Optimizers.Solution selected=Optimizers.representative(archive);
        long simStarted=System.nanoTime();Measurement trace=simulate(m,selected.map);double simSeconds=(System.nanoTime()-simStarted)/1e9;
        double[] sim=trace.objectives();
        for(int k=0;k<3;k++)if(Math.abs(sim[k]-selected.f[k])>1e-3*Math.abs(sim[k]))throw new IllegalStateException("Analytic/CloudSim disagreement on objective "+k+": "+selected.f[k]+" vs "+sim[k]);
        if(Math.abs(sim[3]-selected.f[3])>0.001)throw new IllegalStateException("Analytic/CloudSim SLA disagreement: "+selected.f[3]+" vs "+sim[3]);
        int alarms=m.count(ExperimentModel.ALARM);
        if(Math.abs(sim[4]-selected.f[4])>Math.max(1,0.001*alarms))throw new IllegalStateException("Analytic/CloudSim critical-miss disagreement: "+selected.f[4]+" vs "+sim[4]);
        String objectiveHeader="cost,norm_latency,energy_kwh,sla_violation,critical_misses";
        if(!optimized.progress().isEmpty())try(var writer=Files.newBufferedWriter(out.resolve(prefix+"-progress.csv"));
                var fronts=new BufferedWriter(new OutputStreamWriter(new GZIPOutputStream(Files.newOutputStream(out.resolve(prefix+"-progress-fronts.csv.gz")))))){
            writer.write("iteration,evaluations,archive_size,mean_crowding\n");fronts.write("iteration,"+objectiveHeader+"\n");
            for(Optimizers.Checkpoint c:optimized.progress()){
                writer.write(String.format("%d,%d,%d,%.9g%n",c.iteration(),c.evaluations(),c.archiveSize(),c.meanCrowding()));
                for(double[] f:c.front())fronts.write(String.format("%d,%.12g,%.12g,%.12g,%.12g,%d%n",c.iteration(),f[0],f[1],f[2],f[3],(int)f[4]));
            }
        }
        try(var writer=Files.newBufferedWriter(out.resolve(prefix+"-archive.csv"));var maps=new BufferedWriter(new OutputStreamWriter(new GZIPOutputStream(Files.newOutputStream(out.resolve(prefix+"-mappings.csv.gz")))))){
            writer.write("candidate,"+objectiveHeader+",selected\n");maps.write("candidate,task_id,vm_id\n");
            for(int c=0;c<archive.size();c++){
                Optimizers.Solution s=archive.get(c);writer.write(String.format("%d,%.12g,%.12g,%.12g,%.12g,%d,%s%n",c,s.f[0],s.f[1],s.f[2],s.f[3],(int)s.f[4],s==selected));
                for(int i=0;i<n;i++)maps.write(c+","+i+","+s.map[i]+"\n");
            }
        }
        try(var writer=Files.newBufferedWriter(out.resolve(prefix+"-tasks.csv"))){
            writer.write("task_id,class,vm_id,length_mi,gen_s,delay_s,arrival_s,deadline_s,start_s,finish_s,latency_ms,norm_latency,deadline_met\n");
            for(int i=0;i<n;i++){double fin=trace.finish()[i];
                writer.write(String.format("%d,%s,%d,%d,%.12f,%.12f,%.12f,%.12f,%.12f,%.12f,%.9f,%.12g,%s%n",i,ExperimentModel.CLASS_NAMES[m.cls[i]],selected.map[i],m.length[i],m.gen[i],m.arrival[i]-m.gen[i],m.arrival[i],m.deadline[i],trace.start()[i],fin,(fin-m.gen[i])*1000,(fin-m.gen[i])/m.relativeDeadline(i),fin<=m.deadline[i]));}
        }
        try(var writer=Files.newBufferedWriter(out.resolve(prefix+"-vms.csv"))){
            writer.write("vm_id,mips,price_hour,idle_watts,max_watts,lease_s,busy_s,cost,energy_kwh\n");
            for(int j=0;j<vms;j++)writer.write(String.format("%d,%.9f,%.9f,%.9f,%.9f,%.12f,%.12f,%.12g,%.12g%n",j,m.mips[j],m.price[j],m.idle[j],m.peak[j],trace.lease()[j],trace.busy()[j],m.vmCost(j,trace.lease()[j]),m.vmEnergy(j,trace.lease()[j],trace.busy()[j])));
        }
        Files.writeString(out.resolve(prefix+"-raw.csv"),"algorithm,tasks,seed,rho,lambda,"+METRICS_HEADER+",opt_runtime_s,archive_size,repair_reassignments,alarm_repairs,evaluations,completed,vms,opt_cpu_s,sim_wall_s,move_fraction,analytic_cost,analytic_norm_latency,analytic_energy_kwh,analytic_sla,analytic_critical_misses\n"+
            String.format("%s,%d,%d,%s,%.9g,%s,%.9f,%d,%d,%d,%d,%d,%d,%.9f,%.9f,%s,%.12g,%.12g,%.12g,%.9f,%d%n",algorithm,n,seed,rho(m),m.lambda,metrics(m,sim,trace.finish()),optimized.wallSeconds(),archive.size(),optimized.repairs(),optimized.alarmRepairs(),optimized.evaluations(),n,vms,optimized.cpuSeconds(),simSeconds,
                algorithm.equals("MO_AOA")||algorithm.equals("PSO")?String.valueOf(m.moveFraction(algorithm)):"",selected.f[0],selected.f[1],selected.f[2],100*(1-selected.f[3]),(int)selected.f[4]));
        System.out.printf("SUCCESS %s tasks=%d rho=%s seed=%d archive=%d norm_latency=%.4f energy_kwh=%.8f soft_SLA=%.2f%% critical_misses=%d/%d optimizer_wall_s=%.3f optimizer_cpu_s=%.3f sim_s=%.3f%n",algorithm,n,rho(m),seed,archive.size(),sim[1],sim[2],100*(1-sim[3]),(int)sim[4],alarms,optimized.wallSeconds(),optimized.cpuSeconds(),simSeconds);
    }
    static String rho(ExperimentModel m){return String.format("%.2f",m.utilization);}
}
