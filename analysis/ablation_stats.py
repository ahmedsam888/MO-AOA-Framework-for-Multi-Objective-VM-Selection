"""Post-hoc paired ablation analysis. Run: python analysis/ablation_stats.py data/ablation
Uses the existing stats.py Wilcoxon implementation; Holm covers all 48 tests.
"""
import csv, sys, statistics, hashlib
from pathlib import Path
from stats import wilcoxon, holm

METRICS=['hv','igd','sla','latency_ms','opt_runtime_s','critical_miss_rate','cost','energy_kwh']
PAIRS=[('MO_AOA_V1','MO_AOA_V3'),('MO_AOA_V2','MO_AOA'),('MO_AOA_V1','MO_AOA_V2'),('MO_AOA_V3','MO_AOA'),('MO_AOA_V4','MO_AOA'),('MO_AOA_V5','MO_AOA')]
def run(batch):
 rows=list(csv.DictReader((batch/'runs.csv').open()))
 assert len(rows)==180
 by={}
 for r in rows:
  assert int(r['tasks'])==5000 and float(r['rho'])==.85
  a=r['algorithm']; seed=int(r['seed'])
  assert seed not in by.setdefault(a,{})
  by[a][seed]=r
 assert all(set(v)==set(range(42,72)) for v in by.values())
 results=[]
 for a,b in PAIRS:
  for metric in METRICS:
   ds=[float(by[a][s][metric])-float(by[b][s][metric]) for s in range(42,72) if by[a][s][metric] and by[b][s][metric]]
   assert ds
   w,p,r=wilcoxon(ds)
   results.append(dict(comparison=a+'_vs_'+b,metric=metric,n_pairs=len(ds),n_nonzero=sum(d!=0 for d in ds),mean_diff=statistics.mean(ds),median_diff=statistics.median(ds),W=w,p_raw=p,rank_biserial=r))
 adj=holm([(str(i),r['p_raw']) for i,r in enumerate(results)])
 for i,r in enumerate(results):r['p_holm_48']=adj[str(i)]
 with (batch/'ablation-paired-stats.csv').open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(results[0]));w.writeheader();w.writerows(results)
 desc=[]
 for a,rs in by.items():
  for m in METRICS:
   vals=[float(r[m]) for r in rs.values() if r[m]]
   desc.append(dict(algorithm=a,metric=m,n=len(vals),mean=statistics.mean(vals),sd=statistics.stdev(vals),median=statistics.median(vals),minimum=min(vals),maximum=max(vals)))
 with (batch/'ablation-descriptive.csv').open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(desc[0]));w.writeheader();w.writerows(desc)
 (batch/'ablation-analysis-provenance.txt').write_text('Input runs.csv SHA256: '+hashlib.sha256((batch/'runs.csv').read_bytes()).hexdigest()+'\nPost-hoc analysis; no new optimizer runs. Two-sided paired Wilcoxon, zero differences dropped, average ranks for ties, exact sign enumeration for <=18 nonzero pairs; tie/continuity-corrected normal approximation otherwise. Global Holm family: 6 contrasts x 8 metrics = 48 tests. Missing metrics omitted pairwise. Sign of effect and differences: first algorithm minus second. All-zero differences: p=1, effect=0 (no evidence of difference, not equivalence).\n',encoding='utf-8')
 for r in results:
  if r['metric'] in ['hv','igd','critical_miss_rate','latency_ms']:
   print(r['comparison'],r['metric'],r['n_pairs'],'p=',format(r['p_holm_48'],'.4g'),'r=',round(r['rank_biserial'],3))
 return results,desc
if __name__=='__main__':run(Path(sys.argv[1]))
