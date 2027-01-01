from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'site'/'tests'))
from browser_showroom import check,sync_playwright
with sync_playwright() as pw:
 for name in ['firefox','webkit']:
    b=getattr(pw,name).launch()
    try:
        for dimensions in [(1440,900,False),(390,844,True),(320,568,True)]:
            print(name,flush=True)
            check(b,*dimensions)
    finally:b.close()
