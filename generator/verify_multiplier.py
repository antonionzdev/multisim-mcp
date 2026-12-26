"""Read the wiring back from Multisim and evaluate all 256 products with each chip's logic function.

This checks the connections, not the analogue behaviour. Usage: python verify_multiplier.py [multiplier.ms14]
"""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent; sys.path.insert(0,str(ROOT))
CIRCUIT=sys.argv[1] if len(sys.argv)>1 else str(ROOT/'examples'/'multiplier_4x4.ms14')
from multisim_mcp.session import MultisimSession
s=MultisimSession()
try: s.open(CIRCUIT); N=s.nets()
finally: s.disconnect(); s.bridge.close()
pin={p:n for n,ps in N.items() for p in ps}
gates=[(pin[f'U{u}{l}.{k}A'],pin[f'U{u}{l}.{k}B'],pin[f'U{u}{l}.{k}Y']) for u in range(1,5) for k,l in enumerate('ABCD',1)]
bad=0
for a in range(16):
    for b in range(16):
        v={'GND':0,'VCC':1}
        for i in range(4): v[f'A{i}']=a>>i&1; v[f'B{i}']=b>>i&1
        for x,y,z in gates: v[z]=v[x]&v[y]
        for u in('U5','U6','U7'):
            t=v[pin[u+'.C0']]+sum((v[pin[f'{u}.A{k}']]+v[pin[f'{u}.B{k}']])<<(k-1) for k in range(1,5))
            for k in range(1,5): v[pin[f'{u}.SUM_{k}']]=t>>(k-1)&1
            if u+'.C4' in pin: v[pin[u+'.C4']]=t>>4
        show=sum(v[pin[f'{d}.{k}']]<<(k-1+o) for d,o in(('U11',0),('U10',4)) for k in range(1,5))
        bad+=show!=a*b
print('256 combinations, errors:',bad)
sys.exit(bool(bad))
