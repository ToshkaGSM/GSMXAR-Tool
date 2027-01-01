from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'renders'

def visit(b,w,h):
    p=b.new_page(viewport=dict(width=w,height=h),is_mobile=w<768,has_touch=w<768,
                 service_workers='block',locale='ru-RU',reduced_motion='no-preference')
    p.set_default_timeout(12000)
    js,denied,bad=[],[],[]
    p.on('pageerror',lambda e:js.append(str(e)))
    def handle(r):
        req=r.request
        u=urlparse(req.url)
        if u.scheme=='https' and u.hostname in ('www.gsmxar.ru','gsmxar.ru') and req.method=='GET' and not u.path.startswith('/music/'):
            return r.continue_()
        if u.hostname=='gsmxar.online' and u.scheme=='https':
            if u.path in ('/api/data','/api/reviews','/api/site-mode','/api/users/social/config') and req.method in ('GET','OPTIONS'):
                return r.continue_()
            if u.path=='/api/wallet':
                return r.fulfill(json={'chips':0,'history':[]},headers={'Access-Control-Allow-Origin':'*','Access-Control-Allow-Methods':'POST, OPTIONS','Access-Control-Allow-Headers':'*'})
            if u.path.startswith('/api/uploads/') and req.method=='GET' and req.resource_type=='image':
                return r.abort()
        denied.append([u.hostname,u.path,req.method])
        return r.abort()
    def response(res):
        if res.status>=400:bad.append([urlparse(res.url).path,res.status])
    p.on('response',response)
    p.route('**/*',handle)
    p.goto('https://www.gsmxar.ru/',wait_until='domcontentloaded')
    p.wait_for_selector('#home-rating')
    p.wait_for_function('document.querySelectorAll(".offer").length > 0')
    p.evaluate('async ()=>{await document.fonts.ready;await Promise.all([...document.querySelectorAll(".specimen img")].map(e=>e.decode()))}')
    p.wait_for_timeout(1490)
    assert p.locator('#tool-release').inner_text()
    assert p.evaluate("document.documentElement.scrollWidth===innerWidth")
    print('Home', w, p.title(), p.inner_text('#home-rating').replace('\n',' '),p.inner_text('#tool-release'),flush=True)
    p.screenshot(path=OUT/f'live-{w}.png')
    p.click('#explode')
    p.wait_for_function("document.querySelector('.specimen .assembly').style.getPropertyValue('--shift')==='14.0210%'")
    p.screenshot(path=OUT/f'live-{w}-closed.png')
    p.click('#inspect-phone')
    assert p.input_value('#assembly-range')=='0'
    p.click('[data-aperture="100"]')
    p.wait_for_function("document.querySelector('#assembly-range').value==='100'")
    p.click('#mode-board')
    p.locator('.board-plate img').evaluate("i=>i.decode()")
    p.wait_for_timeout(330)
    p.screenshot(path=OUT/f'live-{w}-board.png')
    for dot in (2,1,3,0):p.locator('.pin').nth(dot).click()
    p.keyboard.press('Escape')
    p.click('.hero-cta [data-view="price"]')
    p.wait_for_selector('#price-view.active')
    assert p.url=='https://www.gsmxar.ru/services'
    count=p.locator('#services-container .list-item').count()
    p.fill('#service-search','прошив')
    assert 0 < p.locator('#services-container .list-item').count() <= count
    p.fill('#service-search','')
    p.locator('button[data-service]').first.click()
    p.wait_for_selector('#basket-dock button')
    p.click('#basket-dock button')
    p.wait_for_selector('.cart-row')
    assert p.inner_text('#cart-total-final')!='0'
    p.click('.cart-row .icon-action')
    p.wait_for_selector('#cart-empty')
    p.keyboard.press('Escape')
    def nav(v):
        p.click(':is(.tabbar,.topnav) [data-view="'+v+'"]:visible')
        p.wait_for_selector('#'+v+'-view.active')
        p.wait_for_timeout(450)
        assert p.evaluate("document.documentElement.scrollWidth===innerWidth")
    nav('files')
    assert p.locator('.dl-btn').count() > 0
    nav('loyalty')
    nav('orders')
    assert p.is_visible('.blank-orders')
    nav('reviews')
    p.wait_for_selector('.review-name')
    p.select_option('#sort-feedback','low')
    nav('home')
    p.click('#themeBtn')
    p.wait_for_timeout(475)
    p.screenshot(path=OUT/f'live-{w}-light.png')
    print(w,'services',count,'JS',js,'blocked',denied,'HTTP errors',bad,flush=True)
    assert not js and not denied and not bad
    p.close()

if __name__=='__main__':
    with sync_playwright() as pw:
        b=pw.chromium.launch(args=['--mute-audio'])
        for wh in [(1440,900),(390,844)]:visit(b,*wh)
        b.close()
