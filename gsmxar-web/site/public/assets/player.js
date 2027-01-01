// Данные и компактные варианты аудио подготовлены при сборке.
// Синхронный список сохраняет жест пользователя для audio.play() в мобильных браузерах.
const manifest = document.getElementById('musicManifest').textContent.trim();
const playlist = manifest.startsWith('[') ? JSON.parse(manifest) : [];
const audio = new Audio();
audio.preload = 'none';
let trackIdx = 0, musicOn = false, failStreak = 0, fadeTimer = null, lastSave = 0;

function readMusicState() { try { return JSON.parse(localStorage.getItem('gsmMusic')) || {}; } catch (_) { return {}; } }
function saveMusicState() {
    if (!audio.hasAttribute('src')) return;
    try {
        const cur = playlist[trackIdx];
        localStorage.setItem('gsmMusic', JSON.stringify({ on: musicOn, n: cur ? cur.name : '', t: Math.floor(audio.currentTime || pendingSeek || 0) }));
    } catch (_) {}
}

// The same audio element drives both the full-size deck and the compact transport.
const deck = byId('deck'), stage = byId('deckStage'), drive = byId('npDrive');
const tray = byId('npTray'), lift = tray.querySelector('.disc-lift'), print = byId('npLabel');
const soundBtn = byId('soundBtn'), motion = matchMedia('(prefers-reduced-motion: reduce)');
const np = { el: byId('np'), busy: false, name: '', hideT: 0 };
const panel = byId('transport'), mini = panel.cloneNode(true);
mini.removeAttribute('id');
mini.querySelector('.track-info').removeAttribute('aria-live');
mini.querySelectorAll('[id]').forEach(node => node.removeAttribute('id'));
np.el.append(mini);
const controls = [panel, mini].map(root => ({
    root, play: root.querySelector('.track-play'), skips: root.querySelectorAll('.track-skip'),
    status: root.querySelector('.track-status span'), art: root.querySelector('.track-art'),
    title: root.querySelector('.track-info b'), artist: root.querySelector('.track-info > span:last-child'),
    time: root.querySelector('.track-time'), seek: root.querySelector('input')
}));

// Stacked rounded edges connect the planar sides of the metal enclosure.
const rim = document.createDocumentFragment();
for (let i = 1; i < 15; i++) {
    const layer = document.createElement('i');
    layer.className = 'lamina';
    layer.style.transform = 'translateZ(-' + (i * .46) + 'cqw)';
    rim.append(layer);
}
drive.querySelector('.chassis').after(rim);

function setSoundUI(state) {
    const on = state !== 'off';
    soundBtn.classList.toggle('playing', state === 'playing');
    soundBtn.classList.toggle('loading', state === 'loading');
    soundBtn.setAttribute('aria-pressed', String(on));
    const label = on ? 'Пауза' : 'Включить музыку';
    for (const button of [drive, soundBtn, ...controls.map(c => c.play)]) {
        button.setAttribute('aria-label', button === drive ? 'GSMXAR Digital Audio. '+label : label);
        if (button !== drive) button.title = label;
    }
    for (const c of controls) c.root.classList.toggle('is-on', on);
}

function npSetText(state, info) {
    for (const c of controls) {
        c.status.textContent = state;
        if (!info) continue;
        c.root.classList.add('has-track');
        c.title.textContent = c.title.title = info.title || info.name;
        c.artist.textContent = info.artist || '';
        c.art.style.backgroundImage = info.src ? `url(${JSON.stringify(info.src)})` : '';
    }
}
function npMode(mode) {
    for (const el of [deck, panel, mini]) el.classList.toggle('is-playing', mode === 'playing');
}
function panelVisible() {
    const rect = panel.getBoundingClientRect();
    return rect.height > 0 && rect.top >= 62 && rect.top + 44 < window.innerHeight - (innerWidth <= 960 ? 80 : 0);
}
function npShow(ms) {
    clearTimeout(np.hideT);
    if (panelVisible() && !np.el.contains(document.activeElement)) {
        np.el.classList.remove('show');
        return;
    }
    np.el.classList.add('show');
    if (ms) np.hideT = setTimeout(npMaybeHide, ms);
}
function npMaybeHide() {
    if (np.el.querySelector(':focus-visible') || (matchMedia('(hover: hover)').matches && np.el.matches(':hover'))) {
        np.hideT = setTimeout(npMaybeHide, 1500);
        return;
    }
    np.el.classList.remove('show');
}
function updateTime() {
    const duration = audio.duration, valid = Number.isFinite(duration) && duration > 0;
    const clock = t => Math.floor(t / 60) + ':' + String(Math.floor(t % 60)).padStart(2, '0');
    for (const c of controls) {
        c.seek.disabled = !valid;
        const pos = valid ? audio.currentTime / duration : 0;
        c.seek.value = Math.round(pos * 1000);
        c.seek.style.setProperty('--progress', (pos * 100) + '%');
        c.time.textContent = valid ? clock(audio.currentTime) + ' / ' + clock(duration) : '';
        c.seek.setAttribute('aria-valuetext', c.time.textContent);
    }
}
audio.addEventListener('durationchange', updateTime);

// Rotate only the printed layer. The reflected light stays in the room's frame.
const motor = { angle: 0, speed: 0, target: 0, raf: 0, time: 0 };
function tickDisc(t) {
    const dt = Math.min(.05, (t - motor.time) / 1000);
    motor.time = t;
    motor.speed += (motor.target - motor.speed) * (1 - Math.exp(-dt * 4.5));
    motor.angle = (motor.angle + dt * motor.speed) % 360;
    print.style.transform = 'rotate(' + motor.angle.toFixed(2) + 'deg)';
    motor.raf = 0;
    if (motor.target || motor.speed > .5) motor.raf = requestAnimationFrame(tickDisc);
}
function syncMotor() {
    const visible = !motion.matches && !document.hidden && deck.classList.contains('in-frame');
    motor.target = visible && !np.busy && deck.classList.contains('is-playing') ? 105 : 0;
    if (!visible || np.busy) {
        cancelAnimationFrame(motor.raf);
        motor.raf = motor.speed = 0;
    } else if (!motor.raf && (motor.target || motor.speed)) {
        motor.time = performance.now();
        motor.raf = requestAnimationFrame(tickDisc);
    }
}
if ('IntersectionObserver' in window) {
    new IntersectionObserver(([entry]) => {
        deck.classList.toggle('in-frame', entry.isIntersecting);
        syncMotor();
    }).observe(stage);
} else deck.classList.add('in-frame');
document.addEventListener('visibilitychange', syncMotor);
motion.addEventListener?.('change', () => {
    if (motion.matches) for (const a of exchange) a.finish();
    syncMotor();
});
stage.addEventListener('pointermove', e => {
    if (e.pointerType !== 'mouse' || motion.matches) return;
    const r = stage.getBoundingClientRect();
    stage.style.setProperty('--turn', ((e.clientX - r.left) / r.width - .5) * 13 + 'deg');
    stage.style.setProperty('--lean', (.5 - (e.clientY - r.top) / r.height) * 10 + 'deg');
});
stage.addEventListener('pointerleave', () => {
    stage.style.removeProperty('--turn');
    stage.style.removeProperty('--lean');
});
document.addEventListener('pointermove', e => {
    if (motion.matches || e.pointerType !== 'mouse') return;
    const card = e.target.closest('#home-view .card');
    if (!card) return;
    const rect = card.getBoundingClientRect();
    card.style.setProperty('--x', e.clientX - rect.left + 'px');
    card.style.setProperty('--y', e.clientY - rect.top + 'px');
}, { passive:true });

// The tray, the record and the label move independently. An interrupted exchange
// always leaves the current track seated, even when its audio source changes.
const exchange = new Set();
function movePart(part, frames, duration) {
    if (motion.matches || !part.animate) return Promise.resolve();
    const effect = part.animate(frames, { duration, easing: 'cubic-bezier(.36,0,.19,1)' });
    exchange.add(effect);
    return effect.finished.catch(() => {}).finally(() => exchange.delete(effect));
}
function seatDisc(cur) {
    np.name = cur.name;
    byId('npArt').style.backgroundImage = cur.src ? `url(${JSON.stringify(cur.src)})` : '';
    deck.classList.add('loaded');
}
function npAbort() {
    for (const effect of exchange) effect.cancel();
    if (np.busy && playlist[trackIdx]) seatDisc(playlist[trackIdx]);
    np.busy = false;
    syncMotor();
}
async function discChange(cur, token) {
    const first = !np.name;
    np.busy = true;
    npMode('loading');
    syncMotor();
    npSetText(first ? 'Загрузка' : 'Смена диска', cur);
    npShow(5000);
    if (!motion.matches && deck.classList.contains('in-frame') && !document.hidden) {
        const seat = 'translateZ(1.3cqw)';
        if (first) {
            const start = getComputedStyle(lift).transform;
            seatDisc(cur);
            await movePart(lift, [
                { transform: start }, { transform:'translateZ(12cqw) rotateX(-9deg)', offset:.32 },
                { transform:seat, offset:.84 }, { transform:'translateZ(1.9cqw)', offset:.92 }, { transform:seat }
            ], 820);
        } else {
            const travel = movePart(tray, [
                { transform:'translateZ(.25cqw)' },
                { transform:'translate3d(0,14%,2.2cqw)', offset:.28 },
                { transform:'translate3d(0,14%,2.2cqw)', offset:.74 },
                { transform:'translateZ(.25cqw)' }
            ], 1450);
            await movePart(lift, [
                { transform:seat, opacity:1 }, { transform:'translateZ(10cqw) rotateX(-7deg)', offset:.62, opacity:1 },
                { transform:'translate3d(-35%,0,24cqw) rotateY(-26deg)', opacity:0 }
            ], 620);
            if (token !== playToken) return false;
            seatDisc(cur);
            await Promise.all([travel, movePart(lift, [
                { transform:'translate3d(35%,0,24cqw) rotateY(26deg)', opacity:0 },
                { transform:'translateZ(12cqw) rotateX(-8deg)', offset:.5, opacity:1 },
                { transform:seat, offset:.9 }, { transform:'translateZ(1.8cqw)', offset:.96 }, { transform:seat }
            ], 670)]);
        }
    } else seatDisc(cur);
    if (token !== playToken) return false;
    np.busy = false;
    return true;
}
function npPlaying(ms) {
    npMode('playing'); npSetText('Сейчас играет'); syncMotor();
    if (ms) npShow(ms);
}
function npPaused() {
    npMode(''); npSetText('Пауза'); syncMotor();
    if (np.el.classList.contains('show')) npShow(6500);
}
function onSoundBtn(e) {
    if (e?.pointerType === 'touch' && musicOn && !panelVisible() && !np.el.classList.contains('show')) {
        npShow(7000);
        return;
    }
    toggleSound();
}
function skipTrack(direction) {
    if (playlist.length < 2) return;
    disarmAutoplay();
    musicOn = true;
    const savedName = !np.name && readMusicState().n;
    const saved = playlist.findIndex(t => t.name === savedName);
    playTrack((!np.name && saved >= 0 ? saved : trackIdx) + direction);
}
drive.addEventListener('click', () => toggleSound());
for (const c of controls) {
    c.play.addEventListener('click', () => toggleSound());
    c.skips.forEach((button, i) => {
        button.disabled = playlist.length < 2;
        button.addEventListener('click', () => skipTrack(i ? 1 : -1));
    });
    c.seek.addEventListener('input', () => {
        if (Number.isFinite(audio.duration)) audio.currentTime = audio.duration * c.seek.valueAsNumber / 1000;
        updateTime();
    });
}
for (const el of [soundBtn, np.el]) {
    el.addEventListener('pointerenter', e => {
        if (e.pointerType === 'mouse' && np.name) npShow(0);
    });
    el.addEventListener('pointerleave', e => {
        if (e.pointerType !== 'mouse') return;
        clearTimeout(np.hideT);
        np.hideT = setTimeout(npMaybeHide, 1100);
    });
}
np.el.addEventListener('pointerdown', () => npShow(8000));
document.addEventListener('pointerdown', e => {
    if (!e.target.closest('#np,#soundBtn')) np.el.classList.remove('show');
}, { passive:true });
document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && np.el.classList.contains('show')) {
        np.el.classList.remove('show');
        if (np.el.contains(document.activeElement)) soundBtn.focus();
    }
});

function fadeTo(target, ms, done) {
    clearInterval(fadeTimer);
    const start = audio.volume, steps = Math.max(1, Math.round(ms / 40)); let k = 0;
    fadeTimer = setInterval(() => {
        k++; audio.volume = Math.min(1, Math.max(0, start + (target - start) * (k / steps)));
        if (k >= steps) { clearInterval(fadeTimer); if (done) done(); }
    }, 40);
}

function updateMediaSession(cur) {
    if (!('mediaSession' in navigator)) return;
    try {
        navigator.mediaSession.metadata = new MediaMetadata({
            title: cur.title, artist: cur.artist || 'GSMXAR', album: 'GSMXAR',
            artwork: cur.src ? [{src: cur.src, sizes: '256x256', type: 'image/webp'}] : []
        });
    } catch (_) {}
}

const connection = navigator.connection;
let economy = !!(connection?.saveData || ['slow-2g', '2g'].includes(connection?.effectiveType)
    || (connection?.downlink > 0 && connection.downlink < 0.25));
let playToken = 0, pendingSeek = 0, stallTimer = 0, source = '', retried = false;

function watchBuffer() {
    clearTimeout(stallTimer);
    if (!musicOn || audio.ended) return;
    const token = playToken;
    const canReduce = source === 'url';
    stallTimer = setTimeout(() => {
        if (token !== playToken || !musicOn || audio.readyState >= 3) return;
        if (canReduce) {
            economy = true;
            switchSource('lite');
        } else if (!retried) {
            retried = true;
            switchSource(source);
        } else {
            stopAfterFailure();
        }
    }, canReduce ? 6000 : 30000);
}

function startPlayback() {
    const cur = playlist[trackIdx], token = ++playToken;
    clearInterval(fadeTimer);
    audio.volume = 0;
    setSoundUI('loading');
    watchBuffer();
    // Запуск звука не зависит от готовности картинки и анимации лотка.
    let play;
    try { play = audio.play(); } catch (e) { play = Promise.reject(e); }
    if (np.busy) npAbort();
    if (np.name === cur.name) {
        npSetText('Буферизация…', cur);
        npMode('loading'); syncMotor();
        npShow(5000);
    } else discChange(cur, token).then(ok => {
        if (!ok || token !== playToken || !musicOn) return;
        if (!audio.paused && audio.readyState >= 3) npPlaying(5000);
        else npSetText('Буферизация…', cur);
    });
    Promise.resolve(play).then(() => {
        if (token !== playToken || !musicOn) return;
        fadeTo(0.45, 350);
        setSoundUI('playing');
        if (!np.busy && !audio.paused && !deck.classList.contains('is-playing')) npPlaying(5000);
        failStreak = 0;
        updateMediaSession(cur);
        saveMusicState();
    }).catch(err => {
        if (token !== playToken || !musicOn) return;
        if (err.name === 'NotAllowedError') {
            clearTimeout(stallTimer);
            ++playToken; musicOn = false; setSoundUI('off'); npAbort(); npPaused();
            armAutoplay();
        } else if (!audio.error && err.name !== 'AbortError') recoverTrack();
    });
}

function switchSource(next, at = audio.currentTime || pendingSeek || 0) {
    const cur = playlist[trackIdx];
    if (cur[next] === cur.original) source = 'original';
    else source = cur[next] === cur.lite ? 'lite' : 'url';
    pendingSeek = at;
    audio.src = cur[source];
    audio.onloadedmetadata = () => {
        if (pendingSeek > 0 && pendingSeek < audio.duration - 1) audio.currentTime = pendingSeek;
        pendingSeek = 0;
    };
    startPlayback();
}

function playTrack(i, startAt = 0) {
    if (!playlist.length) return;
    trackIdx = ((i % playlist.length) + playlist.length) % playlist.length;
    retried = false;
    switchSource(economy ? 'lite' : 'url', startAt);
}

function toggleSound(silent = false) {
    disarmAutoplay();
    if (musicOn) {
        clearTimeout(stallTimer);
        musicOn = false; setSoundUI('off'); ++playToken; npAbort(); npPaused();
        fadeTo(0, 250, () => audio.pause());
        saveMusicState();
        return;
    }
    if (!playlist.length) {
        if (!silent) cAlert('Музыка пока недоступна.');
        return;
    }
    musicOn = true;
    if (audio.getAttribute('src') && !audio.error && !audio.ended) {
        retried = false;
        startPlayback();
        return;
    }
    const st = readMusicState();
    const k = playlist.findIndex(p => p.name === st.n);
    playTrack(k >= 0 ? k : 0, k >= 0 ? (st.t || 0) : 0);
}

function stopAfterFailure() {
    clearTimeout(stallTimer);
    ++playToken; musicOn = false; failStreak = 0;
    saveMusicState();
    audio.pause();
    audio.removeAttribute('src');
    audio.load();
    setSoundUI('off'); npAbort(); npPaused();
    cAlert('Не удалось загрузить музыку. Проверьте соединение и включите звук снова.');
}

function recoverTrack() {
    if (!musicOn) return;
    if (source === 'url') return switchSource('lite');
    // Исходный MP3 нужен только при ошибке файла, а не для борьбы с медленной сетью.
    if (source === 'lite') return switchSource('original');
    if (++failStreak >= playlist.length) return stopAfterFailure();
    playTrack(trackIdx + 1);
}

audio.addEventListener('ended', () => { if (musicOn) playTrack(trackIdx + 1); });
audio.addEventListener('error', () => { if (audio.error) recoverTrack(); });
audio.addEventListener('waiting', () => {
    if (!musicOn) return;
    watchBuffer();
    if (!np.busy) { npMode('loading'); syncMotor(); npSetText('Буферизация…'); }
});
audio.addEventListener('progress', () => {
    // Пока лёгкая версия загружается, не сбрасываем накопленный буфер.
    if (source !== 'url' && stallTimer && audio.readyState < 3) watchBuffer();
});
audio.addEventListener('playing', () => {
    clearTimeout(stallTimer);
    stallTimer = 0;
    if (musicOn && !np.busy) npPlaying(5000);
});

audio.addEventListener('timeupdate', () => {
    updateTime();
    if (Date.now() - lastSave > 5000) { lastSave = Date.now(); saveMusicState(); }
});
window.addEventListener('pagehide', saveMusicState);

// кнопки на экране блокировки / в шторке телефона
if ('mediaSession' in navigator) {
    try {
        navigator.mediaSession.setActionHandler('play', () => { if (!musicOn) toggleSound(); });
        navigator.mediaSession.setActionHandler('pause', () => { if (musicOn) toggleSound(); });
        navigator.mediaSession.setActionHandler('nexttrack', () => { if (playlist && playlist.length) { musicOn = true; playTrack(trackIdx + 1); } });
        navigator.mediaSession.setActionHandler('previoustrack', () => { if (playlist && playlist.length) { musicOn = true; playTrack(trackIdx - 1); } });
    } catch (_) {}
}

// Если посетитель раньше включил звук — продолжаем при первом его действии на сайте
function autoplayHandler(e) {
    if (e.target && e.target.closest && e.target.closest('#soundBtn, #np, #deck')) return; // кнопка звука сама всё сделает
    disarmAutoplay();
    if (!musicOn) toggleSound(true);
}
function armAutoplay() { ['pointerdown', 'keydown', 'touchstart'].forEach(ev => document.addEventListener(ev, autoplayHandler, { capture: true, passive: true })); }
function disarmAutoplay() { ['pointerdown', 'keydown', 'touchstart'].forEach(ev => document.removeEventListener(ev, autoplayHandler, { capture: true })); }
if (readMusicState().on && !document.body.classList.contains('site-locked')) toggleSound(true);
