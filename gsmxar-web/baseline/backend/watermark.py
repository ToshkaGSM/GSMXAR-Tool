# -*- coding: utf-8 -*-
"""
Водяной знак GSMXAR для фото через Telegram-бота.

Как пользоваться:
  • в группе заказов: отправьте фото с подписью /wm
    или ответьте командой /wm на сообщение с фото;
  • в личке с ботом: просто пришлите фото (работает для участников группы заказов).
Бот отвечает той же фотографией, покрытой сеткой из маленьких круглых логотипов.

Нужна библиотека Pillow:  venv/bin/pip install pillow
Логотип берётся с сайта (WM_LOGO_URL) и сохраняется рядом в wm_logo.png.
Свой логотип можно положить в этот файл вручную.
"""
import io
import os
import random
import threading

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
LOGO_CACHE = os.path.join(HERE, "wm_logo.png")
LOGO_URL = os.getenv("WM_LOGO_URL", "https://gsmxar.ru/logo.png")

OPACITY = 0.30      # прозрачность логотипов (0..1)
TILE = 0.11         # размер логотипа от короткой стороны фото
GAP_X, GAP_Y = 2.0, 1.75   # шаг сетки в размерах логотипа
MAX_SIDE = 2560     # большие фото уменьшаем до этой стороны

_busy = threading.Semaphore(2)   # не больше двух фото одновременно — бережём VPS
_logo = None


class WatermarkError(Exception):
    pass


def _load_logo():
    """круглый логотип RGBA (кешируется в памяти и в wm_logo.png)"""
    global _logo
    if _logo is not None:
        return _logo
    try:
        from PIL import Image, ImageChops, ImageDraw, ImageFilter
    except ImportError:
        raise WatermarkError("На сервере не установлена библиотека Pillow. Выполните на VPS: venv/bin/pip install pillow")
    if not os.path.exists(LOGO_CACHE):
        try:
            r = requests.get(LOGO_URL, timeout=15)
            r.raise_for_status()
            with open(LOGO_CACHE, "wb") as f:
                f.write(r.content)
        except Exception as e:
            raise WatermarkError(f"Не удалось скачать логотип ({LOGO_URL}): {e}")
    logo = Image.open(LOGO_CACHE).convert("RGBA")
    side = min(logo.size)
    left, top = (logo.width - side) // 2, (logo.height - side) // 2
    logo = logo.crop((left, top, left + side, top + side)).resize((512, 512), Image.LANCZOS)
    mask = Image.new("L", (512, 512), 0)
    ImageDraw.Draw(mask).ellipse((6, 6, 506, 506), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(2))
    logo.putalpha(ImageChops.multiply(logo.getchannel("A"), mask))
    _logo = logo
    return logo


def apply_watermark(data: bytes) -> bytes:
    """байты картинки -> JPEG с сеткой из логотипов"""
    from PIL import Image, ImageOps
    logo = _load_logo()
    try:
        im = Image.open(io.BytesIO(data))
        im = ImageOps.exif_transpose(im).convert("RGB")
    except Exception:
        raise WatermarkError("Не получилось открыть картинку. Пришлите фото в формате JPG или PNG.")
    if max(im.size) > MAX_SIDE:
        k = MAX_SIDE / max(im.size)
        im = im.resize((int(im.width * k), int(im.height * k)), Image.LANCZOS)
    W, H = im.size
    s = max(36, int(min(W, H) * TILE))
    tile = logo.resize((s, s), Image.LANCZOS)
    tile.putalpha(tile.getchannel("A").point(lambda a: int(a * OPACITY)))
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sx, sy = int(s * GAP_X), int(s * GAP_Y)
    ox, oy = random.randint(0, sx), random.randint(0, sy)   # каждый раз сетка чуть сдвинута
    for row, y in enumerate(range(-sy + oy, H + s, sy)):
        shift = sx // 2 if row % 2 else 0
        for x in range(-sx + ox + shift, W + s, sx):
            layer.paste(tile, (x, y))   # логотипы не пересекаются, просто кладём их на слой
    out = Image.alpha_composite(im.convert("RGBA"), layer).convert("RGB")
    buf = io.BytesIO()
    out.save(buf, "JPEG", quality=92, optimize=True)   # метаданные (EXIF, геометка) не сохраняются
    return buf.getvalue()


# ---------------- Telegram ----------------
HELP = ("🖼 Водяной знак GSMXAR\n\n"
        "• В группе: отправьте фото с подписью /wm или ответьте /wm на сообщение с фото.\n"
        "• В личке со мной: просто пришлите фото.\n\n"
        "Верну то же фото, покрытое логотипами GSMXAR.")


def _photo_file_id(m: dict):
    """file_id картинки из сообщения: фото (самое большое) или картинка, отправленная файлом"""
    if not m:
        return None
    if m.get("photo"):
        return m["photo"][-1]["file_id"]
    doc = m.get("document") or {}
    if str(doc.get("mime_type", "")).startswith("image/"):
        return doc["file_id"]
    return None


def handle(m: dict, token: str, orders_chat: str) -> bool:
    """Вызывается из вебхука на каждое сообщение. True — сообщение обработано здесь."""
    if not token:
        return False
    chat = m.get("chat") or {}
    chat_id, private = str(chat.get("id")), chat.get("type") == "private"
    text = (m.get("text") or m.get("caption") or "").strip()
    cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
    api = lambda method, **p: _tg(token, method, **p)

    if private:
        user_id = (m.get("from") or {}).get("id")
        if not _is_member(token, orders_chat, user_id):
            api("sendMessage", chat_id=chat_id, text="Этот бот работает только для команды GSMXAR.")
            return True
        fid = _photo_file_id(m) or _photo_file_id(m.get("reply_to_message"))
        if not fid:
            api("sendMessage", chat_id=chat_id, text=HELP)
            return True
    else:
        if chat_id != orders_chat or cmd not in ("/wm", "/watermark"):
            return False
        fid = _photo_file_id(m) or _photo_file_id(m.get("reply_to_message"))
        if not fid:
            api("sendMessage", chat_id=chat_id, reply_to_message_id=m.get("message_id"), text=HELP)
            return True

    # обработка в фоне, чтобы Telegram не ждал ответа вебхука
    threading.Thread(target=_process, args=(token, chat_id, m.get("message_id"), fid), daemon=True).start()
    return True


def _process(token, chat_id, reply_to, file_id):
    with _busy:
        try:
            _tg(token, "sendChatAction", chat_id=chat_id, action="upload_photo")
            info = _tg(token, "getFile", file_id=file_id)
            path = (info.get("result") or {}).get("file_path")
            if not path:
                raise WatermarkError("Telegram не отдал файл — возможно, он больше 20 МБ.")
            r = requests.get(f"https://api.telegram.org/file/bot{token}/{path}", timeout=60)
            r.raise_for_status()
            out = apply_watermark(r.content)
            res = requests.post(f"https://api.telegram.org/bot{token}/sendPhoto",
                                data={"chat_id": chat_id, "reply_to_message_id": reply_to, "allow_sending_without_reply": "true",
                                      "caption": "© GSMXAR"},
                                files={"photo": ("gsmxar.jpg", out, "image/jpeg")}, timeout=60).json()
            if not res.get("ok"):
                raise WatermarkError("Telegram не принял фото: " + str(res.get("description", "")))
        except WatermarkError as e:
            _tg(token, "sendMessage", chat_id=chat_id, reply_to_message_id=reply_to, allow_sending_without_reply=True, text="⚠️ " + str(e))
        except Exception as e:
            print("Ошибка водяного знака:", repr(e), flush=True)
            _tg(token, "sendMessage", chat_id=chat_id, reply_to_message_id=reply_to, allow_sending_without_reply=True,
                text="⚠️ Не получилось наложить водяной знак. Попробуйте ещё раз.")


def _tg(token, method, **payload):
    try:
        return requests.post(f"https://api.telegram.org/bot{token}/{method}", json=payload, timeout=20).json()
    except Exception:
        return {}


def _is_member(token, orders_chat, user_id):
    if not user_id:
        return False
    st = ((_tg(token, "getChatMember", chat_id=orders_chat, user_id=user_id).get("result") or {}).get("status"))
    return st in ("creator", "administrator", "member", "restricted")


if __name__ == "__main__":
    # проверка без Telegram:  venv/bin/python watermark.py фото.jpg  -> фото_wm.jpg
    import sys
    if len(sys.argv) < 2:
        print(__doc__)
    else:
        src = sys.argv[1]
        dst = os.path.splitext(src)[0] + "_wm.jpg"
        with open(src, "rb") as f:
            data = apply_watermark(f.read())
        with open(dst, "wb") as f:
            f.write(data)
        print("Готово:", dst)
