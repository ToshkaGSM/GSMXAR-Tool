// Выполняется только при сборке. Браузеру не нужны ни парсер ID3, ни запросы к музыкальным сервисам.
import fs from 'node:fs';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import installer from '@ffmpeg-installer/ffmpeg';
import { parseFile, selectCover } from 'music-metadata';

const digest = data => createHash('sha256').update(data).digest('hex').slice(0, 16);

function transcode(args, input) {
    return execFileSync(installer.path, ['-nostdin', '-v', 'error', '-threads', '1', ...args],
        { input, timeout: 90000, maxBuffer: 1024 * 1024 });
}

// Для новых треков без рисунка используем только точное совпадение названия и исполнителя.
async function lookup(title, artist) {
    if (!artist || !title) return;
    const signal = AbortSignal.timeout(3500);
    const query = new URLSearchParams({term: artist + ' ' + title, entity: 'song', limit: '6'});
    const res = await fetch('https://itunes.apple.com/search?' + query, {signal});
    if (!res.ok) return;
    const same = (a,b) => a?.trim().toLowerCase() === b.trim().toLowerCase();
    const item = (await res.json()).results.find(it => same(it.trackName,title) && same(it.artistName,artist));
    if (!item?.artworkUrl100) return;
    const url = new URL(item.artworkUrl100.replace('/100x100bb.', '/300x300bb.'));
    if (url.protocol !== 'https:' || !url.hostname.endsWith('.mzstatic.com')) return;
    const pic = await fetch(url, {signal, redirect:'error'});
    if (pic.ok && pic.headers.get('content-type')?.startsWith('image/')) return Buffer.from(await pic.arrayBuffer());
}

async function coverFor(track, dir, out, stem, embedded) {
    const local = ['jpg', 'jpeg', 'png', 'webp'].map(ext => path.join(dir,'covers',stem+'.'+ext))
        .find(file => fs.existsSync(file));
    try {
        const image = local ? fs.readFileSync(local) : embedded?.data ?? await lookup(track.title, track.artist);
        if (!image) return;
        const webp = transcode(['-f','image2pipe','-i','pipe:0','-frames:v','1',
            '-vf','scale=256:256:force_original_aspect_ratio=increase,crop=256:256',
            '-c:v','libwebp','-quality','80','-f','webp','pipe:1'], image);
        if (!webp.length) throw new Error('Пустой файл');
        const cover = 'art-' + digest(webp) + '.webp';
        fs.writeFileSync(path.join(out,cover), webp);
        return '/music/' + cover;
    } catch (e) {
        console.warn('Пропускаю обложку', track.name, e.message);
    }
}

export async function buildMusic(dir, out, names) {
    fs.mkdirSync(out, {recursive:true});
    const tracks = [];
    const cache = path.join(dir,'..','node_modules','.cache','gsmxar-mp3-v1');
    fs.mkdirSync(cache, {recursive:true});
    for (const name of names) {
        const file = path.join(dir,name);
        const stem = path.parse(name).name;
        const parts = stem.replace(/^\d+\s*[-._)]\s*/, '').replaceAll('_',' ').split(/\s+[-–—]\s+/);
        const { common } = await parseFile(file).catch(() => ({common:{}}));
        const artist = common.artist || (parts.length > 1 ? parts.shift() : '');
        const track = {name, artist, title: common.title || parts.join(' - '),
            original: '/music/'+encodeURIComponent(name)};
        track.src = await coverFor(track,dir,out,stem,selectCover(common.picture));
        fs.copyFileSync(file, path.join(out,name));
        const id = digest(fs.readFileSync(file));
        for (const rate of [96, 64]) {
            const dest = `stream-${id}-${rate}.mp3`;
            const target = path.join(cache,dest);
            if (!fs.existsSync(target)) {
                try {
                    transcode(['-i',file,'-map','0:a:0','-map_metadata','-1','-vn',
                        '-ar','32000','-ac','2','-c:a','libmp3lame','-b:a',rate+'k','-y',target+'.tmp.mp3']);
                    fs.renameSync(target+'.tmp.mp3',target);
                } catch (error) {
                    console.warn('Не удалось сжать', name, error.message);
                    fs.rmSync(target+'.tmp.mp3', {force:true});
                    break;
                }
            }
            fs.copyFileSync(target, path.join(out,dest));
            track[rate === 96 ? 'url' : 'lite'] = '/music/'+dest;
        }
        track.url ??= track.original;
        track.lite ??= track.url;
        tracks.push(track);
    }
    fs.writeFileSync(path.join(out, 'playlist.json'), JSON.stringify(names));
    return tracks;
}
