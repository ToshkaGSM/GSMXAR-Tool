// Суммы в копейках, price_rub приходит из каталога API.
let submittingOrder = false;
let pendingOrder = null;
const byId = id => document.getElementById(id);
const rubles = cents => (cents / 100).toLocaleString('ru-RU', {maximumFractionDigits: 2});

function addToCart(id) {
    if (submittingOrder) return;
    if (cart.length >= 5) return cAlert('Максимум 5 услуг в одном заказе!');
    const item = prices.flatMap(group => group.items).find(i => i.id === id);
    if (!item?.price_rub) return cAlert('Уточните стоимость у мастера.');
    cart.push(item);
    updateCartUI();
    const badge = byId('cart-count');
    badge.style.transform = 'scale(1.4)';
    setTimeout(() => badge.style.transform = '', 200);
}

function cartQuote() {
    const base = cart.reduce((sum, item) => sum + item.price_rub, 0);
    const percent = currentUser ? getDiscountTier(currentUser.spent).p : 0;
    const discount = base * percent;
    const subtotal = base * 100 - discount;
    const available = chipsUsable(subtotal / 100);
    const used = byId('cart-chips-on').checked ? available : 0;
    return {base, percent, discount, available, used, total: subtotal - used * 50};
}

function updateCartUI() {
    byId('cart-count').textContent = cart.length;
    const list = byId('cart-items');
    list.style.display = cart.length ? 'block' : 'none';
    list.innerHTML = cart.map((i, idx) => `<div class="cart-row">
        <span class="c-name">${esc(i.name)}</span><span class="c-price">${rubles(i.price_rub * 100)} ₽</span>
        <button type="button" class="material-symbols-outlined icon-action" aria-label="Убрать из корзины"
            onclick="cart.splice(${idx},1); updateCartUI()">delete</button></div>`).join('');
    const quote = cartQuote();
    byId('cart-total-base').textContent = rubles(quote.base * 100);
    byId('cart-discount-row').style.display = quote.discount ? 'flex' : 'none';
    byId('cart-discount-perc').textContent = quote.percent;
    byId('cart-discount-val').textContent = rubles(quote.discount);
    byId('guest-tg-input').style.display = currentUser?.tg ? 'none' : 'block';
    byId('logged-tg-display').style.display = currentUser?.tg ? 'block' : 'none';
    byId('logged-tg-name').textContent = currentUser?.tg || '';
    byId('cart-chips-row').style.display = quote.available >= 2 ? 'flex' : 'none';
    byId('cart-chips-n').textContent = quote.available;
    byId('cart-chips-rub').textContent = fmtChipRub(quote.available);
    byId('cart-chips-row').classList.toggle('used', !!quote.used);
    byId('cart-total-final').textContent = rubles(quote.total);
    showroom.cartChanged(quote);
    byId('submit-order').disabled = !cart.length || submittingOrder;
}

async function sendOrder() {
    if (submittingOrder || !cart.length) return;
    const auth = walletAuth();
    if (!auth || chips.relogin) return cAlert('Войдите в аккаунт заново.');
    const tg = cleanTG(currentUser?.tg || byId('order-tg').value);
    if (!tg) return cAlert('Укажите Telegram от 5 до 32 символов.');
    const description = byId('order-desc').value.trim();
    if (description.length < 5) return cAlert('Укажите модель телефона и проблему.');
    const quote = cartQuote();
    const payload = { ...auth, tg_user: tg, description, service_ids: cart.map(i => i.id),
        chips: quote.used, expected_kopecks: quote.total };
    // После обрыва связи та же заявка повторяется с прежним ключом.
    const signature = JSON.stringify(payload);
    if (pendingOrder?.signature !== signature) pendingOrder = {signature, id: crypto.randomUUID()};
    submittingOrder = true;
    const restore = btnBusy(byId('submit-order'), 'Оформляем…');
    byId('cartModal').inert = true;
    try {
        const res = await apiCall('/orders', 'POST', {...payload, request_id: pendingOrder.id});
        if (!res) return;
        pendingOrder = null;
        chips.balance = res.chips;
        byId('cart-chips-on').checked = false;
        if (!currentUser) localStorage.setItem('guestTg', tg);
        cart = [];
        byId('order-desc').value = '';
        closeModal('cartModal');
        renderAll();
        if (byId('orders-view').classList.contains('active')) renderOrders();
        cAlert(`Заказ принят на сумму ${rubles(Math.round(res.total * 100))} ₽. Мы свяжемся с вами в Telegram.`);
    } finally {
        submittingOrder = false;
        byId('cartModal').inert = false;
        restore();
        updateCartUI();
    }
}

async function refreshQuote() {
    await Promise.all([initData(), loadChips()]);
    const items = prices.flatMap(group => group.items);
    cart = cart.map(item => items.find(i => i.id === item.id)).filter(i => i?.price_rub);
    updateCartUI();
}

function showChipHistory(rows) {
    const labels = {order:'Заказ', refund:'Возврат', review:'Отзыв', merge:'Перенос'};
    const el = byId('chip-history');
    el.hidden = !rows.length;
    el.querySelector('div').replaceChildren(...rows.map(row => {
        const p = document.createElement('p');
        p.textContent = `${fmtDate(row.ts, false)} · ${labels[row.reason] || 'Операция'} · ${row.delta > 0 ? '+' : ''}${row.delta}`;
        return p;
    }));
}
