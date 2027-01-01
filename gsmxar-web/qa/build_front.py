"""Recompose the interface. Input locked to the baseline for this project."""
from pathlib import Path
import re, json, shutil
base=Path('baseline')
out=Path('site')
s=(base/'index.html').read_text('utf8')
ls=s.splitlines()
def span(a,b):
    return '\n'.join(ls[a-1:b])
def repl(a,b):
    global s
    if a not in s:raise Exception('missing: '+a[:75])
    s=s.replace(a,b)
def cut(a,b,value=''):repl(span(a,b),value)
def asset(name,v):
    (out/'assets'/name).write_text(v.strip()+'\n','utf8',newline='\n')
# Keep the server controls, form markup, mode-specific visuals and player wiring.
oldparts=[(701,711),(305,328),(343,361),(383,473),(478,496),(498,576),(727+1,738)]
css='\n'.join('\n'.join(l[8:] if l.startswith('        ') else l for l in span(a,z).splitlines()) for a,z in oldparts)
asset('controls.css',css)
cut(24,740,'''    <link rel="stylesheet" href="/assets/controls.css">
    <link rel="stylesheet" href="/assets/drive.css">
    <link rel="stylesheet" href="/assets/gsmxar.css">
    <link rel="stylesheet" href="/assets/workspace.css">''')
repl('/assets/montserrat-cyrillic.woff2','/assets/manrope.woff2')
repl('<link rel="icon" type="image/jpeg" href="/logo.jpg">','<link rel="icon" type="image/svg+xml" href="/assets/gsmxar.svg">')
repl('#050506','#0b0b0e')
repl('#f7f8fd','#f7f7fa')
symbol='M210 402C210 301 294 219 391 219H686L625 334H405C361 334 325 370 325 415V609C325 654 361 689 405 689H690V559H552L354 594L529 449H805V625C805 726 724 805 625 805H391C290 805 210 723 210 624ZM711 219H761L700 334H649ZM786 219H836L775 334H725Z'
asset('gsmxar.svg',f'<svg viewBox="194 182 660 660" xmlns="http://www.w3.org/2000/svg"><path fill="#9270ff" d="{symbol}"/></svg>')
icons={
'arrow':'M4 12H20M13 5l7 7-7 7',
'up':'M5 19 19 5M6 5h13v13',
'chevron':'m9 6 6 6-6 6',
'down':'m6 9 6 6 6-6',
'add':'M5 12h14M12 5v14',
'close':'m6 6 12 12M6 18 18 6',
'home':'M3 9.7 12 2l9 7.7V20a1 1 0 0 1-1 1h-5V14H9v7H4a1 1 0 0 1-1-1z',
'price':'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z',
'files':'M3 7V5a1 1 0 0 1 1-1h5l2 3h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM3 10h18',
'orders':'M8 5H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2M9 3h6v4H9zM8 12h8M8 16h5',
'loyalty':'M20 20H4V10h16zM3 7h18v4H3zM12 7c-5.3 0-6.3-1.6-6.3-3s1-2.1 2.5-2C10 2 12 5 12 7Zm0 0c5.3 0 6.3-1.6 6.3-3s-1-2.1-2.5-2C14 2 12 5 12 7ZM12 8v12',
'reviews':'M20 12.5c0 4.3-3.6 7.6-8.5 7.6-1.4 0-2.8-.2-4-.7l-4.8 1.4 1.3-4.3a8 8 0 0 1-1.1-4.1C2.9 7.5 6.6 4 11.6 4S20 7.4 20 12.5ZM8.1 12h.2M11.5 12h.2M15 12h.2',
'cart':'M4.6 7.7h14.8l1.1 12a1.2 1.2 0 0 1-1.2 1.3H4.7a1.2 1.2 0 0 1-1.2-1.3zM8.2 9V6a3.8 3.8 0 0 1 7.6 0v3',
'profile':'M4.5 20.5c0-4.5 3.2-7 7.5-7s7.5 2.5 7.5 7M16.2 7A4.2 4.2 0 1 1 7.8 7a4.2 4.2 0 0 1 8.4 0Z',
'download':'M12 3v12m-5-5 5 5 5-5M4 15v4a1.5 1.5 0 0 0 1.5 1.5h13A1.5 1.5 0 0 0 20 19v-4',
'search':'M17.2 10.1a7.1 7.1 0 1 1-14.2 0 7.1 7.1 0 1 1 14.2 0ZM15.2 15.1l5.8 5.8',
'expand':'M3 9V3h6m6 0h6v6m0 6v6h-6M9 21H3v-6',
'layers':'M12 3 2 8l10 5 10-5zM2 12l10 5 10-5M2 16l10 5 10-5',
'music':'M3 10v4m4.5-8v12M12 3v18m4.5-14v10M21 9v6',
'phone':'M7 2h10a1.5 1.5 0 0 1 1.5 1.5v17A1.5 1.5 0 0 1 17 22H7a1.5 1.5 0 0 1-1.5-1.5v-17A1.5 1.5 0 0 1 7 2ZM10 18.5h4',
'unlock':'M8 10V7a4 4 0 0 1 7.9-1M6.5 10h11a1.5 1.5 0 0 1 1.5 1.5v8a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 5 19.5v-8A1.5 1.5 0 0 1 6.5 10ZM12 14v3',
'device':'M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3M2 9h3m-3 6h3m4 4v3m6-3v3m4-13h3m-3 6h3',
'backup':'M3 12a9 9 0 1 0 2.6-6.4L3 8M3 3v5h5m4-1v5l3 2',
'check':'m4 12 5 5L20 6',
'mail':'M3 5h18v14H3zm0 0 9 8 9-8',
'file':'M5 3h9l5 5v13H5zM14 3v6h5M9 13h6m-6 4h4',
'telegram':'M21.8 3.2C21.4 2.9 20.8 3 20 3.3L2.3 10.2c-1.1.4-1.2 1.2-.1 1.6l4.6 1.5 10.9-6.8c.4-.2.8-.1.4.3L9.4 14.7l-.3 4.6c.4 0 .6-.2.9-.5l2.4-2.3 5 3.7c.9.5 1.5.3 1.8-.8l3-14.6c.1-.8 0-1.3-.4-1.6Z',
'star':'m12 1.7 3.1 6.5 7.2 1-5.2 5 1.3 7.1-6.4-3.4-6.4 3.4 1.3-7.1-5.2-5 7.2-1Z'}
def icon(n):
    return f'<svg class="gx-icon" aria-hidden="true"><use href="#g-{n}"/></svg>'
sprites=''.join(f'<symbol id="g-{name}" viewBox="0 0 24 24"><path d="{d}"'+(' stroke="none" fill="currentColor"' if name in ['star','telegram'] else '')+'/></symbol>\n' for name,d in icons.items())
repl('<symbol id="chipIco"',sprites+'<symbol id="chipIco"')
def link(k,label,cls=''):
    p={'price':'services','home':''}.get(k,k)
    return f'<a class="{cls}" data-view="{k}" href="/{p}">{label}</a>'
def tg(text):
    return f'<a class="pill telegram" href="https://t.me/GSM_X_Already" target="_blank" rel="noopener">{icon("telegram")}{text}</a>'
def logo():
    return '<img src="/assets/gsmxar.svg" alt="" width="34" height="34"><span class="brand">GSMXAR</span>'
navitems=['home','price','files','orders','loyalty','reviews']
navigation=''.join(link(k,l,'nav-link') for k,l in zip(navitems,['Главная','Услуги','Файлы','Мои заказы','Бонусы','Отзывы']))
mobile=''.join(link(k,icon(k)+l,'tab-item') for k,l in zip(navitems,['Главная','Услуги','Файлы','Заказы','Бонусы','Отзывы']))
cut(795,850,f'''
<a class="skip-main" href="#content">Перейти к содержанию</a>
<header class="masthead">
    <div class="wrap header-inner">
        <div class="identity">
            <button type="button" id="adminBtn" title="GSMXAR" aria-label="Панель управления"><img src="/assets/gsmxar.svg" width="36" height="36" alt=""></button>
            {link("home","GSMXAR","brand")}
        </div>
        <nav class="topnav" aria-label="Основная навигация">{navigation}</nav>
        <div class="header-controls">
            <button id="soundBtn" class="sound-btn" type="button" onclick="onSoundBtn(event)" title="Включить музыку" aria-label="Включить музыку" aria-pressed="false">
                {icon("music")}<span class="eq" aria-hidden="true"><i></i><i></i><i></i><i></i></span>
            </button>
            {span(814,822)}
            <button type="button" aria-label="Корзина" class="cart-icon" onclick="openCart()" title="Корзина">
                {icon("cart")}<span id="cart-count" class="cart-badge" hidden>0</span>
            </button>
            <button type="button" aria-label="Личный кабинет" class="profile-icon" onclick="handleProfileClick()" title="Личный кабинет">
                {icon("profile")}<span>Кабинет</span>
            </button>
        </div>
    </div>
</header>
<aside id="np" class="np" aria-label="Музыкальный плеер"></aside>
<nav class="tabbar" aria-label="Разделы сайта">{mobile}</nav>
''')
repl('<main style="flex:1;">','<main id="content" tabindex="-1">')
def layers(large=False):
    imgs=[]
    for key in ['frame','shield','lid']:
        opt='loading="lazy"' if large else ('fetchpriority="high"' if key!='shield' else 'loading="lazy"')
        imgs.append(f'<img class="part-{key}" {opt} draggable="false" alt="" width="1760" height="1654" src="/assets/x3-{key}.webp" srcset="/assets/x3-{key}-s.webp 820w, /assets/x3-{key}.webp 1760w" sizes="'+('100vw' if large else '(max-width: 760px) 96vw, (max-width: 1400px) 49vw, 680px')+'">')
    return '<span class="assembly" aria-hidden="true">'+''.join(imgs)+'</span>'
deck=span(866,931)
cut(854,990,f'''
<div id="home-view" class="view-section active">
    <section class="showroom">
        <div class="wrap hero">
            <div class="hero-copy">
                <div class="makers"><i class="brand-bars" aria-hidden="true"></i>Xiaomi <b></b> POCO <b></b> realme <b></b> OnePlus</div>
                <h1>Программный<br>ремонт смартфонов</h1>
                <p class="hero-sub">Поможем, если телефон не включается, завис на логотипе или&nbsp;перестал работать после обновления.</p>
                <div class="hero-cta">
                    <button class="pill pill-solid" data-view="price">Услуги и цены {icon("arrow")}</button>
                    {tg("Написать мастеру")}
                </div>
                <a class="proof" data-view="reviews" href="/reviews" id="home-rating" hidden></a>
            </div>
            <figure class="specimen">
                <div class="blueprint" aria-hidden="true"><i></i><i></i></div>
                <button class="inspect" id="inspect-phone" type="button" aria-label="Рассмотреть устройство POCO X3 Pro" aria-haspopup="dialog">
                    {layers()}
                    <span class="expand">{icon('expand')}</span>
                </button>
                <figcaption>
                    <span>POCO X3 Pro</span>
                    <button type="button" id="explode" aria-pressed="true" aria-label="Разобранный вид">{icon("layers")}<span>Собрать</span></button>
                </figcaption>
            </figure>
        </div>
    </section>
    <section class="wrap shelf" id="home-offers" aria-labelledby="offers">
        <div class="shelf-head">
            <h2 id="offers">Услуги и цены</h2>
            {link('price','Все услуги '+icon('arrow'),'text-link')}
        </div>
        <div class="offer-list" id="offers-list" aria-busy="true">
            <p class="fetching" role="status">Загружаем цены…</p>
        </div>
    </section>
    <section class="wrap download-feature" id="home-download" hidden>
        <div class="tool-band">
            <div class="app-icon">{logo()}</div>
            <div class="tool-name">
                <h2>GSMXAR Tool <span id="tool-release"></span></h2>
                <p>Диагностика Android, работа с ADB, Fastboot и прошивками.</p>
            </div>
            <div class="download-actions">
                <a class="pill" id="tool-direct" target="_blank" rel="noopener">{icon("download")} Скачать для Windows</a>
                {link('files','Все файлы '+icon("chevron"),'text-link')}
            </div>
        </div>
    </section>
    <section class="walkthrough">
        <div class="wrap">
            <h2>Как оформить заказ</h2>
            <ol>
                <li><span>01</span><h3>Выберите услугу</h3><p>Добавьте её в корзину. Если сомневаетесь, <a href="https://t.me/GSM_X_Already" target="_blank" rel="noopener">спросите мастера</a>.</p></li>
                <li><span>02</span><h3>Опишите проблему</h3><p>Укажите модель телефона, что произошло и ваш ник в Telegram. Заказ можно оформить без регистрации.</p></li>
                <li><span>03</span><h3>Дождитесь сообщения</h3><p>Мастер напишет в Telegram и согласует с вами работу. Статус можно проверить в разделе {link('orders','«Мои заказы»')}.</p></li>
            </ol>
        </div>
    </section>
    <section class="wrap studio-end">
        <div class="faq">
            <h2>Частые вопросы</h2>
            <details><summary>Как узнать, подойдёт ли услуга?</summary><p>Напишите модель и опишите, что происходит при включении. Если на экране есть ошибка, приложите её фото в переписке с мастером.</p></details>
            <details><summary>Сохранятся ли данные?</summary><p>Это зависит от состояния телефона и выбранной процедуры. Скажите мастеру до начала работ, если важно сохранить данные. Если телефон доступен, заранее сделайте резервную копию.</p></details>
            <details><summary>За что начисляются бонусы?</summary><p>За каждый одобренный отзыв начисляем 10 чипов. Это 5 ₽ скидки в корзине. Для клиентов с аккаунтом действует {link("loyalty","накопительная скидка")}.</p></details>
            {span(864,864).replace('class="hero-warn"', 'class="return-policy"')}
        </div>
        <div class="music-station">
            <h2>Плеер GSMXAR</h2>
            {deck}
        </div>
    </section>
</div>
''')

def pagehead(h,title,caption,extra=''):
    return f'''<div class="page-head">
    <div><div class="crumb">{link('home','Главная')}{icon('chevron')}{h}</div>
    <h1>{title}</h1>
    <p>{caption}</p></div>{extra}</div>'''
def search(which,label):
    return f'''<label class="find">{icon('search')}<input type="search" class="input-field catalog-search" id="{which}-search" placeholder="{label}" aria-label="{label}" autocomplete="off"></label>'''
cut(995,1000,pagehead('Услуги','Услуги и цены','Выберите до пяти услуг для одного заказа.',search("service","Поиск по услугам и моделям")))
cut(1022,1027,pagehead('Файлы','Файлы','Программы, драйверы и другие загрузки для работы с устройствами.',search("file","Поиск по файлам и папкам")))
cut(1053,1057,pagehead('Заказы','Мои заказы','Здесь можно проверить статус и посмотреть историю заказов.'))
cut(1067,1097,pagehead('Бонусы','Бонусы и скидки','Войдите через Telegram, чтобы накапливать скидку за выполненные заказы.')+f'''
    <div class="loyalty-grid">
        <div>
            <div class="member-card">
                <div>{logo()}</div><div class="discount-label" id="benefit-label">Ваша скидка</div>
                <strong id="personal-rate">0%</strong>
                <div id="benefit-level">Старт</div>
            </div>
            <button type="button" class="pill account-link" onclick="handleProfileClick()">{icon("profile")} Личный кабинет {icon("arrow")}</button>
        </div>
        <div class="rates">
            <h2>Как растёт скидка</h2>
            <table><thead><tr><th>Уровень</th><th>Сумма заказов</th><th>Скидка</th></tr></thead>
            <tbody>{''.join('<tr><th scope="row">'+name+'</th><td>'+amount+' ₽</td><td>'+str(j*5)+'%</td></tr>' for j,(name,amount) in enumerate(zip(['Старт','Уровень 1','Уровень 2','Уровень 3','Уровень 4'],['до 1 000','от 1 000','от 2 500','от 5 000','от 10 000'])))}</tbody></table>
            <p class="expiry">Через 30 дней после последнего выполненного заказа скидка и сумма покупок обнуляются.</p>
            <h3><svg class="chip-ico"><use href="#chipIco"/></svg> Бонусные чипы</h3>
            <p>За каждый одобренный отзыв начисляем 10 чипов. Ими можно оплатить часть следующего заказа. 10 чипов дают 5 ₽ скидки.</p>
            {link("reviews","Перейти к отзывам "+icon("arrow"),"text-link")}
        </div>
    </div>''')
cut(1104,1114,pagehead('Отзывы','Отзывы клиентов','Читайте о работе мастеров и делитесь своим опытом.',f'''
    <div class="review-actions">
        <a href="https://t.me/death_otziv" target="_blank" rel="noopener" class="pill">{icon('telegram')}В Telegram</a>
        <button class="pill pill-solid" onclick="openReviewModal()">{icon("add")}Оставить отзыв</button>
    </div>''')+'''
    <div class="reviews-bar" id="reviews-bar" hidden>
        <span id="score"></span>
        <label><span class="sr-only">Порядок отзывов</span>
            <select id="sort-feedback">
                <option value="recent">Сначала новые</option><option value="best">Высокая оценка</option><option value="low">Низкая оценка</option>
            </select>
        </label>
    </div>''')
cut(1122,1153,f'''
<footer>
    <div class="wrap footer-inner">
        <div>
            {link("home",logo(),"footer-brand")}
            <p>Программный ремонт смартфонов</p>
        </div>
        <nav class="footer-links" aria-label="Ссылки в подвале">
            {''.join(link(k,l) for k,l in zip(navitems,['Главная','Услуги и цены','Файлы','Мои заказы','Бонусы','Отзывы']))}
        </nav>
        <div class="footer-contacts">
            <div class="contact-label">Связаться с мастером</div>
            <a href="https://t.me/GSM_X_Already" target="_blank" rel="noopener">{icon("telegram")}@GSM_X_Already</a>
            <a href="https://t.me/antoshkagsm" target="_blank" rel="noopener">{icon("telegram")}@antoshkagsm</a>
            <a href="mailto:gsmxar@gmail.com">{icon("mail")}gsmxar@gmail.com</a>
        </div>
    </div>
    <div class="wrap footer-base">© <span id="year"></span> GSMXAR <button id="to-top" type="button">Наверх {icon("arrow")}</button></div>
</footer>
<div id="basket-dock" hidden>
    <button class="pill pill-solid" type="button" onclick="openCart()">{icon('cart')}<span id="basket-label">Корзина</span><strong id="basket-sum"></strong>{icon('arrow')}</button>
</div>
<div class="sr-only" role="status" id="cart-note"></div>
<div class="modal-overlay" id="phoneModal">
    <div class="modal-box">
        <button type="button" aria-label="Закрыть" class="modal-close" onclick="closeModal('phoneModal')">{icon('close')}</button>
        <div class="modal-title">POCO X3 Pro</div>
        <div class="viewer">
            <div class="blueprint" aria-hidden="true"><i></i><i></i></div>
            {layers(True)}
        </div>
        <div class="viewer-controls">
            <label for="assembly-range">Сборка</label>
            <input id="assembly-range" type="range" min="0" max="100" step="1" value="100" aria-label="Расстояние между деталями">
            <span>Разборка</span>
        </div>
        <p>Сдвигайте ползунок, чтобы рассмотреть плату, накладку NFC и заднюю крышку.</p>
    </div>
</div>''')
repl('<div id="cart-items" class="cart-list"></div>',f'''<div id="cart-empty" hidden><div class="big-icon">{icon("cart")}</div>
            <h3>В корзине пока пусто</h3><p>Добавьте услуги, чтобы увидеть стоимость заказа с учётом скидок.</p>
            <button type="button" class="pill pill-solid" data-view="price">Выбрать услугу {icon("arrow")}</button></div>
            <div id="cart-items" class="cart-list"></div>''')
repl('<span class="material-symbols-outlined modal-close" style="position:static;" onclick="closeDrawer()">close</span>','<button type="button" aria-label="Закрыть" class="modal-close" style="position:static;" onclick="closeDrawer()">'+icon('close')+'</button>')
s=re.sub(r'<span class="modal-close" ([^>]+)>✕</span>',lambda m:'<button type="button" aria-label="Закрыть" class="modal-close" '+m[1]+'>'+icon('close')+'</button>',s)
# Keep primary admin action first for existing keyboard checks
repl('id="adminLoginModal"><div class="modal-box"><button type="button" aria-label="Закрыть" class="modal-close" onclick="closeModal(\'adminLoginModal\')">'+icon('close')+'</button>','id="adminLoginModal"><div class="modal-box">')
line=next(l for l in s.splitlines() if 'id="adminLoginModal"' in l)
newclose='<button type="button" aria-label="Закрыть" class="modal-close" onclick="closeModal(\'adminLoginModal\')">'+icon('close')+'</button>'
repl(line,line.replace('</button></div></div>','</button>'+newclose+'</div></div>'))
repl('<div class="side-drawer" id="sideDrawer">','<div class="side-drawer" id="sideDrawer" role="dialog" aria-modal="true" aria-label="Личный кабинет" inert>')
repl('<script src="/assets/checkout.js"></script>','<script src="/assets/showroom.js"></script>\n<script src="/assets/checkout.js?v=3"></script>')
repl("themeBtn.setAttribute('aria-pressed', String(light));","themeBtn.setAttribute('aria-pressed', String(light));\n        themeBtn.setAttribute('aria-label', light ? 'Включить тёмную тему' : 'Включить светлую тему');")
cut(1353,1358)
cut(1522,1523,'        showroom.catalogue();')
cut(1560,1573)
repl("if (v === 'home') setTimeout(initScrollAnimations, 60);","showroom.view(v);")
repl("window.scrollTo({ top: 0, behavior: 'smooth' });","window.scrollTo({ top: 0, behavior: 'instant' });")
repl("byId('drawerOverlay').style.display = 'block';", "byId('sideDrawer').inert=false; byId('drawerOverlay').style.display = 'block';")
repl("document.getElementById('drawerOverlay').style.display = 'block';", "byId('sideDrawer').inert=false; document.getElementById('drawerOverlay').style.display = 'block';")
repl("function closeDrawer() {", "function closeDrawer() { byId('sideDrawer').inert=true;")
repl('    routeView();\n    initData();','    showroom.setup();\n    routeView();\n    initData();')
repl("const data = await apiCall('/data');", "const data = await apiCall('/data', 'GET', null, true);\n        showroom.connection(Boolean(data));")
repl("if (locked && !was) {","if (locked && !was) {\n            closeDrawer();")
repl("class=\"order-btn\" data-service=", "type=\"button\" class=\"order-btn\" data-service=")
repl('>+ В заказ</button>','>'+icon('add')+'<span>В заказ</span></button>')
repl("""<span class="material-symbols-outlined">download</span></a>""",icon('download')+'<span>Скачать</span></a>')
repl('target="_blank" class="action-btn dl-btn"', 'target="_blank" rel="noopener" class="action-btn dl-btn"')
repl(span(1558,1558)+'\n\n\n',span(1558,1558)+'\n\n\n') if False else None
repl('function renderCatalog() {','function renderCatalog() {')
repl(span(1555,1558),span(1555,1557)+'        showroom.list();\n    }')
repl('    function openModal(id) { document.getElementById(id).style.display = \'flex\'; syncScrollLock(); }',"""    function openModal(id) { showroom.open(id); syncScrollLock(); }""")
repl("document.getElementById(id).style.display = 'none'; syncScrollLock(); }","showroom.close(id); syncScrollLock(); }")
repl('if (!currentUser && !tg) { container.innerHTML = "<div class=\'empty-state\'>Вы ещё не делали заказов</div>"; return; }','if (!currentUser && !tg) { showroom.noOrders(container); return; }')
repl('if (!res.length) { container.innerHTML = "<div class=\'empty-state\'>Список заказов пуст</div>"; return; }','if (!res.length) { showroom.noOrders(container); return; }')
repl("if (!res || !res.length) { container.innerHTML = '<div class=\"empty-state\">Отзывов пока нет. Будьте первыми!</div>'; return; }","showroom.feedback(res);\n        if (!res || !res.length) { container.innerHTML = '<div class=\"empty-state\">'+(res?'Отзывов пока нет. Будьте первыми!':'Не удалось загрузить отзывы')+'</div>'; return; }")
repl('let html = ' + chr(96) + '<div class="card review-card">', 'let html = ' + chr(96) + '<article class="card review-card" data-score="\x24{rating}" data-date="\x24{Number(r.date)||0}">')
repl(span(2168,2170),span(2168,2170).replace('</div>', '</article>')+'\n        showroom.sortReviews();')
repl("class=\"review-photo\" loading=\"lazy\"",'class="review-photo" alt="Фото из отзыва" loading="lazy"')
repl("class=\"review-stars\">","class=\"review-stars\" aria-label=\"Оценка \x24{rating} из 5\">")
cut(2199,2207,"""        if (ev.key === 'Escape') { showroom.escape(); return; }
        if (ev.key === 'Tab') { showroom.trap(ev); return; }
        if (ev.key !== 'Enter' || ev.target.closest('button,a,textarea,select,[contenteditable]')) return;
        if (byId('customUiModal').style.display === 'flex') { byId('c-ui-ok').click(); return; }
        if (byId('adminLoginModal').style.display === 'flex') handleAdminAuth();
    });""")
(out/'index.html').write_text(s,'utf8',newline='\n')
checkout=(base/'assets/checkout.js').read_text('utf8')
checkout=checkout.replace("byId('cart-total-final').textContent = rubles(quote.total);","byId('cart-total-final').textContent = rubles(quote.total);\n    showroom.cartChanged(quote);")
asset('checkout.js',checkout)
