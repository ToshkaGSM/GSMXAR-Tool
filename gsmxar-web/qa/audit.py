from look import *
from collections import defaultdict, Counter
log={}
with sync_playwright() as pw:
 br=pw.chromium.launch(args=['--mute-audio'])
 for w,h in [(1280,920),(375,812)]:
  p=br.new_page(viewport={'width':w,'height':h}, locale='ru-RU', reduced_motion='reduce')
  e=route_for(p)
  p.goto(origin+'/')
  p.add_script_tag(path=str(ROOT/'qa/a11y/node_modules/axe-core/axe.min.js'))
  p.wait_for_selector('#home-rating')
  p.evaluate('document.fonts.ready')
  for theme in ['dark','light']:
   p.evaluate('theme=>applyTheme(theme==="light")',theme)
   for section in ['home','price','files','reviews','orders','loyalty','modal','board','cart','profile','review']:
    p.evaluate('s=>{for(const el of document.querySelectorAll(".modal-overlay"))if(el.style.display=="flex")closeModal(el.id); if(document.querySelector("#sideDrawer.open"))closeDrawer();cart=[];updateCartUI();switchView(paths[s]?s:"home",false)}',section)
    if section in ('modal','board'):p.click('#inspect-phone')
    if section=='board':p.click('#mode-board')
    if section=='review':p.evaluate('openReviewModal()')
    if section=='profile':p.click('.profile-icon')
    if section=='cart':p.evaluate('()=>{document.querySelector("[data-offer]").click();openCart()}')
    if section=='reviews':p.wait_for_selector('.review-name')
    p.wait_for_timeout(75)
    data=p.evaluate('''async () => {
     const opts={runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']}};
     const {violations} = await axe.run(document,opts);
     return violations.map(v=>[v.id,v.impact,v.nodes.map(n=>[n.target.join(','),n.failureSummary.slice(0,200)])]);
    }''')
    for rule,impact,nodes in data:
     for node,summary in nodes:
      key=theme+' '+rule+' '+node
      log.setdefault(key,{'cases':[],'note':summary})['cases'].append(str(w)+section)
    if data:print(w,theme,section,','.join(d[0] for d in data),flush=True)
   if e:print(e)
  p.close()
 br.close()
(ROOT/'qa/axe.json').write_text(json.dumps(log,indent=2,ensure_ascii=False),'utf8')
print('Findings',len(log))
