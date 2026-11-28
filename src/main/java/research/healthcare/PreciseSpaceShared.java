package research.healthcare;

import org.cloudsimplus.cloudlets.CloudletExecution;
import org.cloudsimplus.schedulers.cloudlet.CloudletSchedulerSpaceShared;
import java.util.IdentityHashMap;
import java.util.Map;

/** Preserve fractional MI lost by the 8.5.7 scheduler at sub-millisecond updates.
 * Restricted to this experiment's CPU-bound, fully provisioned, no-transfer tasks.
 */
public class PreciseSpaceShared extends CloudletSchedulerSpaceShared {
    private final Map<CloudletExecution,Double> remainder=new IdentityHashMap<>();
    @Override protected double updateCloudletProcessing(CloudletExecution execution,double now){
        double amount=(long)getAllocatedMipsForCloudlet(execution,now)*execution.processingTimeSpan(now);
        super.updateCloudletProcessing(execution,now);
        double accumulated=remainder.getOrDefault(execution,0.0)+amount-Math.floor(amount);
        long carry=(long)Math.floor(accumulated+1e-9);
        if(carry>0)execution.updateProcessing(carry);
        remainder.put(execution,Math.max(0,accumulated-carry));
        if(execution.getCloudlet().isFinished())remainder.remove(execution);
        return cloudletEstimatedFinishTime(execution,now);
    }
    @Override protected double cloudletEstimatedFinishTime(CloudletExecution execution,double now){
        double mips=getAllocatedMipsForCloudlet(execution,now);
        if(mips<=0)return super.cloudletEstimatedFinishTime(execution,now);
        double remaining=execution.getRemainingCloudletLength()-remainder.getOrDefault(execution,0.0);
        return Math.max(remaining/mips,getVm().getSimulation().getMinTimeBetweenEvents());
    }
}
