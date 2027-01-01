from pathlib import Path
from playwright.sync_api import sync_playwright
from urllib.parse import urlparse
import json,sys,os
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'renders'
origin="http://localhost"
def route_for(page,name='site',live=False):
    base=ROOT/name
    data=json.loads((ROOT/'data.json').read_text('utf8'))
    rev=json.loads((ROOT/'reviews.json').read_text('utf8'))
    errors=[]
    page.on('pageerror',lambda e: errors.append(str(e)))
    def route(r):
        url=urlparse(r.request.url)
        if url.hostname=='localhost' and r.request.method=='GET':
            path=url.path
            if path in ('/','/services','/files','/reviews','/orders','/loyalty'):
                html=(base/'index.html').read_text('utf8').replace('<!--PLAYLIST-->','[]')
                return r.fulfill(body=html,content_type='text/html; charset=utf-8')
            f=base/("logo.png" if path=="/logo.jpg" else path.lstrip('/'))
            if f.resolve().is_relative_to(base.resolve()) and f.is_file():return r.fulfill(path=f)
        if url.hostname=='gsmxar.online':
            v={'/api/data':data,'/api/reviews':rev,'/api/orders/mine':[]}.get(url.path,{'chips':0,'balance':0,'history':[],'spent':0,'orders':0})
            if '/uploads/' in url.path:return r.abort()
            return r.fulfill(json=v,headers={'Access-Control-Allow-Origin':'*','Access-Control-Allow-Methods':'GET, POST, OPTIONS','Access-Control-Allow-Headers':'*'})
        return r.abort()
    page.route('**/*',route)
    page.set_default_timeout(3700)
    return errors
def render():
    base=sys.argv[1]
    screens=sys.argv[2].split(',')
    tag=sys.argv[3]
    routes=sys.argv[4:] or ['home']
    with sync_playwright() as pw:
        browser=pw.chromium.launch(args=['--mute-audio'])
        for wh in screens:
            w,h=map(int,wh.split('x'))
            p=browser.new_page(viewport={'width':w,'height':h},device_scale_factor=float(os.getenv('DPR',1)),
                   is_mobile=w<768,has_touch=w<768,service_workers='block',reduced_motion=os.getenv('REDUCED','reduce'),locale='ru-RU')
            e=route_for(p,base)
            p.goto(origin+'/')
            p.evaluate('document.fonts.ready')
            if os.getenv('LIGHT'):p.click('#themeBtn')
            if os.getenv('ADMIN'):p.evaluate('()=>{isAdmin=true;renderAll()}')
            for route in routes:
                p.evaluate('()=>{for(const el of document.querySelectorAll(".modal-overlay")) if(el.style.display=="flex")closeModal(el.id); if(document.querySelector("#sideDrawer.open"))closeDrawer()}')
                p.evaluate('(r)=>switchView(r,false)',route.split('-')[0])
                p.evaluate('()=>{window.scrollTo({top:0,behavior:"instant"}); document.querySelectorAll(".reveal").forEach(i=>i.classList.add("show"))}')
                if '-' in route:
                    action=route.split('-')[1]
                    if action=='profile': p.click('.profile-icon')
                    elif action=='checkout':
                        p.locator('.order-btn').first.click()
                        p.click('.cart-icon')
                    elif action=='case':p.click('#inspect-phone')
                    elif action=='closed':p.click('#explode')
                    elif action=='board':
                        p.click('#inspect-phone')
                        p.click('#mode-board')
                    elif action=='part':
                        p.click('#inspect-phone')
                        p.locator('#assembly-range').fill('45')
                    elif action=='cart':p.click('.cart-icon')
                    elif action=='add':
                        p.locator('.order-btn').first.click()
                    elif action=='review': p.evaluate('openReviewModal()')
                    elif action=='modes':p.click('#siteModeChip')
                    elif action=='maint': p.evaluate("()=>{isAdmin=false;renderAll();setSiteMode('maintenance')}")
                    elif action=='off':p.evaluate("()=>{isAdmin=false;renderAll();setSiteMode('off')}")
                    elif action=='music':p.evaluate('document.querySelector("#deck").scrollIntoView({block:"center"})')
                    elif action.isdigit():p.evaluate('(y)=>window.scrollTo({top:y,behavior:"instant"})',int(action))
                p.evaluate('()=>document.fonts.ready')
                p.wait_for_timeout(int(os.getenv('DELAY',320)))
                if os.getenv("SHOW"):p.evaluate('document.querySelectorAll(".reveal").forEach(i=>i.classList.add("show"))')
                p.screenshot(path=OUT/f'{tag}-{w}-{route}.png',full_page=bool(os.getenv("FULL")),animations='disabled')
                m=p.evaluate('()=>[document.documentElement.scrollWidth,document.documentElement.scrollHeight]')
                print(wh,route,m,str(e)[:250],flush=True)
            p.close()
        browser.close()
if __name__=="__main__":render()
