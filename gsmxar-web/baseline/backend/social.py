"""Login flows using signed ID tokens. No OAuth secrets or access tokens on the site."""
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from typing import Literal

import jwt
import requests
from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

ORIGINS = {"https://www.gsmxar.ru", "https://gsmxar.ru"}
ISSUERS = {
    "telegram": ("https://oauth.telegram.org",),
    "google": ("https://accounts.google.com", "accounts.google.com"),
}

class ProviderKeys(jwt.PyJWKClient):
    """Use requests to decode gzip even when an endpoint ignores Accept-Encoding."""

    def fetch_data(self):
        try:
            response = requests.get(self.uri, timeout=self.timeout, allow_redirects=False)
            if response.status_code != 200:
                raise jwt.PyJWKClientConnectionError("JWKS unavailable")
            return response.json()
        except (requests.RequestException, ValueError) as error:
            raise jwt.PyJWKClientConnectionError("Invalid JWKS response") from error


KEYS = {
    "telegram": ProviderKeys("https://oauth.telegram.org/.well-known/jwks.json", timeout=5),
    "google": ProviderKeys("https://www.googleapis.com/oauth2/v3/certs", timeout=5),
}
TTL = 600


def clients():
    result = {}
    if os.getenv("TELEGRAM_LOGIN_ENABLED") == "1":
        bot_id = os.getenv("TG_BOT_TOKEN", "").partition(":")[0]
        if not re.fullmatch(r"[1-9][0-9]{4,14}", bot_id):
            raise RuntimeError("Укажите токен бота сайта для Telegram Login")
        result["telegram"] = bot_id
    google = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    if google:
        if not re.fullmatch(r"[0-9]+-[A-Za-z0-9_-]+\.apps\.googleusercontent\.com", google):
            raise RuntimeError("Проверьте GOOGLE_CLIENT_ID веб-приложения")
        result["google"] = google
    return result


class Start(BaseModel):
    provider: Literal["google", "telegram"]
    action: Literal["login", "link"]
    email: str = Field("", max_length=512)
    session: str = Field("", max_length=128)


class Finish(Start):
    proof: str = Field(pattern=r"^[0-9]{10}\.[A-Za-z0-9_-]{43}$")
    credential: str = Field(min_length=10, max_length=16384)
    guest_id: str = Field("", max_length=32)
    guest_key: str = Field("", max_length=64)


def check_origin(request: Request):
    if request.headers.get("origin") not in ORIGINS:
        raise HTTPException(403, "Откройте вход на www.gsmxar.ru.")


def new_proof():
    return f"{int(time.time())}.{secrets.token_urlsafe(32)}"


def nonce(key, data, client, account_id, proof):
    # The browser retains proof. Only this MAC is shared with the provider.
    msg = json.dumps(["gsmxar-login-v1", data.provider, client, data.action, account_id, proof])
    return hmac.new(key, msg.encode(), hashlib.sha256).hexdigest()


def verify(data, client, expected_nonce):
    start = int(data.proof.split(".")[0])
    now = time.time()
    if not start <= now < start + TTL:
        raise HTTPException(401, "Время входа истекло. Откройте окно заново.")
    try:
        header = jwt.get_unverified_header(data.credential)
        kid = header.get("kid")
        if header.get("alg") != "RS256" or not isinstance(kid, str) or not 1 <= len(kid) <= 128:
            raise jwt.InvalidTokenError()
        key = KEYS[data.provider].get_signing_key(kid)
        claims = jwt.decode(
            data.credential, key.key, algorithms=["RS256"], issuer=ISSUERS[data.provider],
            audience=client, leeway=20,
            options={"require": ["iss", "aud", "sub", "exp", "iat", "nonce"], "strict_aud": True},
        )
        if (claims["nonce"] != expected_nonce or claims.get("azp", client) != client
                or int(claims["iat"]) < start - 60 or not 0 < len(claims["sub"]) <= 255):
            raise jwt.InvalidTokenError()
        return claims
    except (jwt.PyJWKClientConnectionError, OSError):
        raise HTTPException(503, "Сервис входа временно недоступен. Попробуйте ещё раз.") from None
    except (jwt.PyJWTError, TypeError, ValueError, OverflowError):
        raise HTTPException(401, "Не удалось подтвердить вход. Попробуйте ещё раз.") from None
