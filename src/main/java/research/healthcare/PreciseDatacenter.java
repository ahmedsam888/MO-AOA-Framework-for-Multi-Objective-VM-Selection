package research.healthcare;

import org.cloudsimplus.core.CloudSimPlus;
import org.cloudsimplus.datacenters.DatacenterSimple;
import org.cloudsimplus.hosts.Host;
import java.util.List;

/** Remove the stock 8.5.7 datacenter's extra 10 ms update floor. */
public class PreciseDatacenter extends DatacenterSimple {
    public PreciseDatacenter(CloudSimPlus simulation,List<Host> hosts){super(simulation,hosts);}
    @Override protected double updateHostsProcessing(){
        double next=Double.MAX_VALUE;
        for(Host host:getHostList())next=Math.min(next,host.updateProcessing(getSimulation().clock()));
        return next==Double.MAX_VALUE?next:Math.max(next,getSimulation().getMinTimeBetweenEvents());
    }
}
