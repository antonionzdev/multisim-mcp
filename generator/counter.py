"""Generate the 4-bit up/down counter. Usage: python counter.py out.ms14"""
import sys

from builder import Design
def switch(d,n,c,key,state,xc=216):      # common pin at (xc,c); up = VCC (1), down = GND (0)
    return d.add('S1',xc-396,c-486,'S',n,key=key,state=state)
def build(path,init=None,freq=('1kHz','1','1k')):
    init=init or {}
    d=Design('counter')
    d.add('U1',990,144,'U',1); d.add('U2',540,108,'U',2); d.add('U3',774,135,'U',3)
    d.add('U4',360,162,'U',4,section=0); d.add('U8',243,99,'U',5,section=0)
    Y=[162+99*k for k in range(8)]; YC=954
    rows=list(zip(('UD','HC','D0','D1','D2','D3','L','Rst'),Y,'UH0123LR',(1,1,1,0,1,0,0,1)))
    for i,(n,c,k,v) in enumerate(rows,1): switch(d,i,c,k,0 if init.get(n,v) else 1)
    d.add('U10',216-81,YC-54,'U',7,value=freq)
    d.add('U9',1260,27,'U',6)
    for i in range(4): d.add('X1',1485+72*i-63,171-99,'X',4-i)
    vcc=d.add('VCC',135-63,90-81); g1=d.add('GND',117-54,918-36); g2=d.add('GND',540-54,288-36); g3=d.add('GND',792-54,342-36)
    d.add('0',54-54,972-36)
    tops=[f'S{i}.1' for i in range(1,9)]; bots=[f'S{i}.3' for i in range(1,9)]
    d.net('VCC',*[[t,('x',135),('y',90)] for t in tops[:1]],[vcc+'.VCC',('y',d.pin['S8.1']['y']),'S8.1'],*[[t,('x',135)] for t in tops[1:-1]])
    d.net('GND',[g1+'.GND',('y',162),'S1.3'],*[[t,('x',117)] for t in bots[1:]])
    L=lambda c:(225,c-18)
    d.net('UD',['S1.2','U5A.1A'],label=L(Y[0]))
    d.net('HC',['S2.2',('x',369),('y',252),('x',549),('y',243),'U2.B1'],['U4A.1B',('x',369),('y',252)],label=L(Y[1]))
    d.net('nUD',['U5A.1Y',('x',360),('y',216),'U4A.1A'])
    d.net('B321',['U4A.1Y','U2.B3'],['U2.B4',('x',531),('y',234),'U2.B2'])
    d.net('GND2',['U2.C0',('x',540),g2+'.GND'])
    for k,(a,b,x) in enumerate([('SUM_1','1A',774),('SUM_2','2A',774),('SUM_3','3A',756),('SUM_4','4A',738)]):
        d.net(f'S{k}',['U2.'+a]+([('x',x),('y',d.pin['U3.'+b]['y'])] if k else [])+['U3.'+b])
    for k,x in enumerate([702,720,738,756]):
        d.net(f'D{k}',[f'S{3+k}.2',('x',x),('y',d.pin[f'U3.{k+1}B']['y']),f'U3.{k+1}B'],label=L(Y[2+k]))
    d.net('L',['S7.2',('x',774),('y',288),'U3.~A/B'],label=L(Y[6]))
    d.net('GND3',['U3.~G',('x',792),g3+'.GND'])
    for k in range(4): d.net(f'Dreg{k}',[f'U3.{k+1}Y',f'U1.{k+1}D'])
    d.net('Rst',['S8.2',('x',981),('y',243),'U1.~CLR'],label=L(Y[7]))
    d.net('Clk',['U7.1',('x',999),('y',252),'U1.CLK'],label=L(YC))
    for k in range(4):
        y=d.pin[f'U1.{k+1}Q']['y']; top=54+18*k; xr=1197-18*k; xl=477+18*k
        d.net(f'Q{k}',[f'U1.{k+1}Q',('x',xr),('y',top),('x',xl),('y',d.pin[f'U2.A{k+1}']['y']),f'U2.A{k+1}'],
              [f'X{k+1}.1',('y',y),('x',xr)],[f'U6.{k+1}',('y',y)],label=(1212,y-17))
    return d,d.check(),d.save(path)
if __name__=='__main__':
    d,bad,x=build(sys.argv[1]); print(len(x)); [print(b) for b in bad]
