"""Read and write .ms14 files (XML compressed with PKWARE DCL implode).

The decoder follows blast.c by Mark Adler (zlib/contrib/blast), including its code-length tables.
Usage: python ms14.py circuit.ms14 circuit.xml
"""
import struct, sys
MAGIC=b"MSMCompressedElectronicsWorkbenchXML"
LITLEN=[11,124,8,7,28,7,188,13,76,4,10,8,12,10,12,10,8,23,8,9,7,6,7,8,7,6,55,8,23,24,12,11,7,9,11,12,6,7,22,5,7,24,6,11,9,6,7,22,7,11,38,7,9,8,25,11,8,11,9,12,8,12,5,38,5,38,5,11,7,5,6,21,6,10,53,8,7,24,10,27,44,253,253,253,252,252,252,13,12,45,12,45,12,61,12,45,44,173]
LENLEN=[2,35,36,53,38,23]; DISTLEN=[2,20,53,230,247,151,248]
BASE=[3,2,4,5,6,7,8,9,10,12,16,24,40,72,136,264]; EXTRA=[0]*8+[1,2,3,4,5,6,7,8]
def mk(rep):
    L=[]
    for b in rep: L+= [b&15]*((b>>4)+1)
    cnt=[0]*16
    for l in L: cnt[l]+=1
    off=[0]*16
    for i in range(1,15): off[i+1]=off[i]+cnt[i]
    sym=[0]*len(L)
    for s,l in enumerate(L):
        if l: sym[off[l]]=s; off[l]+=1
    # (length, code) -> symbol
    t={}; code=first=index=0
    for l in range(1,14):
        c=cnt[l]
        for k in range(c): t[(l,first+k)]=sym[index+k]
        index+=c; first=(first+c)<<1
    return t
LT,NT,DT=mk(LITLEN),mk(LENLEN),mk(DISTLEN)
def explode(d):
    pos=2; bb=0; bn=0; lit=d[0]; dic=d[1]; out=bytearray()
    def bits(n):
        nonlocal pos,bb,bn
        while bn<n: bb|=d[pos]<<bn; pos+=1; bn+=8
        v=bb&((1<<n)-1); bb>>=n; bn-=n; return v
    def dec(t):
        c=0;l=0
        while True:
            c=(c<<1)|(bits(1)^1); l+=1
            s=t.get((l,c))
            if s is not None: return s
            if l>13: raise ValueError("code")
    while True:
        if bits(1):
            s=dec(NT); ln=BASE[s]+bits(EXTRA[s])
            if ln==519: return bytes(out)
            k=2 if ln==2 else dic
            ds=(dec(DT)<<k); ds+=bits(k); ds+=1
            for _ in range(ln): out.append(out[-ds])
        else: out.append(dec(LT) if lit else bits(8))
def _codes(t): return {s:(l,int("".join(str(((c>>(l-1-i))&1)^1) for i in range(l))[::-1],2)) for (l,c),s in t.items()}
CN,CD=_codes(NT),_codes(DT)
LSYM=[None]*520
for _s in range(16):
    for _e in range(1<<EXTRA[_s]): LSYM[BASE[_s]+_e]=(_s,_e) if BASE[_s]+_e<520 else None
def implode(data):
    """PKWARE DCL implode (uncoded literals, 4096-byte dictionary) with match search."""
    out=bytearray([0,6]); acc=0; n=0; N=len(data); i=0; last={}; prev=[-1]*N
    def ins(j):
        if j+3<=N: k=data[j:j+3]; prev[j]=last.get(k,-1); last[k]=j
    while i<N:
        best=0; bd=0; p=last.get(data[i:i+3],-1) if i+3<=N else -1; tries=24
        while p>=0 and i-p<=4096 and tries:
            l=3; m=min(518,N-i)
            if best<m and data[p+best]==data[i+best]:
                while l+32<=m and data[p+l:p+l+32]==data[i+l:i+l+32]: l+=32
                while l<m and data[p+l]==data[i+l]: l+=1
                if l>best: best=l; bd=i-p
                if l>=m: break
            p=prev[p]; tries-=1
        if best>=3:
            acc|=1<<n; n+=1
            s,e=LSYM[best]; l,c=CN[s]; acc|=c<<n; n+=l; acc|=e<<n; n+=EXTRA[s]
            d=bd-1; l,c=CD[d>>6]; acc|=c<<n; n+=l; acc|=(d&63)<<n; n+=6
            for j in range(i,i+best): ins(j)
            i+=best
        else: acc|=(data[i]<<1)<<n; n+=9; ins(i); i+=1
        while n>=8: out.append(acc&255); acc>>=8; n-=8
    acc|=1<<n; n+=1; l,c=CN[15]; acc|=c<<n; n+=l; acc|=255<<n; n+=8
    while n>0: out.append(acc&255); acc>>=8; n-=8
    return bytes(out)
def read(p):
    d=open(p,'rb').read(); assert d.startswith(MAGIC)
    o=len(MAGIC); total,=struct.unpack_from('<Q',d,o); o+=8; out=b''
    while len(out)<total:
        u,c=struct.unpack_from('<II',d,o); o+=8
        x=explode(d[o:o+c]); assert len(x)==u,(len(x),u); out+=x; o+=c
    return out
def write(p,x):
    o=bytearray(MAGIC+struct.pack('<Q',len(x)))
    for i in range(0,len(x),900000):
        b=x[i:i+900000]; c=implode(b); o+=struct.pack('<II',len(b),len(c))+c
    open(p,'wb').write(o)
if __name__=='__main__': open(sys.argv[2],'wb').write(read(sys.argv[1]))
