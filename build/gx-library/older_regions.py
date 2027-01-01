from previous import download, here, stock_data, codes, concurrent, json, re
from urllib.parse import urlsplit
import urllib.request as u
from pathlib import Path
import time
from datetime import datetime
import sys
import contextlib

def load_year(year):
    if year==2024 and not (here/"releases_2024.yml").exists():
        for date in ("2024-12-19","2025-01-03","2024-11-30"):
            try:
                url=f"https://api.github.com/repos/XiaomiFirmwareUpdater/miui-updates-tracker/commits?per_page=1&until={date}T00:00:00Z"
                with u.urlopen(url,timeout=20) as req:
                    pin=json.loads(req.read(1<<20))[0]['sha']
                assert re.fullmatch(r"[a-f0-9]{40}",pin)
                with u.urlopen(f"https://raw.githubusercontent.com/XiaomiFirmwareUpdater/miui-updates-tracker/{pin}/data/latest.yml",timeout=30) as f:
                    data=f.read(4<<20)
                assert 128<len(data)<4<<20
                (here/"releases_2024.yml").write_bytes(data)
                (here/"releases_2024.commit").write_text(pin)
                break
            except Exception as e:
                print(date,type(e).__name__,flush=True)
    return download(year)

rows={}
for year in range(2020,2026):
    try:v=load_year(year)
    except Exception as ex:
        print("No files",year,str(ex)[:90],flush=True)
        continue
    for row in v:
        if not all(x in row for x in ('codename','version','name','link','date')): continue
        if row["codename"].split("_")[0] not in codes:continue
        if not row["link"].startswith("https://cdnorg.d.miui.com/"):
            if re.fullmatch(r"https://(?:bigota|hugeota)\.d\.miui\.com/[^?]+\.zip",row["link"]):
                row["link"]="https://cdnorg.d.miui.com/"+row["link"].split("/",3)[-1]
            else:continue
        path=stock_data.DEST/(row["codename"]+"--"+row["version"])
        if not (path/"info.json").is_file():rows[path.name]=row
print("Archive checks",len(rows),flush=True)
with concurrent.futures.ThreadPoolExecutor(4) as pool:
    finals=list(pool.map(stock_data.process,rows.values()))
print("Result",len(finals), sum(s.startswith("error") for s in finals),flush=True)
