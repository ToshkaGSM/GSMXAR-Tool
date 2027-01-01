# -*- coding: utf-8 -*-
"""
Автомодерация отзывов GSMXAR: фильтр мата/оскорблений/мусора + автобан по IP.

Положите файл рядом с main.py (папка ~/gsmxar_backend) и вызовите
guard_review(request, name, text) в начале обработчика POST /reviews.
Баны хранятся в отдельной базе moderation.db — gsmxar.db не трогается.

Команды (запускать из папки бэкенда):
    python3 moderation.py check "текст"      проверить текст фильтром
    python3 moderation.py list [N]           последние N попыток отправить отзыв (с IP)
    python3 moderation.py bans               активные баны
    python3 moderation.py ban IP [дней]      забанить вручную (без числа — навсегда)
    python3 moderation.py unban IP           разбанить
"""
import ipaddress
import os
import re
import sqlite3
import sys
import threading
import time
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'moderation.db')
BAN_STEPS_DAYS = [1, 7, 30, None]      # 1-й бан — сутки, 2-й — неделя, 3-й — месяц, дальше навсегда
STRIKE_MEMORY = 7 * 86400              # предупреждение "помнится" неделю
RATE_LIMIT = [(3600, 3), (86400, 8)]   # не больше 3 отзывов в час и 8 в сутки с одного IP

# ------------------------------------------------------------------
#  Фильтр текста (такая же копия есть в index.html — меняйте обе)
# ------------------------------------------------------------------
_LOOK = {'a': 'а', 'b': 'в', 'c': 'с', 'e': 'е', 'h': 'н', 'k': 'к', 'm': 'м', 'o': 'о', 'p': 'р',
         't': 'т', 'x': 'х', 'y': 'у', 'u': 'и', 'r': 'г', 'n': 'п'}
_TR_MULTI = [('shch', 'щ'), ('sch', 'щ'), ('yo', 'е'), ('jo', 'е'), ('zh', 'ж'), ('kh', 'х'), ('ch', 'ч'),
             ('sh', 'ш'), ('ya', 'я'), ('ja', 'я'), ('yu', 'ю'), ('ju', 'ю'), ('ts', 'ц')]
_TR = {'a': 'а', 'b': 'б', 'c': 'с', 'd': 'д', 'e': 'е', 'f': 'ф', 'g': 'г', 'h': 'х', 'i': 'и', 'j': 'й',
       'k': 'к', 'l': 'л', 'm': 'м', 'n': 'н', 'o': 'о', 'p': 'п', 'q': 'к', 'r': 'р', 's': 'с', 't': 'т',
       'u': 'у', 'v': 'в', 'w': 'в', 'x': 'х', 'y': 'й', 'z': 'з'}
_DIG = {'0': 'о', '3': 'з', '4': 'ч', '6': 'б', '@': 'а', '$': 'с'}

_P = r'(?:на|по|за|от|ото|отъ|вы|у|о|об|обо|до|про|при|раз|рас|разъ|с|съ|из|изъ|недо|пере|под|подъ|въ|долбо|пиздо)?'
_PE = r'(?:на|по|за|от|отъ|вы|у|до|про|при|разъ|съ|изъ|подъ|въ|недо|пере|долбо)?'
_E = r'(?= |$)'
_ROOTS = [
    _P + r'х[у](?:й|е|я|и|ю)[а-яё]*',
    r'хул[еи]' + _E,
    _P + r'п[иеё]?зд[а-яё]*',
    _PE + r'[её]б[а-яё]*',
    r'бля(?!ш|х)[а-яё]*',
    r'сук(?:а|и|у|е|ой|ам|ами|ах|ин[а-яё]*)' + _E,
    r'залуп[а-яё]*',
    r'муд(?:ак|ач|ил|озвон|ень|ло)[а-яё]*',
    r'(?:пид[оа]?р|педераст|педик)[а-яё]*',
    r'г[ао]ндон[а-яё]*',
    r'шлюх[а-яё]*',
    r'(?:на|по)?хер(?:а|у|ня|ни|ню|ов[а-яё]*)?' + _E,
    r'говн[а-яё]*',
    r'дерьм[а-яё]*',
    r'мраз[а-яё]*',
    r'ублюд[а-яё]*',
    r'дебил[а-яё]*',
    r'идиот[а-яё]*',
    r'долб(?:о|ан)[а-яё]*',
    r'урод(?:ы|ов|ина|ины|ец|цы)?' + _E,
    r'чмо(?:ш[а-яё]*)?' + _E,
    r'лох(?:и|ам|ов|а|у)?' + _E,
    r'жоп[а-яё]*',
    r'твар(?:ь|и)' + _E,
    r'дроч[а-яё]*',
]
_BAD = re.compile(r'(?:^| )(?:' + '|'.join(_ROOTS) + ')')
_BAD_EN = re.compile(r'\b(?:f+u+c+k+\w*|motherfuck\w*|shit\w*|bitch\w*|cunt\w*|asshole\w*)\b')
_LINK = re.compile(r'(?:https?://|www\.|t\.me/|\b[a-z0-9-]+\.(?:ru|com|net|org|io|xyz|su|me|рф)\b)', re.I)


def _tokens(s):
    """режем на слова и склеиваем "х у й" / "п.и.з.д.а" обратно"""
    out, run = [], ''
    for t in re.split(r'[^0-9a-zа-яё@$]+', s):
        if not t:
            continue
        if len(t) == 1:
            run += t
            continue
        if run:
            out.append(run); run = ''
        out.append(t)
    if run:
        out.append(run)
    return out


def _variant(tokens, mode):
    res = []
    for t in tokens:
        if mode == 'look':
            t = ''.join(_LOOK.get(c, _DIG.get(c, c)) for c in t)
        else:
            for a, b in _TR_MULTI:
                t = t.replace(a, b)
            t = ''.join(_TR.get(c, _DIG.get(c, c)) for c in t)
        t = re.sub(r'(.)\1+', r'\1', t)        # хуууй -> хуй
        res.append(t)
    return ' '.join(res)


def count_bad(text):
    s = str(text or '').lower().replace('ё', 'е')
    toks = _tokens(s)
    hits = max(len(_BAD.findall(_variant(toks, 'look'))), len(_BAD.findall(_variant(toks, 'tr'))))
    return hits + len(_BAD_EN.findall(s))


def junk_reason(text):
    t = str(text or '').strip().lower()
    if _LINK.search(t):
        return 'link'
    words = re.findall(r'[a-zа-яё]{3,}', t)
    if len(t) < 8 or len(words) < 2:
        return 'short'
    nonspace = len(re.sub(r'\s', '', t))
    letters = len(re.findall(r'[a-zа-яё]', t))
    if nonspace and letters / nonspace < 0.6:
        return 'garbage'
    if re.search(r'\d{6,}', t) or re.search(r'(.)\1{5,}', t) or re.search(r'(.{2,4})\1{3,}', t):
        return 'garbage'
    return ''


def classify(name, text):
    """-> (действие, причина): ok | reject | strike | ban"""
    hits = count_bad(text) + count_bad(name)
    junk = junk_reason(text)
    if hits:
        clean_words = len(re.findall(r'[a-zа-яё]{3,}', str(text).lower())) - hits
        if hits >= 2 or junk or clean_words < 4:
            return 'ban', 'abuse'
        return 'strike', 'abuse'
    if junk:
        return 'reject', junk
    return 'ok', ''


# ------------------------------------------------------------------
#  Баны по IP
# ------------------------------------------------------------------
_lock = threading.Lock()


def _db():
    c = sqlite3.connect(DB_PATH, timeout=5)
    c.execute('CREATE TABLE IF NOT EXISTS offenders (ip TEXT PRIMARY KEY, strikes INTEGER DEFAULT 0, '
              'last_strike REAL DEFAULT 0, bans INTEGER DEFAULT 0, banned_until REAL DEFAULT 0, reason TEXT)')
    c.execute('CREATE TABLE IF NOT EXISTS log (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, ip TEXT, '
              'action TEXT, name TEXT, text TEXT)')
    return c


def client_ip(request):
    host = getattr(getattr(request, 'client', None), 'host', '') or ''
    try:
        behind_proxy = ipaddress.ip_address(host).is_loopback or ipaddress.ip_address(host).is_private
    except ValueError:
        behind_proxy = True
    if behind_proxy:  # запрос пришёл через nginx — берём адрес, который nginx подставил сам
        real = request.headers.get('x-real-ip')
        if real:
            return real.strip()
        fwd = request.headers.get('x-forwarded-for')
        if fwd:
            return fwd.split(',')[-1].strip()
    return host


def _is_public(ip):
    try:
        a = ipaddress.ip_address(ip)
        return not (a.is_private or a.is_loopback)
    except ValueError:
        return False


def _fmt_until(ts):
    return 'навсегда' if ts >= 4e9 else 'до ' + datetime.fromtimestamp(ts).strftime('%d.%m.%Y %H:%M')


def _ban(c, ip, reason, days=None, manual=False):
    row = c.execute('SELECT bans FROM offenders WHERE ip=?', (ip,)).fetchone()
    bans = (row[0] if row else 0) + 1
    if not manual:
        days = BAN_STEPS_DAYS[min(bans, len(BAN_STEPS_DAYS)) - 1]
    until = 4.1e9 if days is None else time.time() + days * 86400
    c.execute('INSERT INTO offenders (ip, strikes, last_strike, bans, banned_until, reason) VALUES (?,0,0,?,?,?) '
              'ON CONFLICT(ip) DO UPDATE SET strikes=0, bans=?, banned_until=?, reason=?',
              (ip, bans, until, reason, bans, until, reason))
    return until


MESSAGES = {
    'short': 'Отзыв слишком короткий — напишите хотя бы пару слов о ремонте.',
    'garbage': 'Похоже на бессмысленный текст. Напишите, пожалуйста, нормальный отзыв.',
    'link': 'Ссылки в отзывах запрещены.',
    'strike': 'Отзыв не принят: уберите, пожалуйста, мат и оскорбления — конструктивная критика приветствуется. '
              'Повторное нарушение — блокировка.',
    'rate': 'Слишком много отзывов подряд. Попробуйте позже.',
}


def check(ip, name, text):
    """-> (http_код, сообщение) если отзыв надо отклонить, иначе None"""
    now = time.time()
    action, reason = classify(name, text)
    can_ban = _is_public(ip)
    with _lock:
        c = _db()
        try:
            def log(act):
                c.execute('INSERT INTO log (ts, ip, action, name, text) VALUES (?,?,?,?,?)',
                          (now, ip, act, str(name)[:100], str(text)[:500]))
                c.commit()

            row = c.execute('SELECT strikes, last_strike, banned_until FROM offenders WHERE ip=?', (ip,)).fetchone()
            if row and row[2] > now:
                log('blocked')
                return 403, 'Отправка отзывов для вас заблокирована ' + _fmt_until(row[2]) + ' за нарушение правил.'

            if action == 'ban' or (action == 'strike' and row and row[0] >= 1 and now - row[1] < STRIKE_MEMORY):
                if can_ban:
                    until = _ban(c, ip, str(text)[:200])
                    log('ban')
                    return 403, ('Отзыв не принят: мат и оскорбления запрещены. Отправка отзывов для вас '
                                 'заблокирована ' + _fmt_until(until) + '.')
                log('reject-abuse')
                return 400, MESSAGES['strike']
            if action == 'strike':
                if can_ban:
                    c.execute('INSERT INTO offenders (ip, strikes, last_strike) VALUES (?,1,?) '
                              'ON CONFLICT(ip) DO UPDATE SET strikes=1, last_strike=?', (ip, now, now))
                log('strike')
                return 400, MESSAGES['strike']
            if action == 'reject':
                log('reject-' + reason)
                return 400, MESSAGES[reason]

            if can_ban:
                for window, limit in RATE_LIMIT:
                    n = c.execute("SELECT COUNT(*) FROM log WHERE ip=? AND action='ok' AND ts>?",
                                  (ip, now - window)).fetchone()[0]
                    if n >= limit:
                        log('rate')
                        return 429, MESSAGES['rate']
            log('ok')
            return None
        finally:
            c.close()


def guard_review(request, name, text):
    """Вызвать в начале POST /reviews. Если отзыв плохой — выбрасывает HTTPException с понятным текстом."""
    res = check(client_ip(request), name, text)
    if res:
        from fastapi import HTTPException
        raise HTTPException(status_code=res[0], detail=res[1])


# ------------------------------------------------------------------
#  Команды для админа
# ------------------------------------------------------------------
if __name__ == '__main__':
    a = sys.argv[1:]
    cmd = a[0] if a else ''
    c = _db()
    if cmd == 'check' and len(a) > 1:
        t = ' '.join(a[1:])
        print('мат/оскорблений:', count_bad(t), '| мусор:', junk_reason(t) or 'нет', '| итог:', classify('', t))
    elif cmd == 'list':
        n = int(a[1]) if len(a) > 1 else 30
        for ts, ip, act, name, text in reversed(c.execute(
                'SELECT ts, ip, action, name, text FROM log ORDER BY id DESC LIMIT ?', (n,)).fetchall()):
            print(datetime.fromtimestamp(ts).strftime('%d.%m %H:%M'), f'{ip:<16}', f'{act:<15}',
                  (name or '')[:20], '|', (text or '').replace('\n', ' ')[:70])
    elif cmd == 'bans':
        rows = c.execute('SELECT ip, bans, banned_until, reason FROM offenders WHERE banned_until>?',
                         (time.time(),)).fetchall()
        for ip, bans, until, reason in rows:
            print(f'{ip:<16}', _fmt_until(until), f'(бан №{bans})', '|', (reason or '').replace('\n', ' ')[:60])
        print('Активных банов:', len(rows))
    elif cmd == 'ban' and len(a) > 1:
        days = float(a[2]) if len(a) > 2 else None
        print('Забанен', a[1], _fmt_until(_ban(c, a[1], 'вручную', days, manual=True)))
        c.commit()
    elif cmd == 'unban' and len(a) > 1:
        c.execute('UPDATE offenders SET banned_until=0, strikes=0 WHERE ip=?', (a[1],))
        c.commit()
        print('Разбанен', a[1])
    else:
        print(__doc__)
    c.close()
