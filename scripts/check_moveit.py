"""Read back a Move It file made by make_networks.py and report its size, missing node references,
prefab and flag counts, and the places where a line stops.

Usage: python scripts/check_moveit.py "true scale/Wellington railways.xml"
"""
import sys, xml.etree.ElementTree as ET, collections, math
XSI="{http://www.w3.org/2001/XMLSchema-instance}type"
r=ET.parse(sys.argv[1]).getroot()
nodes={}; segs=[]
for s in r.findall("state"):
    t=s.get(XSI); idv=int(s.find("id").text)
    p=s.find("position"); pos=(float(p.find("x").text),float(p.find("y").text),float(p.find("z").text))
    if t=="NodeState":
        nodes[idv & 0xFFFFFF]=dict(pos=pos,flags=s.find("flags").text,prefab=s.find("prefabName").text,
            segs=[int(x.text) for x in s.find("segmentsList")] if s.find("segmentsList") is not None else [])
    else:
        segs.append(dict(id=idv&0xFFFFFF,a=int(s.find("startNodeId").text),b=int(s.find("endNodeId").text),prefab=s.find("prefabName").text))
deg=collections.Counter()
bad=0
for g in segs:
    for n in (g["a"],g["b"]):
        if n not in nodes: bad+=1
        deg[n]+=1
print("nodes",len(nodes),"segs",len(segs),"missing refs",bad)
ends=[n for n in nodes if deg[n]==1]
print("ends",len(ends), "isolated nodes",sum(1 for n in nodes if deg[n]==0))
print("prefabs",collections.Counter(g["prefab"] for g in segs))
print("flags",collections.Counter(nodes[n]["flags"] for n in nodes))
close=[]
for i,a in enumerate(ends):
    for b in ends[i+1:]:
        pa,pb=nodes[a]["pos"],nodes[b]["pos"]
        d=math.hypot(pa[0]-pb[0],pa[2]-pb[2])
        if d<60: close.append((round(d,1),[round(v) for v in pa],[round(v) for v in pb]))
print("end pairs closer than 60 m:",len(close))
for c in sorted(close): print(" ",c)
for n in ends: print(" end",[round(v) for v in nodes[n]["pos"]])
