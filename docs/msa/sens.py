import json,itertools,subprocess,sys,collections
runs=[]
for vocab,vname in [("schemaOrgTree.jsonld","Schema.org"),("gym_vocab.json","Gym vocabulary")]:
    for level in (1,2,3):
        for th in (0.0,0.3):
            if vname=="Gym vocabulary" and level==3: continue
            subprocess.run([sys.executable,"-I","baresi.py","openapi.json",vocab,"stoplist.txt",str(level),str(th)],check=True,capture_output=True)
            R=json.load(open(f"openapi_baresi_L{level}.json"))
            tp=fp=fn=0
            for a,b in itertools.combinations(R,2):
                sp=a['group']==b['group']; sg=a['tag']==b['tag']
                tp+=sp and sg; fp+=sp and not sg; fn+=sg and not sp
            g=collections.defaultdict(list)
            for r in R: g[r['group']].append(r['tag'])
            acc=sum(collections.Counter(v).most_common(1)[0][1] for v in g.values())/len(R)
            unm=sum(1 for r in R if r['group'] in (None,'N/A'))
            P=tp/(tp+fp) if tp+fp else 0; Rc=tp/(tp+fn) if tp+fn else 0; F=2*P*Rc/(P+Rc) if P+Rc else 0
            runs.append(dict(vocab=vname,level=level,threshold=th,services=len(g),unmapped=unm,precision=round(P,2),recall=round(Rc,2),f1=round(F,2),majority=round(acc,2)))
            json.dump(R,open(f"r_{'schema' if vname=='Schema.org' else 'gym'}_L{level}_t{th}.json","w"),indent=1)
json.dump(runs,open("sensitivity.json","w"),indent=1)
print("| Vocabulary | Level | Threshold | Services | Unmapped ops | Precision | Recall | F1 | Ops in majority group |")
print("|---|---|---|---|---|---|---|---|---|")
for r in runs: print(f"| {r['vocab']} | {r['level']} | {r['threshold']} | {r['services']} | {r['unmapped']} | {r['precision']} | {r['recall']} | {r['f1']} | {r['majority']:.0%} |")
