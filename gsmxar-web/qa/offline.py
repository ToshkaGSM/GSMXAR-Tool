"""Portable design review. This file and its output never go to Vercel."""
import base64, json, mimetypes, re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
SITE=ROOT/'site'
INPUT=json.loads((ROOT/'data.json').read_text('utf8'))
RATINGS=[r['rating'] for r in json.loads((ROOT/'reviews.json').read_text('utf8')) if not r.get('status') or r['status']=='approved']
ASSETS=SITE/'assets'
def as_url(name):
    p=ASSETS/name
    t={'.woff2':'font/woff2','.webp':'image/webp','.svg':'image/svg+xml'}[p.suffix]
    return 'data:'+t+';base64,'+base64.b64encode(p.read_bytes()).decode('ascii')
def group_data(key):
    groups=[]
    for i,group in enumerate(INPUT[key]):
        g={'id':'group'+str(i),'name':group['name'],'items':[]}
        if group.get('img') and re.fullmatch('[a-z0-9_]+',group['img']):
            g['img']=group['img']
        for k,it in enumerate(group['items']):
            row={k:it[k] for k in ('name','size','price','price_rub') if k in it}
            row['id']='r%d_%d'%(i,k)
            if key=='files':row['url']='https://example.invalid/preview'
            g['items'].append(row)
        groups.append(g)
    return groups
def as_json(value):
    return json.dumps(value,ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c')
data={'site_mode':'work','prices':group_data('prices'),'files':group_data('files')}
header="""<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'none'; img-src data:; font-src data:; base-uri 'none'; form-action 'none'">
<script>
const previewMemory = new Map(), previewStore={getItem:k=>previewMemory.get(k)||null,setItem:(k,v)=>previewMemory.set(k,v),removeItem:k=>previewMemory.delete(k)};
const demoData=DATA;
const demoRatings=SCORES;
const readOnly=()=>cAlert("Это локальный просмотр. Отправка заказов, вход и загрузки доступны на сайте GSMXAR.");
window.fetch=async (url,opts)=>{
    const endpoint=new URL(String(url),'https://example.invalid/').pathname;
    const value={
        '/api/data':demoData,
        '/api/reviews':demoRatings.map(rating=>({rating})),
        '/api/users/social/config':{providers:{}},
        '/api/site-mode':{mode:'work'},
        '/api/wallet':{chips:0,history:[]}
    }[endpoint];
    return new Response(JSON.stringify(value||{detail:'В режиме просмотра запрос не отправлен.'}),{status:value?200:403,headers:{'Content-Type':'application/json'}});
};
document.addEventListener('click',event=>{
    if(event.target.closest('a:not([data-view]):not([href^="#"]),#d-guest-actions,#d-chips-btn,.blank-orders .text-link,#submit-order,#adminBtn,.review-actions,#soundBtn,.music-station,.gate,#d-connections')) {
        event.preventDefault();event.stopImmediatePropagation();readOnly();
    }
},true);
</script>""".replace('DATA',as_json(data)).replace('SCORES',as_json(RATINGS))
html=(SITE/'index.html').read_text('utf8')
html=html.replace('<!--PLAYLIST-->','[]').replace('<head>','<head>\n'+header)
html=re.sub(r'<link rel="preload".+?>','',html)
def embedcss(match):
    css=(ASSETS/match[1]).read_text('utf8')
    css=re.sub(r'url\([\'"]?/assets/([^\'"\)]+)[\'"]?\)',lambda m:'url("'+as_url(m[1])+'")',css)
    css=css.replace('url(/logo.jpg)','url("'+as_url('gsmxar.svg')+'")')
    return '<style>'+css+'</style>'
html=re.sub(r'<link rel="stylesheet" href="/assets/(.+?)">',embedcss,html)
html=re.sub(r'<script src="/assets/([^?"]+)(?:\?[^"]*)?"></script>',lambda m:'<script>\n'+(ASSETS/m[1]).read_text('utf8')+'\n</script>',html)
html=html.replace('localStorage','previewStore')
html=html.replace('location.pathname','(location.hash.slice(1)||"/")').replace("history.pushState(null, '', paths[v])","history.pushState(null,'','#'+paths[v])")
html=re.sub(r'(<a [^>]*data-view="[^"]+"[^>]*href=")/',r'\1#/',html)
html=re.sub(r'(<img [^>]*)srcset="[^"]*" sizes="[^"]*"',r'\1',html)
html=html.replace('/assets/gsmxar.svg',as_url('gsmxar.svg')).replace('/logo.jpg',as_url('gsmxar.svg'))
for asset in ['x3-frame.webp','x3-shield.webp','x3-board.webp','x3-lid.webp']:
    html=html.replace('src="/assets/'+asset+'"','src="'+as_url(asset)+'"')
html=html.replace('async function renderReviews() {',"""async function renderReviews() {
        byId('reviews-container').innerHTML='<div class="empty-state">В локальной версии доступен общий рейтинг. Тексты и фото клиентов остаются на сайте.</div>';
        showroom.feedback(demoRatings.map(rating=>({rating})));
        byId('sort-feedback').hidden=true;
        return;
""")
html=html.replace('<body>','<body>\n<div style="background:var(--panel);color:var(--muted);padding:5px;text-align:center;font-size:12px">Локальный просмотр · заявки и вход отключены</div>')
html=html.replace('<title>GSMXAR', '<title>Просмотр · GSMXAR')
assert not re.search(r'<script src=|\ssrcset=|\ssrc="/assets/|<link rel="stylesheet"',html)
f=ROOT/'GSMXAR-preview.html'
f.write_text(html,'utf8')
print(f.name,f.stat().st_size)
