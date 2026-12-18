from probeStoreQuery import *
from legacySearch import fetch_page
from compareStoreQuery import normalize
from statistics import median
from pathlib import Path

def unique(rows):
    return list(dict.fromkeys(rows))

def compare(reference, candidate):
    order={a:i for i,a in enumerate(candidate)}
    result={}
    for n in (10,40,100,200,500,1000):
        top=reference[:n]
        delta=[abs(order[a]-i) for i,a in enumerate(top) if a in order and order[a]<n]
        result[n]=dict(overlap=len(delta),exact=delta.count(0),median_move=median(delta) if delta else None)
    return result

def main():
    out=ROOT/'popularity'
    out.mkdir(parents=True,exist_ok=True)
    names={}
    search=[]
    with requests.Session() as session:
        for offset in range(0,1000,100):
            if offset: time.sleep(1)
            _,_,games=fetch_page(session,offset)
            for g in games:
                names[g["appid"]]=g["title"]
                search.append(g["appid"])
        search=unique(search)
        print("Search",len(search),[names[x] for x in search[:10]],flush=True)
        orders={"search":search}
        for sort in (10,11):
            time.sleep(1)
            page=query(session,0,1000,sort,content_descriptors_excluded=[3,4])
            validate(page,0,1000)
            games=[normalize(i,n) for n,i in enumerate(page["store_items"],1)]
            names.update({g["appid"]:g["title"] for g in games if g})
            orders[str(sort)]=unique(g["appid"] for g in games if g)
    old=json.loads((ROOT.parent/"sales.json").read_text(encoding="utf8"))["games"]
    orders["review_count"]=[g["appid"] for g in sorted(old,key=lambda x:x["review_count"],reverse=True)[:1000]]
    names.update({g["appid"]:g["title"] for g in old})
    report={}
    for label,ids in orders.items():
        report[label]=dict(top=[names[a] for a in ids[:10]],metrics=compare(search,ids),ids=ids)
        if label!="search": print(label,report[label]["top"],report[label]["metrics"])
    (out/"ranking.json").write_text(json.dumps(report,indent=2),encoding="utf8")

if __name__=="__main__":
    main()
