/* Storefront interactions. Pricing, authentication and order submission remain in their own modules. */
const showroom = (() => {
    'use strict';
    const $ = (selector, root = document) => root.querySelector(selector);
    const all = (selector, root = document) => Array.from(root.querySelectorAll(selector));
    const icon = key => `<svg class="gx-icon" aria-hidden="true"><use href="#g-${key}"></use></svg>`;
    const motion = matchMedia('(prefers-reduced-motion: reduce)');
    const openers = new Map();
    const overlays = [];
    let failed = false, didLoad = false, previousCount = 0, ratingRequest = null;
    const countLabel = (n, a, b, c) => n + ' ' + ((n%100 >= 11 && n%100 <= 14) ? c :
        (n%10 === 1 ? a : n%10 >= 2 && n%10 <= 4 ? b : c));
    const focusable = el => all('a[href],button:not(:disabled),input:not(:disabled),textarea:not(:disabled),select,summary,[tabindex="0"]', el)
        .filter(node => node.getClientRects().length && !node.closest('[inert]'));
    const topDialog = () => overlays.filter(el => el.style.display === 'flex').at(-1)
        || $('#sideDrawer.open');
    function open(id) {
        const el = byId(id);
        if (!el) return;
        if (!openers.has(el)) openers.set(el, document.activeElement);
        const index = overlays.indexOf(el);
        if (index >= 0) overlays.splice(index, 1);
        overlays.push(el);
        el.style.display = 'flex';
        $('.modal-box',el).scrollTop = 0;
        requestAnimationFrame(() => {
            if (topDialog() !== el || el.contains(document.activeElement)) return;
            const target = id === 'customUiModal' && byId('c-ui-input').getClientRects().length ?
                byId('c-ui-input') : $('.modal-box',el);
            target.focus({preventScroll:true});
        });
    }
    function close(id) {
        const el = byId(id);
        if (!el) return;
        el.style.display = 'none';
        const index = overlays.indexOf(el);
        if (index >= 0) overlays.splice(index, 1);
        const trigger = openers.get(el);
        openers.delete(el);
        if (trigger?.isConnected && !trigger.closest('[inert]') && trigger.getClientRects().length) {
            trigger.focus({preventScroll:true});
        }
    }
    function drawer(visible) {
        const panel = byId('sideDrawer');
        const trigger = $('.profile-icon');
        trigger.setAttribute('aria-expanded',String(visible));
        panel.inert=!visible;
        byId('drawerOverlay').style.display = visible?'block':'none';
        panel.classList.toggle('open',visible);
        syncScrollLock();
        if (visible) {
            panel.scrollTop = 0;
            $('.modal-close',panel).focus({preventScroll:true});
        } else if (!topDialog()) {
            trigger.focus({preventScroll:true});
        }
    }
    function escape() {
        const el = topDialog();
        if (!el || el.inert) return;
        if (el.id === 'sideDrawer') closeDrawer();
        else if (el.id === 'customUiModal' && byId('c-ui-cancel').getClientRects().length) byId('c-ui-cancel').click();
        else closeModal(el.id);
    }
    function trap(event) {
        const el = topDialog();
        if (!el) return;
        const items = focusable(el);
        const here = items.indexOf(document.activeElement);
        if (items.length && (here < 0 || (event.shiftKey ? here === 0 : here === items.length - 1))) {
            event.preventDefault();
            items[event.shiftKey ? items.length - 1 : 0].focus();
        }
    }
    // Orthographic camera. All distances are percentages of the original render height.
    // 58 mm * cos(32.8°) / 185 mm * 1760 / 1654 = 28.042% projected full lift.
    const halfLift=14.021;
    const clamp=n=>Math.max(0, Math.min(1,n));
    function unfold(node, value) {
        const t=clamp(Number(value)/100);
        // Keep the NFC carrier seated on the board until the back is clear.
        const carrier=clamp((t-.35)/.56);
        node.style.setProperty('--shift', ((1-t)*halfLift).toFixed(4)+'%');
        node.style.setProperty('--brace', (halfLift*((1-t)-.84*(1-carrier))).toFixed(4)+'%');
        node.style.setProperty('--shield', clamp((.94-t)/.21).toFixed(3));
    }
    function motionController(node,range) {
        let frame=0, position=100;
        function draw(value) {
            position=value;
            unfold(node, value);
            if (range) {
                range.value=String(Math.round(value));
                range.setAttribute('aria-valuetext', Math.round(value)+'% разборки');
            }
        }
        return function to(target,ms=0) {
            cancelAnimationFrame(frame);
            if (!ms || motion.matches || position===target) return draw(target);
            const start=performance.now(),from=position;
            function tick(now) {
                const f=clamp((now-start)/ms);
                const eased=f*f*(3-2*f);
                draw(from+(target-from)*eased);
                if (f<1) frame=requestAnimationFrame(tick);
            }
            frame=requestAnimationFrame(tick);
        };
    }
    function setupModel() {
        const phone=$('.specimen .assembly'), preview=$('.viewer .assembly');
        const button=byId('explode'), slider=byId('assembly-range');
        const hero=motionController(phone), viewer=motionController(preview,slider);
        const info=[
            ["Блок камер","Четыре тыльные камеры и вспышка видны через общий вырез в крышке."],
            ["Системная плата","Здесь находятся процессор и память. Сверху плату закрывает накладка с антенной NFC."],
            ["Аккумулятор","Основную часть корпуса занимает батарея BN57 ёмкостью 5160 мА·ч."],
            ["Межплатный шлейф","Шлейф проходит поверх аккумулятора и соединяет системную плату с нижней платой USB‑C."]
        ];
        let selected=0, interacted=false;
        const pins=all('#board-screen .pin');
        function focusPart(index) {
            selected=(index+pins.length)%pins.length;
            pins.forEach((pin,i)=>pin.setAttribute('aria-pressed',String(i===selected)));
            byId('part-title').textContent=info[selected][0];
            byId('part-caption').textContent=info[selected][1];
        }
        function changeMode(board) {
            byId('mode-board').setAttribute('aria-pressed',String(board));
            byId('mode-assembly').setAttribute('aria-pressed',String(!board));
            byId('assembly-screen').hidden=board;
            byId('board-screen').hidden=!board;
            $('#phoneModal .modal-box').scrollTop=0;
        }
        pins.forEach((p,i)=>p.addEventListener('click',()=>focusPart(i)));
        $('.board-next').addEventListener('click',()=>focusPart(selected+1));
        $('.board-prev').addEventListener('click',()=>focusPart(selected-1));
        byId('mode-board').addEventListener('click',()=>changeMode(true));
        byId('mode-assembly').addEventListener('click',()=>changeMode(false));
        focusPart(0);
        function set(open,ms) {
            button.setAttribute('aria-pressed',String(open));
            $('span',button).textContent=open?'Собрать':'Разобрать';
            button.setAttribute('aria-label',(open?'Собрать':'Разобрать')+' POCO X3 Pro');
            hero(open?100:0,ms);
        }
        const isOpen=()=>button.getAttribute('aria-pressed')==='true';
        set(true,0);
        button.addEventListener('click',()=>{
            interacted=true;
            set(!isOpen(),810);
        });
        byId('inspect-phone').addEventListener('click',()=>{
            interacted=true;
            changeMode(false);
            viewer(isOpen()?100:0);
            openModal('phoneModal');
            slider.focus({preventScroll:true});
        });
        for (const end of all('[data-aperture]')) {
            end.addEventListener('click',()=>viewer(Number(end.dataset.aperture),730));
        }
        slider.addEventListener('input',()=>viewer(slider.valueAsNumber));
        const parts=all('img',phone);
        if (!motion.matches && $('#home-view.active') && location.pathname==='/' && parts.every(i=>i.decode)) {
            Promise.all(parts.map(i=>i.decode())).then(()=>{
                if (interacted || motion.matches || !$('#home-view.active') || document.hidden || window.scrollY>100) return;
                hero(53);
                hero(100,1110);
            }).catch(()=>{});
        }
        for(const img of parts) {
            if (img.classList.contains('part-shield')) continue;
            const onError=()=>$('.specimen').classList.add('no-art');
            img.addEventListener('error',onError);
            if (img.complete && !img.naturalWidth) onError();
        }
    }
    function view(v) {
        all('nav [data-view]').forEach(link => {
            if (link.dataset.view === v) link.setAttribute('aria-current','page');
            else link.removeAttribute('aria-current');
        });
        document.body.dataset.view = v;
        if (v === 'home' && didLoad) rating();
        if (v === 'loyalty') benefits();
    }
    function navigate(event) {
        const link = event.target.closest('a[data-view],button[data-view]');
        if (!link || event.defaultPrevented || event.button > 0) return;
        if (link.tagName==='A' && (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey)) return;
        const page = link.dataset.view;
        if (!Object.hasOwn(paths,page)) return;
        event.preventDefault();
        if (link.closest('#cartModal')) closeModal('cartModal');
        if (link.closest('#sideDrawer')) closeDrawer();
        switchView(page);
        if (event.detail === 0) {
            const heading = $('.view-section.active h1');
            heading.tabIndex = -1;
            heading.focus({preventScroll:true});
        }
    }
    function popularity(rows) {
        const values = Array.isArray(rows) ? rows.filter(r=>!r.status || r.status==='approved').map(r=>Number(r.rating)).filter(n=>n>0 && n<=5) : [];
        if (!values.length) return '';
        const average = values.reduce((a,b)=>a+b,0)/values.length;
        const grade = average.toLocaleString('ru-RU',{minimumFractionDigits:1,maximumFractionDigits:1});
        return `<strong>${grade}</strong><span class="star-line" role="img" aria-label="из 5"><i style="width:${average*20}%"></i></span>
            <span>${countLabel(values.length,'отзыв','отзыва','отзывов')}</span>`;
    }
    function showRating(rows) {
        const result = popularity(rows);
        const el=byId('home-rating');
        el.hidden=!result;
        el.innerHTML = result ? result + icon('chevron') : '';
    }
    function rating() {
        if (isAdmin || document.body.classList.contains('site-locked') || ratingRequest || !byId('home-rating').hidden) return;
        ratingRequest = apiCall('/reviews','GET',null,true).then(rows=>{
            if (Array.isArray(rows) && rows.length) showRating(rows);
        }).finally(()=>{ratingRequest=null});
    }
    function feedback(rows) {
        byId('reviews-bar').hidden = !Array.isArray(rows) || !rows.length;
        byId('score').innerHTML = popularity(rows);
        if (Array.isArray(rows) && !isAdmin) showRating(rows);
    }
    function sortReviews() {
        const mode = byId('sort-feedback').value;
        const dir=mode==='best' ? -1 : mode==='low' ? 1 : 0;
        const reviews = all('#reviews-container .review-card');
        reviews.sort((a,b)=>dir*(a.dataset.score-b.dataset.score) || b.dataset.date-a.dataset.date);
        if (reviews.length) byId('reviews-container').append(...reviews);
    }
    function benefits() {
        const rate = getDiscountTier(currentUser?.spent||0);
        byId('personal-rate').textContent = rate.p+'%';
        $('#loyalty-view .page-head p').textContent = currentUser
            ? 'Скидка зависит от суммы выполненных заказов и применяется в корзине.'
            : 'Войдите через Telegram, чтобы накапливать скидку за выполненные заказы.';
        byId('benefit-level').textContent=rate.name;
        byId('benefit-label').textContent=currentUser?'Ваша скидка':'Начальная скидка';
        all('.rates tbody tr').forEach((row,i)=>row.classList.toggle('current',i*5===rate.p));
    }
    function connection(ok) {
        failed=!ok;
        didLoad=ok;
    }
    function errorBlock() {
        return '<div class="empty-state"><p>Не удалось загрузить каталог. Проверьте соединение.</p><button class="pill" data-refresh>Попробовать ещё раз</button></div>';
    }
    function itemIcon(name) {
        if (/разблокир|блокиров|frp|account/i.test(name)) return 'unlock';
        if (/копир|восстан|backup/i.test(name)) return 'backup';
        if (/прошив|root|chip|mtk|fastboot/i.test(name)) return 'device';
        return 'phone';
    }
    function catalogue() {
        const offers = byId('offers-list');
        offers.setAttribute('aria-busy','false');
        const pool=prices.flatMap(group=>group.items);
        const selection=[];
        const take = test => {
            const match=pool.find(item=>!selection.includes(item) && test(item));
            if (match) selection.push(match);
        };
        // Choose by subject, never keep stale prices or hard-code item IDs.
        for (const re of [/установк.*прошив/i,/разблокировка загрузчика/i,/резервн.*копир/i,/root/i])
            take(item=>re.test(item.name));
        for (const item of pool) {
            if (selection.length === 4) break;
            if (!selection.includes(item)) selection.push(item);
        }
        byId('home-offers').hidden=!failed && !selection.length;
        offers.innerHTML = failed && !pool.length ? errorBlock() : selection.map(item=>{
            const price=item.price_rub ? fmtRub(item.price_rub)+' ₽' : item.price || 'По запросу';
            const details = `<span class="offer-pic">${icon(itemIcon(item.name))}</span><span class="offer-name">${esc(item.name)}</span> <strong>${esc(price)}</strong>`;
            return item.price_rub ? `<button type="button" class="offer" data-offer="${esc(item.id)}" aria-label="${esc(item.name)} ${esc(price)}, добавить в заказ">${details}<span class="plus">${icon('add')}</span></button>` :
            `<a class="offer" href="https://t.me/GSM_X_Already" target="_blank" rel="noopener" aria-label="${esc(item.name)} ${esc(price)}, уточнить цену">${details}<span class="plus">${icon('up')}</span></a>`;
        }).join('');
        const tool=files.flatMap(folder=>folder.items).find(i=>/^GSMXAR\s*Tool\b.*\.exe$/i.test(i.name));
        const address=tool && fixAssetUrl(tool.url);
        const ok=address && /^https:\/\//i.test(address);
        byId('home-download').hidden=!ok;
        if (ok) {
            byId('tool-release').textContent=tool.name.match(/\d+(?:\.\d+)+/)?.[0] || '';
            byId('tool-direct').href=address;
        }
        if (document.body.dataset.view === 'home' && didLoad) rating();
        benefits();
    }
    function list() {
        for(const [which,groups,tabs,box] of [['service',prices,'tabs-container','services-container'],['file',files,'file-folders-container','files-container']]) {
            const wrap=byId(tabs).closest('.split');
            wrap.classList.toggle('single',!isAdmin && groups.length < 2);
            const query=byId(which+'-search').value.trim();
            const results=byId(box);
            if (failed && !groups.length) {
                results.innerHTML = errorBlock();
                continue;
            }
            if (query && !results.querySelector('.list-item')) {
                results.innerHTML = `<div class="empty-state"><p>По запросу «${esc(query)}» ничего не найдено</p><button class="pill" data-clear="${which}">Сбросить поиск</button></div>`;
            }
            all('.tab-btn',byId(tabs)).forEach((el,k)=>{
                el.setAttribute('role','button');el.tabIndex=0;
                el.setAttribute('aria-pressed',String(!query && el.classList.contains('active')));
                const count=document.createElement('span');
                count.className='group-qty';count.textContent=groups[k].items.length;
                el.append(count);
            });
            all('.list-item',results).forEach(el=>{
                const name=$('.item-name',el).textContent;
                const btn=$('[data-service]',el);
                const image=$('span.custom-icon',el);
                if (btn) {
                    const amount=$('.item-info',el);
                    // The server also allows arbitrary labels. Only separate known two-currency prices.
                    const pair=amount.textContent.match(/^\s*([\d ., ]+)\s*₽\s*\|\s*([\d ., ]+)\s*\$\s*$/);
                    if (pair && !isAdmin) {
                        const rub=document.createElement('span'), usd=document.createElement('span');
                        rub.className='rub';usd.className='usd';
                        rub.textContent=pair[1].trim()+' ₽';
                        usd.textContent=pair[2].trim()+' $';
                        amount.replaceChildren(rub,' ',usd);
                    }
                    btn.dataset.label='Добавить в заказ, '+name+', '+amount.textContent;
                }
                if (image && !isAdmin) {
                    const type=which==='file'?'file':itemIcon(name);
                    if (['build','description'].includes(image.textContent)) {
                        image.innerHTML=icon(type); image.classList.remove('material-symbols-outlined');
                    }
                }
            });
        }
        highlight();
    }
    function highlight() {
        const count = new Map();
        for (const el of cart) count.set(el.id,(count.get(el.id)||0)+1);
        all('[data-offer],[data-service]').forEach(b=>{
            const n = count.get(b.dataset.service||b.dataset.offer)||0;
            b.classList.toggle('added',n>0);
            b.dataset.count=String(n);
            b.dataset.label ||= b.getAttribute('aria-label')||'Добавить в заказ';
            const qty=n?', в корзине '+n:'';
            b.setAttribute('aria-label', (n && b.dataset.service ? 'Ещё · '+n+'. ' : '') + b.dataset.label + qty);
            b.title=n ? 'В корзине '+n+'. Добавить ещё' : 'Добавить в корзину';
            const end=$('.plus',b);
            if (end) {
                end.setAttribute('aria-hidden','true');
                end.dataset.count=String(n);
                end.innerHTML=n?'':icon('add');
            }
            else {
                const text=$('span',b);
                if (text) text.textContent=n?'Ещё · '+n:'В заказ';
            }
        });
    }
    function cartChanged(quote) {
        const n = cart.length;
        byId('cart-count').hidden = !n;
        $('.cart-icon').setAttribute('aria-label',n?'Корзина, '+countLabel(n,'услуга','услуги','услуг'):'Корзина');
        byId('basket-dock').hidden = !n;
        byId('cart-empty').hidden=!!n;
        $('#cartModal .modal-box').classList.toggle('empty-cart',!n);
        document.body.classList.toggle('has-cart',!!n);
        byId('basket-label').textContent = 'Корзина · '+n;
        byId('basket-sum').textContent = rubles(quote.total)+' ₽';
        if (n !== previousCount) {
            byId('cart-note').textContent = n ? 'В корзине '+countLabel(n,'услуга','услуги','услуг')+' на '+rubles(quote.total)+' ₽' : 'Корзина пуста';
            previousCount=n;
        }
        highlight();
    }
    function noOrders(box) {
        box.innerHTML=`<div class="empty-state blank-orders"><div class="big-icon">${icon('orders')}</div>
            <h2>Пока нет заказов</h2><p>Когда вы оформите заказ, здесь появятся его состав, стоимость и статус.</p>
            <button type="button" class="pill pill-solid" data-view="price">Выбрать услугу ${icon('arrow')}</button>
            ${currentUser?'':'<button class="text-link" type="button" onclick="siteLogin.open()">Войти в аккаунт</button>'}</div>`;
    }
    function setup() {
        byId('year').textContent=new Date().getFullYear();
        byId('to-top').addEventListener('click',()=>window.scrollTo({top:0,behavior:motion.matches?'instant':'smooth'}));
        all('.modal-overlay').forEach(el=>{
            const box=$('.modal-box',el);
            const title=$('.modal-title',el);
            if (!box || !title) return;
            box.tabIndex=-1;
            title.id ||= 'label-'+el.id;
            box.setAttribute('role','dialog');
            box.setAttribute('aria-modal','true');
            box.setAttribute('aria-labelledby',title.id);
        });
        all('.star',byId('reviewModal')).forEach((el,index)=>{
            el.tabIndex=0;el.setAttribute('role','button');
            el.setAttribute('aria-label',countLabel(index+1,'звезда','звезды','звёзд'));
        });
        document.addEventListener('click',navigate);
        document.addEventListener('click',event=>{
            const reset=event.target.closest('[data-clear]');
            if (reset) {
                const input=byId(reset.dataset.clear+'-search');
                input.value='';renderCatalog();input.focus();
            }
            const refresh=event.target.closest('[data-refresh]');
            if (refresh) {refresh.disabled=true;refresh.textContent='Загружаем…';initData()}
        });
        document.addEventListener('keydown',event=>{
            if (event.target.matches('.tab-btn,.star') && ['Enter',' '].includes(event.key)) {
                event.preventDefault();event.target.click();
            }
        });
        byId('offers-list').addEventListener('click',event=>{
            const button=event.target.closest('[data-offer]');
            if (button) addToCart(button.dataset.offer);
        });
        byId('sort-feedback').addEventListener('change',sortReviews);
        setupModel();
    }
    return {setup,view,catalogue,feedback,cartChanged,list,noOrders,sortReviews,connection,benefits,open,close,drawer,escape,trap};
})();
