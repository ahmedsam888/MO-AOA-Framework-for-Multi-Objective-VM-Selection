package research.healthcare;

import org.cloudsimplus.power.models.PowerModelHostSimple;
import java.io.*;
import java.nio.file.*;
import java.util.*;

/**
 * Clinical workload, objective definitions, analytic FCFS evaluator, deadline repair and per-VM power model.
 *
 * Workload (Sec. 4.2): three task classes with their own lengths, end-to-end deadlines and arrival processes.
 * The total rate follows from a target utilization: lambda = rho * C / E[L], C = total fleet MIPS,
 * E[L] = sum_c share_c * (Lmin_c + Lmax_c)/2. A shared 2-state chain (normal/burst, exponential dwells, start state
 * drawn from the stationary distribution) modulates the rates; in a burst the rate is factor x the normal rate, and
 * each class keeps its mean rate share_c * lambda.
 *  - burst_scope=all (surge): alarms and analytics are modulated Poisson processes; monitoring streams sample every
 *    T in the normal state and every T/factor in a burst, S = round(share_mon * lambda * T / (pi_N + factor*pi_B)).
 *  - burst_scope=alarms (steady control): only alarms are modulated; analytics are Poisson; S = round(share_mon * lambda * T).
 * Monitoring jitter is uniform +/- jitter x the current period, random phase per stream. All streams are generated
 * up to a horizon, merged, and the first n tasks by generation time are kept.
 *
 * Network: each task gets an uplink delay U[delay_min, delay_max] independent of the VM. It reaches the cloud at
 * arrival = gen + delay; tasks are indexed in cloud-arrival order (the FCFS order). Response time = finish - gen,
 * so the delay shifts response times; deadlines are end-to-end, deadline = gen + relative deadline.
 */
public class ExperimentModel {
    public static final int ALARM=0, MONITORING=1, ANALYTICS=2;
    public static final String[] CLASS_NAMES={"alarm","monitoring","analytics"};
    public final Properties config = new Properties();
    public final int n, vms, population, iterations, capacity, hvLogEvery;
    public final long seed;
    public final long[] length;
    public final int[] cls;
    /** gen: creation at the device; arrival: at the cloud (gen + network delay); deadline: absolute end-to-end. */
    public final double[] gen, arrival, deadline, mips, price, idle, peak;
    public final double minEvent, moveFraction, repairFraction, utilization, lambda, capacityMips, meanLength;
    public final int monitoringStreams;
    /** burst_scope=all: one modulating chain drives every class (surge); alarms: only alarms burst (steady control). */
    public final String burstScope;
    public final double burstFactor, burstShare;
    public final List<String> initHeuristics;
    /** One CloudSim linear power model per VM: P(u)=P_idle+(P_max-P_idle)*u. */
    public final PowerModelHostSimple[] power;

    public ExperimentModel(int n, int vms, long seed, Path path) throws IOException {
        if(n < 1 || vms < 1 || vms > 100) throw new IllegalArgumentException("Positive tasks and 1–100 VMs required");
        this.n=n; this.vms=vms; this.seed=seed;
        try(var in=Files.newInputStream(path)){config.load(in);}
        population=integer("population"); iterations=integer("iterations"); capacity=integer("archive_capacity");
        minEvent=number("min_event_seconds"); moveFraction=number("move_fraction"); repairFraction=number("repair_fraction");
        hvLogEvery=integer("hv_log_every");
        String heuristics=config.getProperty("init_heuristics","RR,SWRR,EFT").replace(" ","");
        initHeuristics=heuristics.isEmpty()?List.of():List.of(heuristics.split(","));
        for(String h:initHeuristics)if(!Set.of("RR","SWRR","EFT").contains(h))throw new IllegalArgumentException("init_heuristics: unknown "+h);
        if(new HashSet<>(initHeuristics).size()!=initHeuristics.size()||initHeuristics.size()>population)throw new IllegalArgumentException("init_heuristics: duplicates or more than population");
        if(population<4 || iterations<1 || capacity<1 || minEvent<=0 || moveFraction<=0 || moveFraction>1 || repairFraction<0 || repairFraction>1 || hvLogEvery<1) throw new IllegalArgumentException("Invalid optimizer/time settings");
        for(String a:List.of("MO_AOA","PSO"))if(moveFraction(a)<=0||moveFraction(a)>1)throw new IllegalArgumentException("move_fraction."+a);
        mips=expand("vm_mips"); price=expand("vm_price_hour"); idle=expand("vm_idle_watts"); peak=expand("vm_max_watts");
        for(int j=0;j<vms;j++) if(mips[j]<=0 || price[j]<0 || idle[j]<0 || peak[j]<idle[j]) throw new IllegalArgumentException("Invalid VM model");
        power=new PowerModelHostSimple[vms];
        for(int j=0;j<vms;j++) power[j]=new PowerModelHostSimple(peak[j], idle[j]);

        double[] share=list("class_share"), lmin=list("class_length_min_mi"), lmax=list("class_length_max_mi");
        double[] dmin=list("class_deadline_min_ms"), dmax=list("class_deadline_max_ms");
        for(double[] a:List.of(share,lmin,lmax,dmin,dmax))if(a.length!=3)throw new IllegalArgumentException("class_* lists need 3 values: alarm,monitoring,analytics");
        if(Math.abs(Arrays.stream(share).sum()-1)>1e-9)throw new IllegalArgumentException("class_share must sum to 1");
        for(int c=0;c<3;c++)if(share[c]<0||lmin[c]<1||lmax[c]<lmin[c]||lmin[c]!=Math.rint(lmin[c])||lmax[c]!=Math.rint(lmax[c])||dmin[c]<=0||dmax[c]<dmin[c])throw new IllegalArgumentException("Invalid class "+CLASS_NAMES[c]);
        utilization=number("utilization");
        burstScope=required("burst_scope");
        if(!burstScope.equals("all")&&!burstScope.equals("alarms"))throw new IllegalArgumentException("burst_scope must be all or alarms");
        burstFactor=number("burst_factor");
        double dwellN=number("burst_dwell_normal_s"), dwellB=number("burst_dwell_burst_s");
        double period=number("monitoring_period_s"), jitter=number("monitoring_jitter");
        double delayMin=number("network_delay_min_ms"), delayMax=number("network_delay_max_ms");
        if(utilization<=0||burstFactor<1||dwellN<=0||dwellB<=0||period<=0||jitter<0||jitter>=0.5||delayMin<0||delayMax<delayMin)throw new IllegalArgumentException("Invalid workload process settings");
        capacityMips=Arrays.stream(mips).sum();
        double el=0;for(int c=0;c<3;c++)el+=share[c]*(lmin[c]+lmax[c])/2;meanLength=el;
        lambda=utilization*capacityMips/meanLength;
        burstShare=dwellB/(dwellN+dwellB);
        // Rate multiplier in the normal state that keeps every modulated class at its mean rate.
        double normalScale=1/((1-burstShare)+burstFactor*burstShare);
        boolean surge=burstScope.equals("all");
        // Monitoring: period T in the normal state, T/factor in a burst (surge only); stream count keeps the mean rate.
        monitoringStreams=(int)Math.round(share[MONITORING]*lambda*period*(surge?normalScale:1));

        // Generate the streams up to a horizon long enough for n tasks; extend deterministically if short.
        List<double[]> events;double horizon=Math.max(10,1.5*n/lambda+5);
        while(true){
            events=new ArrayList<>();
            double[][] states=states(dwellN,dwellB,horizon);
            modulated(events,ALARM,share[ALARM]*lambda,states,0xA1A2A3A4L,true);
            modulated(events,ANALYTICS,share[ANALYTICS]*lambda,states,0xC1C2C3C4L,surge);
            monitoring(events,monitoringStreams,period,surge?burstFactor:1,jitter,states,horizon);
            if(events.size()>=n)break;
            horizon*=2;
        }
        events.sort(Comparator.<double[]>comparingDouble(e->e[0]).thenComparingDouble(e->e[1]));
        double[] g=new double[n],d=new double[n],dl=new double[n];long[] len=new long[n];int[] c=new int[n];
        Random lengths=new Random(seed^0x5DEECE66DL), deadlines=new Random(seed^0xC0FFEE), delays=new Random(seed^0xD15EA5EL);
        for(int i=0;i<n;i++){ // generation order
            g[i]=events.get(i)[0];c[i]=(int)events.get(i)[1];
            len[i]=lengths.nextLong((long)lmin[c[i]],(long)lmax[c[i]]+1);
            dl[i]=(dmin[c[i]]+deadlines.nextDouble()*(dmax[c[i]]-dmin[c[i]]))/1000;
            d[i]=(delayMin+delays.nextDouble()*(delayMax-delayMin))/1000;
        }
        Integer[] order=new Integer[n];for(int i=0;i<n;i++)order[i]=i;
        Arrays.sort(order,Comparator.<Integer>comparingDouble(i->g[i]+d[i]).thenComparingDouble(i->g[i]));
        length=new long[n];cls=new int[n];gen=new double[n];arrival=new double[n];deadline=new double[n];
        for(int k=0;k<n;k++){int i=order[k];length[k]=len[i];cls[k]=c[i];gen[k]=g[i];arrival[k]=g[i]+d[i];deadline[k]=g[i]+dl[i];}
    }

    static double exponential(Random r,double mean){return -mean*Math.log1p(-r.nextDouble());}
    /** Shared 2-state modulating chain: rows {start, end, 1 if burst}; exponential dwells, start state ~ stationary. */
    double[][] states(double dwellN,double dwellB,double horizon){
        Random r=new Random(seed^0xE1E2E3E4L);List<double[]> out=new ArrayList<>();
        boolean inBurst=r.nextDouble()<dwellB/(dwellN+dwellB);double t=0;
        while(t<horizon){double end=Math.min(horizon,t+exponential(r,inBurst?dwellB:dwellN));out.add(new double[]{t,end,inBurst?1:0});t=end;inBurst=!inBurst;}
        return out.toArray(new double[0][]);
    }
    /** Poisson arrivals whose rate is factor x the normal rate during burst states; mean rate = `rate` when the
     * states follow the stationary chain (a single non-burst state gives a plain Poisson process). */
    void modulated(List<double[]> out,int cls,double rate,double[][] states,long salt,boolean modulate){
        if(rate<=0)return;
        Random r=new Random(seed^salt);
        if(!modulate)states=new double[][]{{0,states[states.length-1][1],0}};
        double scale=modulate?1/((1-burstShare)+burstFactor*burstShare):1;
        for(double[] s:states){
            double stateRate=rate*scale*(s[2]==1?burstFactor:1),t=s[0];
            while((t+=exponential(r,1/stateRate))<s[1])out.add(new double[]{t,cls});
        }
    }
    /** Periodic streams as a time change of a strictly periodic process: "operational time" advances at speed 1 in
     * the normal state and `factor` in a burst, and a stream samples whenever its operational time reaches
     * phase + k*period. The sampling period is therefore `period` (normal) or period/factor (burst), switching exactly
     * at state changes. Uniform jitter of +/- jitter x the current period. factor 1 = plain periodic streams. */
    void monitoring(List<double[]> out,int streams,double period,double factor,double jitter,double[][] states,double horizon){
        Random r=new Random(seed^0xB1B2B3B4L);
        for(int s=0;s<streams;s++){
            double next=r.nextDouble()*period,op=0;
            for(double[] state:states){
                double speed=state[2]==1?factor:1,end=op+(state[1]-state[0])*speed;
                for(;next<end;next+=period){
                    double t=state[0]+(next-op)/speed+(2*r.nextDouble()-1)*jitter*period/speed;
                    if(t>=0&&t<horizon)out.add(new double[]{t,MONITORING});
                }
                op=end;
            }
        }
    }

    int integer(String key){return Integer.parseInt(required(key));}
    String required(String key){String v=config.getProperty(key);if(v==null)throw new IllegalArgumentException("Missing setting "+key);return v.trim();}
    /** phi for one algorithm: move_fraction.<ALG> if set, otherwise move_fraction. */
    public double moveFraction(String algorithm){String v=config.getProperty("move_fraction."+algorithm);return v==null?moveFraction:Double.parseDouble(v.trim());}
    double number(String key){double x=Double.parseDouble(required(key)); if(!Double.isFinite(x))throw new IllegalArgumentException(key); return x;}
    double[] list(String key){return Arrays.stream(required(key).split(",")).mapToDouble(s->Double.parseDouble(s.trim())).toArray();}
    double[] expand(String key){
        double[] types=list(key);
        double[] values=new double[vms]; for(int j=0;j<vms;j++){values[j]=types[j%types.length]; if(!Double.isFinite(values[j]))throw new IllegalArgumentException(key);} return values;
    }
    public double relativeDeadline(int i){return deadline[i]-gen[i];}
    public int count(int c){int k=0;for(int x:cls)if(x==c)k++;return k;}

    /** Energy of VM j in kWh over its lease [0, lease]: per-class CloudSim power model at u=1 while busy, u=0 while idle.
     * A VM that receives no task is never provisioned (lease 0, energy 0). */
    public double vmEnergy(int j, double lease, double busy){
        double joules=power[j].getPower(1.0)*busy+power[j].getPower(0.0)*(lease-busy);
        return joules/3_600_000;
    }
    public double energy(double[] lease, double[] busy){
        double kwh=0; for(int j=0;j<vms;j++)kwh+=vmEnergy(j,lease[j],busy[j]);
        return kwh;
    }
    /** USD for VM j: per-class hourly price, per-second billing without rounding, over its lease. */
    public double vmCost(int j, double lease){return price[j]*lease/3600;}
    public double cost(double[] lease){double c=0; for(int j=0;j<vms;j++)c+=vmCost(j,lease[j]); return c;}

    /** Number of minimized objectives; f[OBJECTIVES] holds the critical-miss count (constraint, priority over all objectives). */
    public static final int OBJECTIVES=4;
    /** {cost USD, mean normalized latency, energy kWh, soft SLA violation fraction, critical misses}. The four
     * objectives are rounded to 12 significant digits (the exported precision) so last-bit noise cannot create
     * spurious nondominated mappings. */
    public static double[] objectives(double cost, double normLatency, double energyKwh, double softMiss, int criticalMisses){
        double[] f={cost,normLatency,energyKwh,softMiss,criticalMisses};
        for(int k=0;k<OBJECTIVES;k++)f[k]=new java.math.BigDecimal(f[k]).round(new java.math.MathContext(12)).doubleValue();
        return f;
    }
    /** Objectives from per-task finish times and per-VM busy/lease totals (shared by the analytic evaluator and CloudSim). */
    public double[] objectives(double[] finish,double[] lease,double[] busy){
        double norm=0;int soft=0,softTasks=0,critical=0;
        for(int i=0;i<n;i++){
            norm+=(finish[i]-gen[i])/relativeDeadline(i);
            boolean miss=finish[i]>deadline[i];
            if(cls[i]==ALARM){if(miss)critical++;}else{softTasks++;if(miss)soft++;}
        }
        return objectives(cost(lease),norm/n,energy(lease,busy),softTasks==0?0:(double)soft/softTasks,critical);
    }
    /** Mean end-to-end latency in ms over all tasks (index 0) and per class (1..3); NaN for an empty class. */
    public double[] latencyMs(double[] finish){
        double[] sum=new double[4];int[] k=new int[4];
        for(int i=0;i<n;i++){double ms=(finish[i]-gen[i])*1000;sum[0]+=ms;k[0]++;sum[cls[i]+1]+=ms;k[cls[i]+1]++;}
        double[] out=new double[4];for(int c=0;c<4;c++)out[c]=k[c]==0?Double.NaN:sum[c]/k[c];return out;
    }

    public record Evaluation(double[] f, int repairs, int alarmRepairs, double[] finish){}
    public double[] evaluate(int[] mapping){return evaluate(mapping,false,0).f();}
    /**
     * Analytical FCFS evaluation in cloud-arrival order (task index order). Each used VM is leased from t=0 until its
     * last task finishes. Deadline repair (repair=true): a task that would miss its end-to-end deadline on its
     * assigned VM is moved, in place, to the VM giving its earliest finish if that is strictly earlier. Late alarms
     * are always repaired; other classes at most `cap` times. Repair is applied in the same pass, so later tasks
     * see the repaired queues.
     */
    public Evaluation evaluate(int[] mapping, boolean repair, int cap){
        if(mapping.length!=n)throw new IllegalArgumentException("Mapping length");
        double[] free=new double[vms], busy=new double[vms], finishes=new double[n]; int repairs=0, alarmRepairs=0;
        for(int i=0;i<n;i++){
            int j=mapping[i]; if(j<0 || j>=vms)throw new IllegalArgumentException("VM index");
            double finish=Math.max(arrival[i],free[j])+length[i]/mips[j];
            boolean alarm=cls[i]==ALARM;
            if(repair && finish>deadline[i] && (alarm || repairs<cap)){
                int best=j; double bestFinish=finish;
                for(int v=0;v<vms;v++){double f=Math.max(arrival[i],free[v])+length[i]/mips[v]; if(f<bestFinish){bestFinish=f;best=v;}}
                if(best!=j){mapping[i]=j=best; finish=bestFinish; if(alarm)alarmRepairs++; else repairs++;}
            }
            free[j]=finish; busy[j]+=length[i]/mips[j]; finishes[i]=finish;
        }
        return new Evaluation(objectives(finishes,free,busy),repairs,alarmRepairs,finishes);
    }
    public void saveWorkload(Path file) throws IOException {
        try(var out=Files.newBufferedWriter(file)){
            out.write("task_id,class,length_mi,gen_s,delay_s,arrival_s,deadline_s\n");
            for(int i=0;i<n;i++)out.write(String.format(Locale.US,"%d,%s,%d,%.12f,%.12f,%.12f,%.12f%n",i,CLASS_NAMES[cls[i]],length[i],gen[i],arrival[i]-gen[i],arrival[i],deadline[i]));
        }
    }
}
