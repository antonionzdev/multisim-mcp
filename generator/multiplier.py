"""Generate the 4x4 array multiplier. Usage: python multiplier.py out.ms14"""
import sys

from builder import Design
from counter import switch
def build(path,a=15,b=15,clocks=False):
    d=Design('multiplier'); P=d.pin
    G=lambda x,y:d.add('GND',x-54,y-36)+'.GND'
    names=['A3','A2','A1','A0','B3','B2','B1','B0']; keys='76543210'; c=[108,207,306,405,504,603,711,810]
    val=f'{a:04b}{b:04b}'
    for i in range(8):
        if clocks: d.add('U10',216-81,c[i]-54,'U',21+i,value=(f'{1e5/2**i:g}Hz',f'{1e5/2**i:.10g}',f'{1e5/2**i:.10g}')); P[f'S{i+1}.2']=P[f'U{21+i}.1']
        else: switch(d,i+1,c[i],keys[i],0 if val[i]=='1' else 1)
    vcc=d.add('VCC',135-63,63-81)+'.VCC'
    if not clocks:
        d.net('VCC',[vcc,('y',P['S8.1']['y']),'S8.1'],*[[f'S{i}.1',('x',135)] for i in range(1,8)])
        d.net('GND',[G(117,855),('y',108),'S1.3'],*[[f'S{i}.3',('x',117)] for i in range(2,9)])
    d.add('0',36-54,864-36)
    tp=['U4','U5','U7','U6']
    g={}                                              # g[(i,j)] -> gate that produces Pij
    for k in range(16):
        j,i=k//4,3-k%4; g[i,j]=d.add(tp[k%4],522,18+63*k,'U',j+1,section=k%4)
    for k,(x,y) in enumerate([(765,180),(1008,432),(1251,684)]): d.add('U2',x,y,'U',5+k)
    d.add('U9',27,864,'U',8); d.add('U9',189,864,'U',9); d.add('U9',1431,477,'U',10); d.add('U9',1584,477,'U',11)
    railA=[441,423,405,387]; railB=[513,495,477,459]; hA=[1062,1053,1044,1026]; hB=[1098,1089,1080,1071]
    for i in range(4):
        gs=[g[i,j] for j in range(4)]; s=f'S{4-i}'; ys=[P[q+'.1A']['y'] for q in gs]+[hA[i],P[s+'.2']['y']]
        d.net(f'A{i}',[s+'.2',('x',railA[i])],*[[q+'.1A',('x',railA[i])] for q in gs],[gs[0]+'.1A',('x',railA[i]),('y',max(ys))],[gs[0]+'.1A',('x',railA[i]),('y',min(ys))],
              [f'U8.{i+1}',('y',hA[i]),('x',railA[i])],label=(225,P[s+'.2']['y']-18))
        gs=[g[q,i] for q in range(4)]; s=f'S{8-i}'; ys=[P[q+'.1B']['y'] for q in gs]+[hB[i],P[s+'.2']['y']]
        d.net(f'B{i}',[s+'.2',('x',railB[i])],*[[q+'.1B',('x',railB[i])] for q in gs],[gs[0]+'.1B',('x',railB[i]),('y',max(ys))],[gs[0]+'.1B',('x',railB[i]),('y',min(ys))],
              [f'U9.{i+1}',('y',hB[i]),('x',railB[i])],label=(225,P[s+'.2']['y']-18))
    def pp(i,j,x,dst): d.net(f'P{i}{j}',[g[i,j]+'.1Y',('x',x),('y',P[dst]['y']),dst],label=(630,P[g[i,j]+'.1Y']['y']-18))
    for i,x,q in((3,747,3),(2,729,2),(1,711,1)): pp(i,0,x,f'U5.A{q}')
    for j,xs in((1,(711,729,747,765)),(2,(954,972,990,1008)),(3,(1197,1215,1233,1251))):
        for i in range(4): pp(i,j,xs[3-i],f'U{4+j}.B{i+1}')
    d.net('GND_A4',['U5.A4',('x',774),('y',162),('x',801),G(801,171)])
    for u,x,y in(('U5',783,378),('U6',1026,630),('U7',1269,882)): d.net('GND_'+u,[u+'.C0',('x',x),G(x,y)])
    for u,v,x in(('U5','U6',990),('U6','U7',1233)):
        for q,(a_,b_) in enumerate((('C4','A4'),('SUM_4','A3'),('SUM_3','A2'),('SUM_2','A1'))):
            n={'C4':'c','SUM_4':'s3_','SUM_3':'s2_','SUM_2':'s1_'}[a_]+('1' if u=='U5' else '2')
            d.net(n,[f'{u}.{a_}',('x',x-18*q),('y',P[f'{v}.{b_}']['y']),f'{v}.{b_}'])
    def out(k,*path):
        t=f'U{11 if k<4 else 10}.{k%4+1}'; d.net(f'S{k}',[*path,t],label=(P[t]['x']+1,P[t]['y']+6))
    X=lambda k:P[f'U{11 if k<4 else 10}.{k%4+1}']['x']
    out(0,g[0,0]+'.1Y',('x',639),('y',45),('x',1449),('y',666),('x',X(0)))
    out(1,'U5.SUM_1',('x',1431),('y',684),('x',X(1)))
    out(2,'U6.SUM_1',('x',1413),('y',702),('x',X(2)))
    for k,s in((3,'SUM_1'),(4,'SUM_2'),(5,'SUM_3'),(6,'SUM_4'),(7,'C4')): out(k,'U7.'+s,('x',X(k)))
    return d,d.check(),d.save(path)
if __name__=='__main__':
    d,bad,x=build(sys.argv[1]); print(len(x)); [print(b) for b in bad]
