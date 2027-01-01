const siteLogin = (() => {
    const labels = {telegram:'Telegram', google:'Google'};
    let config, pending, attempt, authBusy = false;
    const available = () => Object.keys(labels).filter(p => config?.providers?.[p]);
    const linked = () => currentUser?.providers || [];
    function syncDrawer() {
        const button = byId('d-connections');
        button.hidden = !currentUser?.session || !available().some(p => !linked().includes(p));
        button.textContent = 'Привязать аккаунт';
    }
    function configure() {
        if (pending) return pending;
        pending = fetch(API_URL + '/users/social/config', {cache:'no-store', signal:AbortSignal.timeout(6000)})
            .then(async r => {
                config = r.ok ? await r.json() : null;
            })
            .catch(() => { config = null; })
            .finally(() => { pending = null; syncDrawer(); });
        return pending;
    }
    function reset() {
        attempt?.abort();
        attempt = null;
        byId('provider-list').replaceChildren();
        byId('provider-status').textContent = '';
        byId('provider-list').inert = false;
    }
    function message(text) { byId('provider-status').textContent = text; }
    function retry(row, provider, signal) {
        if (signal.aborted) return;
        const btn = document.createElement('button');
        btn.className = 'provider-retry';
        btn.textContent = labels[provider] + ' недоступен. Повторить';
        btn.onclick = () => open();
        row.replaceChildren(btn);
    }
    async function request(path, data, signal) {
        const r = await fetch(API_URL + '/users/social/' + path, {
            method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data),
            signal:AbortSignal.any([signal, AbortSignal.timeout(15000)])
        });
        const result = await r.json();
        if (!r.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Проверьте данные для входа.');
        return result;
    }
    async function providerButton(provider, row, signal, account) {
        const data = account ? {provider, action:'link', ...walletAuth()} : {provider, action:'login'};
        let challenge;
        try { challenge = await request('start', data, signal); }
        catch { return retry(row, provider, signal); }
        if (signal.aborted || currentUser !== account) return;
        const frame = document.createElement('iframe');
        frame.title = labels[provider];
        frame.allow = 'identity-credentials-get';
        frame.src = '/assets/provider.html';
        const deadline = setTimeout(() => retry(row, provider, signal), 12000);
        const expire = setTimeout(() => {
            if (!signal.aborted && !authBusy) open();
        }, (challenge.ttl - 10) * 1000);
        signal.addEventListener('abort', () => { clearTimeout(deadline); clearTimeout(expire); }, {once:true});
        window.addEventListener('message', async event => {
            if (!frame.isConnected || event.origin !== location.origin || event.source !== frame.contentWindow
                || account !== currentUser || !event.data) return;
            const reply = event.data;
            if (reply.ready) {
                frame.contentWindow.postMessage({provider, client:config.providers[provider], link:!!account,
                    nonce:challenge.nonce, light:document.documentElement.dataset.theme === 'light'}, location.origin);
                return;
            }
            if (reply.loaded || reply.failed) clearTimeout(deadline);
            if (reply.failed) return retry(row, provider, signal);
            if (reply.cancelled) return message('Вход не завершён. Разрешите всплывающие окна и попробуйте снова.');
            if (typeof reply.credential !== 'string' || authBusy) return;
            authBusy = true;
            byId('provider-list').inert = true;
            message('Проверяем вход…');
            try {
                const guest = account ? {} : {guest_id:guestId(), guest_key:guestKey()};
                const result = await request('finish', {...data, ...guest, proof:challenge.proof, credential:reply.credential}, signal);
                if (!signal.aborted && account === currentUser) signedIn(result);
            } catch (e) {
                if (!signal.aborted) message(e.name === 'Error' ? e.message : 'Нет связи с сервером. Попробуйте ещё раз.');
            } finally {
                authBusy = false;
                byId('provider-list').inert = false;
            }
        }, {signal});
        row.replaceChildren(frame);
    }
    async function open() {
        closeDrawer();
        reset();
        attempt = new AbortController();
        const signal = attempt.signal, account = currentUser;
        byId('social-title').textContent = account ? 'Способы входа' : 'Вход в GSMXAR';
        byId('social-info').textContent = 'Загружаем способы входа…';
        openModal('profileModal');
        if (!config || pending) await configure();
        if (signal.aborted || currentUser !== account) return;
        byId('social-info').textContent = account
            ? 'Подключите сервис для входа в этот профиль. Бонусы и заказы сохранятся.'
            : 'При первом входе мы автоматически создадим профиль.';
        if (!available().length) {
            byId('social-info').textContent = 'Не удалось загрузить способы входа.';
            const refresh = document.createElement('button');
            refresh.textContent = 'Повторить';
            refresh.className = 'provider-retry';
            refresh.onclick = () => { config = null; open(); };
            byId('provider-list').append(refresh);
        }
        for (const provider of available()) {
            const row = document.createElement('div');
            row.className = 'login-row';
            byId('provider-list').append(row);
            if (linked().includes(provider)) {
                row.textContent = labels[provider] + ' · Подключён';
                row.classList.add('connected');
            } else {
                row.textContent = labels[provider] + '…';
                providerButton(provider, row, signal, account);
            }
        }
    }
    return {configure, syncDrawer, open, reset};
})();
