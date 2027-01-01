from look import *
from collections import Counter
import itertools
from datetime import datetime
import traceback
sizes=[(320,568),(350,665),(360,800),(375,812),(390,844),(412,915),(430,932),(480,950),(535,810),(540,720),(600,800),(620,900),(621,820),(720,1280),(760,720),(761,985),(768,1024),(810,1080),(820,1180),(844,390),(915,412),(920,960),(960,768),(1020,760),(1021,768),(1024,768),(1060,730),(1100,820),(1180,800),(1199,795),(1200,808),(1280,720),(1366,768),(1440,900),(1536,864),(1690,990),(1920,1080),(2560,1440)]
pages=['home','price','files','reviews','orders','loyalty','modal','board','cart','profile']
def run(browser,backend='chromium'):
    p=browser.new_page(viewport=dict(width=390,height=844),service_workers='block',reduced_motion='reduce',locale='ru-RU')
    e=route_for(p)
    req=[]
    p.on('request',lambda r:req.append(r.url.split('/')[-1])) 
    p.goto(origin+'/')
    if os.getenv('LIGHT'):p.click('#themeBtn')
    p.wait_for_selector('#home-rating:not([hidden])')
    p.evaluate('document.fonts.ready')
    print(backend, 'loaded on home',','.join(r for r in req if r.endswith('.webp')),flush=True)
    assert not [r for r in req if r.startswith('x3-board')]
    bad=Counter()
    for page in pages:
        if page in pages[:6]:
            p.evaluate('v=>switchView(v,false)',page)
            if page=='reviews':p.wait_for_selector('.review-card')
        if page=='modal':p.evaluate("()=>{switchView('home',false);byId('inspect-phone').click()}")
        if page=='board':p.evaluate("byId('mode-board').click()")
        if page=='cart':p.evaluate("()=>{closeModal('phoneModal');switchView('price',false);document.querySelector('[data-service]').click();openCart()}")
        if page=='profile':p.evaluate("()=>{closeModal('cartModal');openGuestDrawer()}")
        issue=0
        for width,height in sizes:
            p.set_viewport_size(dict(width=width,height=height))
            p.evaluate('() => new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(1))))')
            reasons=p.evaluate("""page => {
              const show=el=>!!(el&&el.offsetWidth&&el.offsetHeight&&!el.closest('[inert]'));
              const rect=s=>(typeof s=='string'?document.querySelector(s):s).getBoundingClientRect();
              const w=innerWidth, h=innerHeight, problems=[];
              const check=(test,why)=>{if(!test)problems.push(why)};
              check(document.documentElement.scrollWidth<=w+1,'root overflow');
              const qs='.header-inner,.tabbar,.masthead,.view-section.active :is(h1,h2,.hero-cta,.hero-cta .pill,.list-item,.item-name,.item-info,.rates,.order-btn,.order-top,.review-card,.card,.download-actions,.walkthrough,.tool-band,.review-text,.hero-copy),.footer-inner,.modal-box,.drawer-header';
              for(let el of document.querySelectorAll(qs)) {
                if(!show(el))continue;
                const name=el.id||el.className||el.tagName;
                // The item hover backdrop overhangs its row by 14px. The quantity badge overhangs its button by 5px.
                const overhang=el.matches('.list-item,.card.content')?14:el.matches('.order-btn.added')?5:0;
                check(el.scrollWidth<=el.clientWidth+2+overhang,name+' scroll');
                check(rect(el).x>=-2&&rect(el).right<=w+2,name+' bounds');
              }
              for(const el of document.querySelectorAll('.admin-controls,.admin-controls-flex'))check(!show(el),'admin');
              for(const el of document.querySelectorAll('.topnav a,.tabbar a,.masthead button,.footer-base button')) {
                if(!show(el))continue;
                const b=rect(el);check(b.x>=-1&&b.right<=w+1,'nav outside');
              }
              if (page==='home') {
                const title=rect('.hero h1'),phone=rect('#inspect-phone'), cta=rect('.hero-cta'), sub=rect('.hero-sub');
                const l=parseFloat(getComputedStyle(document.querySelector('.hero h1')).lineHeight);
                check(title.height/l<=2.21,'three lines');
                if(w>760) {
                  check(title.right<phone.left+.054*phone.width,'too close');
                  check(sub.right<=phone.left+.095*phone.width,'sub overlap');
                  check(cta.height<75,'CTA wraps');
                }
                check(Math.abs((phone.left+phone.right)/2-w/2)<3||w>760,'phone centre');
                check(rect('#explode').right<w && rect('#explode').left>=0,'caption clipped');
                check(!!document.querySelector('.specimen img').naturalWidth,'art hidden');
              }
              if (['board','modal'].includes(page)){
                const box=document.querySelector('#phoneModal .modal-box');
                check(box.scrollWidth<=box.clientWidth+1,'modal width');
                check(box.scrollHeight<=box.clientHeight+1,'viewer scroll');
                check(rect('#phoneModal .modal-close').x>rect('.model-top .modal-title').right,'title under X');
                if(page==='board'){
                  let m=rect('.board-plate');
                  for(const node of document.querySelectorAll('.pin')){
                    const a=rect(node);check(a.left>=m.x-2&&a.top>=m.y-2&&a.right<=m.right+2&&a.bottom<=m.bottom+2,'pin position');
                  }
                }
              }
              return problems
            }""",page)
            for problem in set(reasons):
                bad[(page,problem)]+=1
                if bad[(page,problem)]<8:print('issue',page,width,height,problem,flush=True)
                issue+=1
        print(backend,page,len(sizes),'sizes. Issues',issue,flush=True)
    p.close()
    print('Bad',dict(bad),'errors',e,flush=True)
    return 1 if e or bad else 0
if __name__=='__main__':
    with sync_playwright() as pw:
        name=os.getenv('ENGINE','chromium')
        b=getattr(pw,name).launch(args=['--mute-audio'] if name=='chromium' else [])
        result=run(b,name)
        b.close()
    sys.exit(result)
