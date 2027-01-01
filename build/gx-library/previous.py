"""Check archival, public OTA index snapshots to cover additional models and DRAM revisions."""
from pathlib import Path
import concurrent.futures, re, json, urllib.request as u
import stock_data
from pro3 import preloaders as library

here = Path(__file__).parent
repo = "XiaomiFirmwareUpdater/miui-updates-tracker"
codes = set()
works = set()
files = list(stock_data.DEST.glob("*/info.json"))
for path in files:
    d = json.loads(path.read_bytes())
    if not d["files"]: continue
    code = d["codename"].split("_")[0]
    codes.add(code)
    for file in d['files']:
        try:library.table_bytes((path.parent/file['name']).read_bytes())
        except ValueError: continue
        else:works.add(code)


def download(date):
    path = here/f"releases_{date}.yml"
    if not path.is_file():
        api = f"https://api.github.com/repos/{repo}/commits?path=data/latest.yml&per_page=1&until={date}-12-25T00:00:00Z"
        with u.urlopen(u.Request(api,headers={'User-Agent':'GSMXAR-Tool'}),timeout=15) as result:
            resp=json.loads(result.read(2<<20))
        if not resp:
            print("No data",date,flush=True)
            return
        sha=resp[0]['sha']
        assert re.fullmatch('[a-f0-9]{40}',sha)
        print(date,sha,flush=True)
        with u.urlopen(f"https://raw.githubusercontent.com/{repo}/{sha}/data/latest.yml",timeout=30) as f:
            data=f.read(4<<20)
        assert 128<len(data)<4<<20
        path.write_bytes(data)
        path.with_suffix(".commit").write_text(sha)
    stock_data.SOURCE=path
    entries=stock_data.entries()
    print("Index",date,len(entries),len(path.read_bytes()),str(entries[:1])[:210],flush=True)
    return entries


def main(run):
    allcandidate=[]
    for year in (2025,2024,2023,2022,2021,2020):
        try:old=download(year)
        except Exception as exc:
            print(year,type(exc).__name__,str(exc)[:65],flush=True)
            continue
        if not old:continue
        groups={}
        for row in old:
            if not all(x in row for x in ('codename','version','name','link','date')): continue
            code = row["codename"].split("_")[0]
            if code not in codes:continue
            groups.setdefault(code,[]).append(row)
        for group,options in groups.items():
            first=sorted(options,key=lambda row:(row['codename']!=group+'_global',row['codename']!=group,
                                             row['codename']!=group+'_in_global'))[0]
            if group not in works or (group in works and year in (2021,2023,2025)):
                allcandidate.append(first)
    queue=[]
    for x in allcandidate:
        if not x["link"].startswith("https://cdnorg.d.miui.com/"):
            if re.fullmatch(r"https://(?:bigota|hugeota)\.d\.miui\.com/[^?]+\.zip",x["link"]):
                x["link"]="https://cdnorg.d.miui.com/"+x["link"].split("/",3)[-1]
            else:continue
        if x not in queue:queue.append(x)
    print("Public, distinct candidate links",len(queue),flush=True)
    if run and queue:
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            result=list(pool.map(stock_data.process,queue))
        print("Done",len(result), "failed", sum(x.startswith("error") for x in result), flush=True)


if __name__=="__main__":
    import sys
    main(len(sys.argv)>1)
