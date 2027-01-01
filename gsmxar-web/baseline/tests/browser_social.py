"""Run after the static build. Replace both popup SDKs, keep the real API and signed test tokens."""
import json
import os
import shutil
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright
from unittest.mock import patch
import test_social as fixture

PUBLIC = Path(__file__).resolve().parents[1] / "public"
TG = """window.Telegram = {Login:{auth:(opts, cb) => {
    window.issue('telegram',opts.nonce).then(id_token => cb({id_token}));
}}};"""
GOOGLE = """window.google = {accounts:{id:{
    initialize(opts) {this.opts = opts;},
    renderButton(slot) {
        const b = document.createElement('button');
        b.textContent = 'Продолжить с Google';
        b.onclick = () => window.issue('google',this.opts.nonce).then(credential => this.opts.callback({credential}));
        slot.append(b);
    }
}}};"""


def check(browser, fixture_case):
    page = browser.new_page(viewport={"width":390, "height":844}, service_workers="block")
    page.set_default_timeout(7000)
    page.expose_function("issue", lambda p,n: fixture_case.token(p,n))
    errors, external = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    mode = "new"

    def route(r):
        req = r.request
        u = urlparse(req.url)
        if u.hostname == "www.gsmxar.ru":
            path = (PUBLIC / (u.path.strip("/") or "index.html")).resolve()
            if path.is_relative_to(PUBLIC) and path.is_file():
                return r.fulfill(path=path)
        if u.hostname == "gsmxar.online" and u.path.startswith("/api/"):
            cors = {"Access-Control-Allow-Origin":"*", "Access-Control-Allow-Headers":"*",
                    "Access-Control-Allow-Methods":"GET,POST,OPTIONS"}
            if req.method == "OPTIONS":
                return r.fulfill(status=200, headers=cors)
            if mode == "legacy" and u.path.endswith("/social/config"):
                return r.fulfill(status=404, json={}, headers=cors)
            result = fixture_case.client.request(req.method, u.path, content=req.post_data,
                headers={"content-type":"application/json","origin":req.headers.get("origin","")})
            if result.status_code != 200 and not (mode == "deleted" and u.path == "/api/wallet" and result.status_code == 403):
                errors.append((u.path, result.status_code))
            return r.fulfill(status=result.status_code, body=result.content, content_type="application/json", headers=cors)
        if u.hostname in ["oauth.telegram.org", "accounts.google.com"]:
            external.append(u.hostname)
            if mode == "blocked" and u.hostname == "oauth.telegram.org":
                return r.abort()
            return r.fulfill(content_type="text/javascript", body=TG if u.hostname == "oauth.telegram.org" else GOOGLE)
        return r.abort()

    def login():
        page.locator(".profile-icon").click()
        page.locator("#d-guest-actions button").click()

    def provider(name):
        page.locator("#profileModal .modal-box").evaluate("el => Promise.all(el.getAnimations().map(anim => anim.finished))")
        return page.frame_locator(f'iframe[title="{name}"]').locator("button")

    def snapshot(name):
        if os.getenv("LOGIN_CAPTURE"):
            page.wait_for_timeout(350)
            page.locator("#profileModal .modal-box").screenshot(path=Path(os.environ["LOGIN_CAPTURE"])/name)

    page.route("**/*",route)
    page.goto(fixture.ORIGIN)
    assert not external
    login()
    provider("Google").wait_for()
    provider("Telegram").wait_for()
    assert page.locator('#profileModal input, #password-toggle, #auth-box, #forgot-box').count() == 0
    assert "парол" not in page.locator("#profileModal").inner_text().lower()
    snapshot("login-mobile.png")
    provider("Telegram").click()
    page.locator("#sideDrawer.open #d-connections").click()
    page.locator(".login-row.connected").wait_for()
    provider("Google").wait_for()
    snapshot("login-link.png")
    provider("Google").click()
    page.locator("#sideDrawer.open #d-logout").click()
    page.set_viewport_size({"width":1366,"height":920})
    page.locator("#themeBtn").click()
    for name in ["Telegram","Google"]:
        login()
        provider(name).wait_for()
        if name == "Telegram":
            snapshot("login-wide.png")
        provider(name).click()
        page.locator("#sideDrawer.open #d-logout").wait_for()
        assert page.locator("#d-tg").text_content() == "Алексей"
        assert json.loads(page.evaluate("localStorage.gsmUser"))["providers"] == ["google","telegram"]
        page.locator("#sideDrawer.open #d-logout").click()
    with patch.dict(fixture.app.SOCIAL_CLIENTS, {"telegram":fixture.TG_ID}, clear=True):
        page.reload()
        login()
        provider("Telegram").wait_for()
        assert page.locator('#provider-list iframe').count() == 1
        assert page.locator("#profileModal input").count() == 0
        snapshot("telegram-only.png")
        provider("Telegram").click()
        page.locator("#sideDrawer.open #d-logout").wait_for()
        assert not page.locator("#d-connections").is_visible()
        mode = "deleted"
        page.evaluate("localStorage.setItem('gsmUser', JSON.stringify({email:'gone@example.org',session:'expired'}))")
        page.reload()
        page.wait_for_function("!localStorage.getItem('gsmUser')")
        login()
        provider("Telegram").wait_for()
    mode = "blocked"
    page.reload()
    login()
    page.locator(".provider-retry").wait_for()
    provider("Google").wait_for()
    assert page.locator("#profileModal input").count() == 0
    mode = "legacy"
    page.reload()
    login()
    page.locator(".provider-retry").wait_for()
    assert page.locator("#profileModal input").count() == 0
    mode = "new"
    page.locator(".provider-retry").click()
    provider("Telegram").wait_for()
    assert not errors, errors
    page.close()


if __name__ == "__main__":
    fixture.Login.setUpClass()
    try:
        case = fixture.Login()
        case.setUp()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
            check(browser,case)
            browser.close()
        print("Provider sign-in, linking, stale sessions and recovery without password fallback OK")
    finally:
        fixture.Login.doClassCleanups()
