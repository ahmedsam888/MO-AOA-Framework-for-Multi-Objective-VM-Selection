"""Regenerate manuscript plots from packaged final CSV summaries; standard library only."""
from pathlib import Path
import csv

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data' / 'full-grid'
if not DATA.exists():
    raise SystemExit('Run this script from the repository copy containing data/full-grid.')
FIG = ROOT/'figures'
FIG.mkdir(exist_ok=True)
rows=list(csv.DictReader((DATA/'summary.csv').open()))
conv=list(csv.DictReader((DATA/'convergence-summary.csv').open()))
algs=['MO_AOA','NSGA_II','PSO','ACO']
names=['MO-AOA','NSGA-II','PSO','ACO']
colors=['blue','red','teal','orange']
setting='5000_rho0.85'
selected={r['algorithm']:r for r in rows if r['setting']==setting}
def axis(opts, plots):
    return '\\begin{tikzpicture}\n\\begin{axis}[width=10cm,height=6cm,grid=major,'+opts+']\n'+plots+'\\end{axis}\n\\end{tikzpicture}\n'
def series(points,color,label):
    return '\\addplot+[color='+color+',mark=none,thick] coordinates {'+' '.join('(%s,%s)'%p for p in points)+'};\n\\addlegendentry{'+label+'}\n'
legend='legend style={font=\\scriptsize,at={(0.5,-0.25)},anchor=north,legend columns=2}'
plots=''
for a,c,n in zip(algs,colors,names):
    subset=sorted((r for r in rows if r['algorithm']==a and r['rho']=='0.85'),key=lambda r:int(r['tasks']))
    plots+=series([(r['tasks'],r['opt_runtime_s_mean']) for r in subset],c,n)
(FIG/'scalability.tex').write_text(axis('xlabel={Tasks},ylabel={Mean search wall time (s)},ymode=log,'+legend,plots))
plots=''
for a,c,n in zip(algs,colors,names):
    subset=sorted((r for r in conv if r['algorithm']==a and r['setting']==setting),key=lambda r:int(r['iteration']))
    plots+=series([(r['iteration'],r['hv_mean']) for r in subset],c,n)
(FIG/'convergence.tex').write_text(axis('xlabel={Iteration},ylabel={Mean HV},ymin=0,'+legend,plots))
def panels(specs):
    text='\\begin{tikzpicture}\n\\begin{groupplot}[group style={group size=2 by '+str((len(specs)+1)//2)+',horizontal sep=1.6cm,vertical sep=2cm},width=6cm,height=4.5cm,ybar,ymin=0,xtick={1,2,3,4},xticklabels={MO-AOA,NSGA-II,PSO,ACO},x tick label style={rotate=35,anchor=east,font=\\scriptsize},grid=major]\n'
    for metric,title in specs:
        text+='\\nextgroupplot[title={'+title+'}]\n\\addplot coordinates {'+' '.join('(%d,%s)'%(i+1,selected[a][metric]) for i,a in enumerate(algs))+'};\n'
    return text+'\\end{groupplot}\n\\end{tikzpicture}\n'
(FIG/'barplots.tex').write_text(panels([('latency_ms_mean','Latency (ms)'),('sla_mean','Soft-SLA compliance (\\%)'),('energy_kwh_mean','Energy (kWh)'),('cost_mean','Cost (USD)')]))
(FIG/'pareto_quality.tex').write_text(panels([('hv_mean','HV (higher is better)'),('igd_mean','IGD (lower is better)')]))
(FIG/'flowchart.tex').write_text(r'''\begin{tikzpicture}[node distance=7mm,every node/.style={draw,rounded corners,align=center,text width=6cm,font=\small},>=Stealth]
\node (a) {Seed complete mappings: RR, SWRR, EFT, random};
\node (b) [below=of a] {Repair, evaluate and update bounded archive};
\node (c) [below=of b] {Choose population guide; update AOA scalars};
\node (d) [below=of c] {Generate candidates by discrete reassignment};
\node (e) [below=of d] {Repair and evaluate; update archive; accept unless parent dominates};
\node (f) [below=of e] {Stop after 250 iterations. Saved HV snapshots are diagnostic only};
\node (g) [below=of f] {Select: critical misses, soft SLA, normalized latency, energy, cost};
\node (h) [below=of g] {Simulate selected mapping; compute indicators after batch};
\draw[->] (a)--(b);\draw[->] (b)--(c);\draw[->] (c)--(d);\draw[->] (d)--(e);\draw[->] (e)--(f);\draw[->] (f)--(g);\draw[->] (g)--(h);
\end{tikzpicture}
''')
print('Generated five figure sources from final data')
