// Сборка сайта для Vercel (запускается автоматически, см. vercel.json):
// 1) составляет список всех MP3 из папки music -> music/playlist.json
// 2) копирует только файлы сайта в папку public,
//    которую Vercel и публикует.
// Достаточно просто загружать новые треки в папку music на GitHub.
const fs = require('fs');
const path = require('path');

const root = __dirname;
const out = path.join(root, 'public');

// --- 1. список треков ---
const musicDir = path.join(root, 'music');
let tracks = [];
try {
    tracks = fs.readdirSync(musicDir).filter(f => /\.mp3$/i.test(f) && fs.statSync(path.join(musicDir, f)).isFile());
} catch (e) {
    fs.mkdirSync(musicDir, { recursive: true }); // папки ещё нет — музыка просто не будет играть
}
// порядок по номеру в начале названия: 1, 2, ..., 10 (а не 1, 10, 2)
tracks.sort((a, b) => a.localeCompare(b, 'ru', { numeric: true, sensitivity: 'base' }));


// --- 2. копируем сайт в public ---
function copy(src, dst) {
    const st = fs.statSync(src);
    if (st.isDirectory()) {
        fs.mkdirSync(dst, { recursive: true });
        for (const name of fs.readdirSync(src)) copy(path.join(src, name), path.join(dst, name));
    } else {
        fs.copyFileSync(src, dst);
    }
}
fs.rmSync(out, { recursive: true, force: true });
fs.mkdirSync(out, { recursive: true });
const published = ['index.html', 'assets'];
for (const name of published) copy(path.join(root, name), path.join(out, name));
copy(path.join(root, 'logo.png'), path.join(out, 'logo.jpg'));
published.push('logo.jpg');

const site = process.env.SITE_URL || (process.env.VERCEL_PROJECT_PRODUCTION_URL && 'https://' + process.env.VERCEL_PROJECT_PRODUCTION_URL);
let robots = 'User-agent: *\nAllow: /\nDisallow: /orders\n';
if (site) {
    const base = new URL(site).origin;
    const pages = ['/', '/services', '/files', '/loyalty', '/reviews'];
    const entries = pages.map(p => `<url><loc>${base}${p}</loc></url>`).join('\n');
    fs.writeFileSync(path.join(out, 'sitemap.xml'), `<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">${entries}</urlset>`);
    robots += `Sitemap: ${base}/sitemap.xml\n`;
    const html = path.join(out, 'index.html');
    fs.writeFileSync(html, fs.readFileSync(html, 'utf8').replace('</head>', `<meta property="og:image" content="${base}/logo.jpg"></head>`));
}
fs.writeFileSync(path.join(out, 'robots.txt'), robots);
// Список в HTML позволяет начать воспроизведение прямо в обработчике нажатия (в том числе iOS).
async function prepareMusic() {
    const { buildMusic } = await import('./build-music.mjs');
    const list = await buildMusic(musicDir, path.join(out, 'music'), tracks);
    const html = path.join(out, 'index.html');
    const json = JSON.stringify(list).replace(/</g, '\\u003c');
    const page = fs.readFileSync(html, 'utf8').replace('<!--PLAYLIST-->', () => json);
    fs.writeFileSync(html, page);
    console.table(list.map(({title,artist,src}) => ({title,artist,cover:!!src})));
}
prepareMusic().catch(err => { console.error(err); process.exitCode = 1; });

console.log(`Опубликовано: ${published.join(', ')}`);
console.log(`music/playlist.json: треков — ${tracks.length}`);
tracks.forEach((f, i) => console.log(`  ${i + 1}. ${f}`));
