"""Build .ms14 schematics by cloning real Multisim parts from template circuits and routing wires in code.

Experimental: the .ms14 layout is undocumented, so this only knows the parts present in templates/.
"""
import copy, re, uuid, os
import xml.etree.ElementTree as E
import ms14
HERE=os.path.dirname(os.path.abspath(__file__)); NL='@@NL@@'; A='&ASC'
def load(f):
    s=ms14.read(os.path.join(HERE,'templates',f)).decode('latin1')
    head=s[:s.index('<MSMElectronicsWorkbench')]
    s2=re.sub(r'"[^"<>]*"',lambda m:m[0].replace('\n',NL).replace('\t','@@TAB@@'),s[len(head):])
    return head,E.fromstring(s2)
def dump(head,root):
    s=E.tostring(root,encoding='unicode').replace(' />','/>')
    s=s.replace("'",'&apos;')
    return (head+s+'\n').replace(NL,'\n').replace('@@TAB@@','\t')
def guid(): return '{'+str(uuid.uuid4()).upper()+'}'
class Lib:
    """One template: every XML fragment that belongs to each component."""
    def __init__(s,f):
        s.head,s.root=load(f); r=s.root; x=r.find('.//XMLSubSheet')
        s.comp=x.find('.//Components/CODComposite'); s.objs=s.comp.find('Objects'); s.refs=s.comp.find('ReferencedComponents')
        s.els=x.find('.//Elements'); s.circ=s.els.find('Item/CiCircuit')
        s.mgr=r.find('.//RefDesMgr'); s.pins=s.mgr.find('ComponentPins/Item/Items')
        s.info=s.mgr.find('.//CIRToInfoMap'); s.usage=s.mgr.find('RefDesPrefixUsageMap')
        s.props=r.find('.//RefDesGUIDsForSave'); s.labels=r.find('.//NetLabels/Item/Items')
        s.tpl={}
        byid={i.get('CiID'):i for i in s.els}
        for o in s.objs:
            ci=byid[o[0].get('CiComponent')]; c=ci[0]
            ports=[byid[p.get('CiID')] for p in c.find('Ports')]
            nodes=[byid[n.get('CiID')] for p in ports for n in p[0].find('Nodes') if n.get('CiID')]
            g=c.get('InstanceID'); name=c.get('LocalName')[len(A):]
            gs={e.get('Guid') for e in o.iter() if e.get('Guid')}
            key=next((k for k in s.info if k.get('CIRKey') in(A+name,A+name+'A')),None)
            s.tpl[name]=dict(sym=o,ci=ci,ports=ports,nodes=nodes,
                labs=[l for l in (s.labels if s.labels is not None else []) if l.get('ID') in gs],
                pins=[p for p in s.pins if p.get('GUID')==g],
                prop=[p for p in s.props if p.get('CiCompGUID')==A+g],info=[key] if key is not None else [])
class Design:
    def __init__(s,name):
        s.name=name; s.l=Lib('parts_up.ms14'); s.l2=Lib('parts_down.ms14')
        _,ex=load('wires.ms14'); x=ex.find('.//XMLSubSheet')
        g=lambda cl,i:copy.deepcopy(next(e for e in x.iter('Item') if e.get('ID')==i and len(e)))
        s.tlink=g('',"119754032"); s.ttext=g('',"121921528"); s.tjun=g('',"118129680"); s.tpin=g('',"118886584")
        s.tnode=copy.deepcopy(next(e for e in x.find('.//Elements') if e.get('CiID')=="121963888"))
        s.disp=copy.deepcopy(next(e for e in s.tnode.iter('CiaDisplay')))
        s.n=610000000; s.used={}; s.multi={}; s.nets=0; s.pin={}; s.box=[]; s.segs=[]; s.cnt=0
        L=s.l
        s.tcirc=L.circ.get
        for t in L.tpl.values():   # empty the base circuit, keep the templates
            L.objs.remove(t['sym']); L.els.remove(t['ci'])
            for p in t['ports']+t['nodes']: L.els.remove(p)
            for p in t['pins']: L.pins.remove(p)
            for p in t['prop']: L.props.remove(p)
            for p in t['labs']: L.labels.remove(p)
            for p in t['info']: L.info.remove(p)
        for k in('Nodes','Components'):
            for c in list(L.circ.find(k)): L.circ.find(k).remove(c)
        s.circid=next(i for i in L.els if i.get('Class')=='CiCircuit').get('CiID')
    def nid(s): s.n+=8; return str(s.n)
    def add(s,tpl,x,y,prefix='',num=0,section=None,key=None,state=0,value=None):
        """Place a part; x,y = symbol offset."""
        L=s.l2 if state else s.l
        t=copy.deepcopy(L.tpl[tpl]); s.cnt+=1
        bundle=[t['sym'],t['ci'],*t['ports'],*t['nodes'],*t['labs'],*t['pins'],*t['prop'],*t['info']]
        m={}
        for e in [t['sym'],t['ci'],*t['ports'],*t['nodes']]:
            for i in e.iter():
                for k in('ID','CiID'):
                    v=i.get(k)
                    if v and v.isdigit() and int(v)>1000 and i.tag=='Item' and i.get('Class'): m.setdefault(v,s.nid())
        if state: # point the second template's circuit id at the first one
            m[s.l2_circ()]=s.circid
        gm={}
        g0=t['ci'][0].get('InstanceID'); gm[g0]=guid()
        for e in t['sym'].iter():
            if e.get('Guid'): gm.setdefault(e.get('Guid'),guid())
        for e in bundle:
            for i in e.iter():
                for k,v in i.attrib.items():
                    if v in m: i.set(k,m[v])
                    elif v in gm: i.set(k,gm[v])
                    elif v.startswith(A) and v[len(A):] in gm: i.set(k,A+gm[v[len(A):]])
        sym=t['sym'][0]; ci=t['ci'][0]
        if sym.get('Class')=='CIITSymbolComp':
            sym.set('Transformer-M20',str(x)); sym.set('Transformer-M21',str(y))
        else:
            def shift(objs):
                for it in objs:
                    e=it[0]
                    if e.get('Transformer-M20') is not None:
                        e.set('Transformer-M20','%g'%(float(e.get('Transformer-M20'))+x)); e.set('Transformer-M21','%g'%(float(e.get('Transformer-M21'))+y))
            shift(sym.find('Objects'))
            for a in sym.iter('CIITAnimationLayerComp'): shift(a.find('Objects'))
        # names
        if prefix:
            s.used.setdefault(prefix,set()).add(num)
            if section is not None: s.multi.setdefault((prefix,num),set()).add(section)
            loc=num if section is None else 100+s.cnt
            name=f'{prefix}{loc}'; ci.set('LocalName',A+name)
            shown=name+('A' if section is not None else '')
            for e in sym.iter('CIITSymTextCompName'): e.set('Output',A+shown)
            inf=t['info'][0]; inf.set('CIRKey',A+shown); ri=inf[0]; ri.set('IRNumber',str(num)); d=ri.find('RefDesInfoData')
            old=d.get('RefDes'); new=re.sub(r'(!0!0!0)[A-Z]+\d+!',lambda z:z[1]+name+'!',old); d.set('RefDes',new)
            d.set('RefDesStrSize',str(int(d.get('RefDesStrSize'))+len(new)-len(old))); d.set('Number',str(loc))
        else: name=f'{tpl}~{s.cnt}'
        if key:
            for e in sym.iter('CIITSymTextCompValue'): e.set('Output',e.get('Output').replace('Space',key))
            ci.find('.//CiaParamList/strings')[0].set('Value',A+key)
        if value:
            lab,d,p=value
            for e in sym.iter('CIITSymTextCompValue'): e.set('Output',e.get('Output').replace('1kHz',lab))
            q=ci.find('.//CiaParamList'); q.find('doubles')[1].set('Value',d); q.find('parameters')[1].set('Value',A+p)
        for p in t['prop']: p.set('InstanceGUID',guid())
        B=s.l
        B.objs.append(t['sym']); B.els.append(t['ci'])
        for e in t['ports']+t['nodes']: B.els.append(e)
        for e in t['pins']: B.pins.append(e)
        for e in t['prop']: B.props.append(e)
        for e in t['labs']: B.labels.append(e)
        for e in t['info']: B.info.append(e)
        E.SubElement(B.circ.find('Components'),'Item',CiID=t['ci'].get('CiID'))
        for n in t['nodes']: E.SubElement(B.circ.find('Nodes'),'Item',CiID=n.get('CiID'))
        ref=f'{prefix}{num}'+('' if section is None else 'ABCD'[section]) if prefix else name
        # pins
        ports={p.get('CiID'):p[0] for p in t['ports']}
        for p in sym.findall('Objects/Item/CIITPinSymbolComp'):
            c=p.find('.//CIITPinConnectorComp'); cid=next(i.get('ID') for i in p.iter('Item') if i.get('Class')=='CIITPinConnectorComp')
            px,py=float(c.get('ptCenterX')),float(c.get('ptCenterY'))
            if sym.get('Class')=='CIITSymbolComp': ax,ay=x+px,y+py
            else: ax=float(p.get('Transformer-M00'))*px+float(p.get('Transformer-M20')); ay=py+float(p.get('Transformer-M21'))
            s.pin[ref+'.'+p.get('PinName')[len(A):]]=dict(x=int(ax),y=int(ay),conn=c,cid=cid,port=ports[p.get('PortID')],pid=p.get('PortID'))
        b=sym.find('Objects/Item/CIITSymbolBorderRect')
        if b is not None:
            xs=[float(b.get(k)) for k in('pt0X','pt1X')]; ys=[float(b.get(k)) for k in('pt0Y','pt1Y')]
            if sym.get('Class')=='CIITSymbolComp': xs=[x+v for v in xs]; ys=[y+v for v in ys]
            else: xs=[-v+float(b.get('Transformer-M20')) for v in xs]; ys=[v+float(b.get('Transformer-M21')) for v in ys]
            s.box.append((min(xs),min(ys),max(xs),max(ys),ref))
        return ref
    def l2_circ(s): return next(i for i in s.l2.els if i.get('Class')=='CiCircuit').get('CiID')
    def net(s,name,*paths,label=None):
        """paths: lists of [pin, ('x',v), ('y',v), ..., pin]; T junctions are detected automatically."""
        segs=set(); pins={}
        for path in paths:
            pts=[]
            for t in path:
                if isinstance(t,str):
                    p=s.pin[t]; q=(p['x'],p['y'])
                    if pts and pts[-1][0]!=q[0] and pts[-1][1]!=q[1]: raise ValueError(f'{name}: {t} {q} is not aligned with {pts[-1]}')
                    pts.append(q); pins.setdefault(q,[]).append(t)
                elif t[0]=='x': pts.append((t[1],pts[-1][1]))
                else: pts.append((pts[-1][0],t[1]))
            segs|={tuple(sorted((a,b))) for a,b in zip(pts,pts[1:]) if a!=b}
        V={p for q in segs for p in q}
        for a,b in segs:                       # T junctions and crossings within this net
            for c,d in segs:
                if a[0]==b[0] and c[1]==d[1] and c[0]<=a[0]<=d[0] and a[1]<=c[1]<=b[1]: V.add((a[0],c[1]))
        G={}
        for a,b in segs:
            on=sorted(v for v in V if (a[0]==b[0]==v[0] and a[1]<=v[1]<=b[1]) or (a[1]==b[1]==v[1] and a[0]<=v[0]<=b[0]))
            for u,v in zip(on,on[1:]): G.setdefault(u,set()).add(v); G.setdefault(v,set()).add(u)
        stop={v for v in G if len(G[v])!=2 or v in pins}
        for v in G:
            if len(G[v])==1 and v not in pins: raise ValueError(f'{name}: loose end at {v}')
            if v in pins and len(G[v])>1: raise ValueError(f'{name}: more than one wire on pin {pins[v]}')
        links=[];seen=set()
        for v in sorted(stop):
            for w in sorted(G[v]):
                if (v,w) in seen: continue
                pl=[v,w]; seen|={(v,w),(w,v)}
                while pl[-1] not in stop:
                    nx=next(z for z in G[pl[-1]] if z!=pl[-2]); seen|={(pl[-1],nx),(nx,pl[-1])}; pl.append(nx)
                cl=[pl[0]]
                for i in range(1,len(pl)-1):
                    if not (pl[i-1][0]==pl[i][0]==pl[i+1][0] or pl[i-1][1]==pl[i][1]==pl[i+1][1]): cl.append(pl[i])
                links.append(cl+[pl[-1]])
        comp={links[0][0]}; ch=True
        while ch:
            ch=False
            for l in links:
                if (l[0] in comp)!=(l[-1] in comp): comp|={l[0],l[-1]}; ch=True
        if comp!=stop: raise ValueError(name+': net is split into pieces')
        for a,b in segs: s.segs.append((a,b,name))
        # electrical node
        B=s.l; allp=[t for v in pins.values() for t in v]; power=None
        for t in allp:
            for n in s.pin[t]['port'].find('Nodes'):
                if n.get('CiID'): power=n.get('CiID')
        if power:
            it=next(i for i in B.els if i.get('CiID')==power); nid=power; show=False; shown=it[0].get('LocalName')
            a=it[0].find('Attributes')
            if len(a[11])==0: a[11].append(copy.deepcopy(s.disp))
        else:
            it=copy.deepcopy(s.tnode); nid=s.nid(); s.nets+=1; it.set('CiID',nid); it[0].set('LocalName',A+str(s.nets)); it[0].set('Circuit',s.circid)
            for p in list(it[0].find('Ports')): it[0].find('Ports').remove(p)
            B.els.append(it); E.SubElement(B.circ.find('Nodes'),'Item',CiID=nid); show=label is not None; shown=A+name
        P=it[0].find('Ports')
        for t in allp:
            q=s.pin[t]
            if not any(z.get('CiID')==q['pid'] for z in P): E.SubElement(P,'Item',CiID=q['pid'])
            N=q['port'].find('Nodes')
            for z in list(N): N.remove(z)
            E.SubElement(N,'Item',CiID=nid)
        # drawing
        jun={}
        for v in stop-set(pins):
            j=copy.deepcopy(s.tjun); i=s.nid(); j.set('ID',i); j[0].set('CenterX',str(v[0])); j[0].set('CenterY',str(v[1]))
            cl=j[0].find('ConnectList')
            for z in list(cl): cl.remove(z)
            jun[v]=(j,cl,i)
        txt=copy.deepcopy(s.ttext); tid=s.nid(); txt.set('ID',tid); tl=txt[0].find('Links')
        for z in list(tl): tl.remove(z)
        pos=label or (links[0][0][0]+3,links[0][0][1]-18)
        txt[0].set('Transformer-M20',str(pos[0])); txt[0].set('Transformer-M21',str(pos[1]))
        R=B.refs; out=[]
        for k,pl in enumerate(links):
            lid=s.nid(); ends=[]
            for v in(pl[0],pl[-1]):
                e=copy.deepcopy(s.tpin); i=s.nid(); e.set('ID',i); e[0].set('CenterX',str(v[0])); e[0].set('CenterY',str(v[1]))
                cl=e[0].find('ConnectList')
                for z in list(cl): cl.remove(z)
                if v in pins:
                    q=s.pin[pins[v][0]]; E.SubElement(cl,'Item',ID=q['cid'],Class='CIITPinConnectorComp'); E.SubElement(q['conn'].find('ConnectList'),'Item',ID=i,Class='CODPinComp')
                else:
                    E.SubElement(cl,'Item',ID=jun[v][2],Class='CODPinComp'); E.SubElement(jun[v][1],'Item',ID=i,Class='CODPinComp')
                R.append(e); ends.append(i)
            l=copy.deepcopy(s.tlink); l.set('ID',lid); c=l[0]
            c.set('Connect1',ends[0]); c.set('Connect2',ends[1]); c.set('Node',nid); c.set('NodeText',tid); c.set('ShowWhenNetSet','1' if show else '0')
            P=c.find('Points')
            for z in list(P): P.remove(z)
            for v in pl: E.SubElement(P,'Item',X=str(v[0]),Y=str(v[1]))
            el=c.find('.//ModifierInfo/Element'); g=guid(); named=(not power) and k==0
            el.set('NetModifier',A+('NI_EWB_NET_NAME' if named else 'NI_EWB_NET_AUTONAMED')); el[0].set('Guid',g); el[0].set('Value',A+name if named else '')
            E.SubElement(B.labels,'CSchDesignNetLabel',Class='CSchDesignNetLabel',Modifier='4' if named else '256',Value='',ID=g,Priority='0',
                LastOverruleName=shown if named else '',LastNetName=shown,LastLocalName=shown if named else '')
            E.SubElement(tl,'Item',ID=lid,Class='CIITLinkComp'); out.append(l)
        for l in out: B.objs.append(l)
        B.objs.append(txt)
        for j in jun.values(): B.objs.append(j[0])
        for l in out: E.SubElement(R,'Item',ID=l.get('ID'),Class='CIITLinkComp')
        E.SubElement(R,'Item',ID=tid,Class='CODNodeTextComp')
        for j in jun.values(): E.SubElement(R,'Item',ID=j[2],Class='CODPinComp')
    def check(s):
        """Warnings: wires of different nets touching, or wires running over a symbol."""
        bad=[]
        for i,(a,b,n) in enumerate(s.segs):
            for c,d,m in s.segs[i+1:]:
                if n==m: continue
                k=0 if a[0]==b[0] else 1
                if (c[0]==d[0])==(a[0]==b[0]) and a[k]==c[k]:
                    if max(a[1-k],c[1-k])<=min(b[1-k],d[1-k]): bad.append(('overlap',n,a,b,m,c,d))
                else:
                    v,h=((a,b),(c,d)) if a[0]==b[0] else ((c,d),(a,b))
                    if v[0][0]==v[1][0] and h[0][1]==h[1][1]:
                        x,y=v[0][0],h[0][1]
                        if h[0][0]<=x<=h[1][0] and v[0][1]<=y<=v[1][1] and (x in(h[0][0],h[1][0]) or y in(v[0][1],v[1][1])): bad.append(('touch',n,m,(x,y)))
            for x0,y0,x1,y1,r in s.box:
                if a[0]<x1 and b[0]>x0 and a[1]<y1 and b[1]>y0: bad.append(('over symbol',n,a,b,r))
        for t,p in s.pin.items():
            for a,b,n in s.segs:
                if a[0]<=p['x']<=b[0] and a[1]<=p['y']<=b[1] and not any(z.get('ID') for z in p['conn'].find('ConnectList')): bad.append(('wire touches unconnected pin',t,n))
        return bad
    def save(s,path):
        B=s.l; order=[]
        for c in B.els: order.append(c)
        rank={'CiComponent':0,'CiPort':1}
        u=B.usage
        for c in list(u): 
            pre=c.get('Prefix')[len(A):]; nums=sorted(s.used.get(pre,()))
            if not nums: u.remove(c); continue
            q=c.find('RefDesPrefixUsage'); 
            for z in list(q): q.remove(z)
            for n in nums: E.SubElement(q,'NumbersUsedVTwo',NumberUsed=str(n+1))
            ms=c.find('MultisectionUsage')
            for z in list(ms): ms.remove(z)
            for (p,n),sec in sorted(s.multi.items()):
                if p!=pre: continue
                it=E.SubElement(ms,'MultisectionItem',NumberOfMultisection=str(n+1)); su=E.SubElement(it,'SectionUsage')
                for k in range(max(sec)+1): E.SubElement(su,'SectionUsageItem',SectionUsed='1' if k in sec else '0')
        x=dump(B.head,B.root); ms14.write(path,x.encode('latin1')); return x
