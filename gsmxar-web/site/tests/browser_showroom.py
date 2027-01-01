"""Static build smoke tests. All API traffic is answered with temporary catalogue data."""
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

PUBLIC = Path(__file__).resolve().parents[1] / "public"
ORIGIN = "http://localhost"
ROUTES = {"/", "/services", "/files", "/orders", "/loyalty", "/reviews"}
CATALOGUE = {
    "site_mode": "work",
    "prices": [
        {"id": "p1", "name": "Телефоны", "items": [
            {"id": "s1", "name": "Установка прошивки", "price_rub": 600, "price": "600₽ | 8$"},
            {"id": "s2", "name": "Резервная копия", "price_rub": 500, "price": "500 ₽"}]},
        {"id": "p2", "name": "Планшеты", "items": [
            {"id": "s3", "name": "Проверка модели", "price_rub": None, "price": "По запросу"}]}
    ],
    "files": [
        {"id": "f1", "name": "Программы", "items": [
            {"id": "d1", "name": "GSMXAR Tool 1.2.3.exe", "size": "12 MB",
             "url": "https://gsmxar.online/api/files/tool.exe"}]},
        {"id": "f2", "name": "Архивы", "items": [
            {"id": "d2", "name": "usb_" + "driver_" * 14 + ".zip", "size": "4 MB",
             "url": "https://gsmxar.online/api/files/usb.zip"}]}
    ]
}
REVIEWS = [
    dict(id="r1", name="Иван", text="Тест 1", date=15000, rating=5, status="approved"),
    dict(id="r2", name="Олег", text="Тест 2", date=16000, rating=4, status="approved"),
]


def check(browser, width, height, reduce):
    p = browser.new_page(viewport={"width": width, "height": height}, locale="ru-RU",
                         reduced_motion="reduce" if reduce else "no-preference",
                         has_touch=width < 700, service_workers="block")
    p.set_default_timeout(6000)
    failures, media, downloads = [], [], []
    p.on("pageerror", lambda exc: failures.append(str(exc)))
    offline = False

    def serve(r):
        req = r.request
        u = urlparse(req.url)
        if u.hostname == "localhost" and req.method == "GET":
            path = "index.html" if u.path in ROUTES else u.path[1:]
            f = (PUBLIC / path).resolve()
            if f.is_relative_to(PUBLIC) and f.is_file() and not u.path.startswith("/music/"):
                if u.path.endswith(".webp"):
                    media.append(u.path)
                return r.fulfill(path=f)
        if u.hostname == "gsmxar.online":
            headers = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                       "Access-Control-Allow-Headers": "*"}
            if req.method == "OPTIONS":
                return r.fulfill(status=204, headers=headers)
            if u.path == "/api/data" and offline:
                return r.fulfill(status=503, headers=headers, json={"detail": "test"})
            answers = {"/api/data": CATALOGUE, "/api/reviews": REVIEWS,
                       "/api/users/social/config": {"providers": {}}, "/api/site-mode": {"mode": "work"},
                       "/api/wallet": {"chips": 10, "history": []}}
            if u.path in answers and (req.method == "GET" or u.path == "/api/wallet"):
                return r.fulfill(headers=headers, json=answers[u.path])
        downloads.append(u.path)
        return r.abort()

    def nav(view):
        p.locator(":is(.topnav,.tabbar) [data-view=" + view + "]:visible").click()
        p.wait_for_selector("#" + view + "-view.active")

    def fit():
        p.evaluate("document.fonts.ready")
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth+1"), (width, p.url)

    p.route("**/*", serve)
    p.goto(ORIGIN)
    p.wait_for_selector("#home-rating:not([hidden])")
    assert "4,5" in p.inner_text("#home-rating")
    assert "2 отзыва" in p.inner_text("#home-rating")
    assert not any("board" in url for url in media)
    assert p.locator("#tool-direct").get_attribute("href") == CATALOGUE["files"][0]["items"][0]["url"]
    assert p.inner_text("#tool-release") == "1.2.3"
    fit()
    p.click("#explode")
    p.wait_for_function("document.querySelector('.specimen .assembly').style.getPropertyValue('--shift')==='14.0210%'")
    assert "Разобрать" in p.inner_text("#explode")
    p.click("#inspect-phone")
    assert p.input_value("#assembly-range") == "0"
    p.click('[data-aperture="100"]')
    p.wait_for_function("document.querySelector('#assembly-range').value==='100'")
    p.locator("#assembly-range").fill("38")
    assert p.evaluate("parseFloat(document.querySelector('.viewer .part-shield').parentElement.style.getPropertyValue('--shield'))") > .9
    p.click("#mode-board")
    p.wait_for_function("document.querySelector('.board-plate img').naturalWidth>0")
    assert any("board" in url for url in media)
    for n, part in enumerate(["Блок камер", "Системная плата", "Аккумулятор", "Межплатный шлейф"]):
        p.locator(".pin").nth(n).click()
        assert p.inner_text("#part-title") == part
        assert p.locator('.pin[aria-pressed=true]').count() == 1
        fit()
    p.click(".board-next")
    assert p.inner_text("#part-title") == "Блок камер"
    p.keyboard.press("Escape")
    assert not p.is_visible("#phoneModal")
    p.click(".profile-icon")
    assert p.is_visible("#sideDrawer.open")
    assert not p.locator(".admin-controls:visible,.admin-controls-flex:visible").count()
    p.keyboard.press("Shift+Tab")
    assert p.evaluate("document.querySelector('#sideDrawer').contains(document.activeElement)")
    p.keyboard.press("Escape")
    assert not p.is_visible("#sideDrawer.open")
    p.click(".cart-icon")
    p.wait_for_selector("#cart-empty")
    assert not p.is_visible("#submit-order")
    p.click("#cart-empty button")
    assert p.url == ORIGIN + "/services"
    p.go_back()
    p.wait_for_selector("#home-view.active")
    p.locator("[data-offer=s1]").click()
    assert "600" in p.inner_text("#basket-sum")
    nav("price")
    assert p.locator("[data-service=s1]").get_attribute("data-count") == "1"
    p.fill("#service-search", "планш проВ")
    assert p.inner_text("#services-container .item-name") == "Проверка модели"
    assert p.is_visible("#services-container a.order-btn")
    p.fill("#service-search", "несуществующая услуга")
    p.click('[data-clear="service"]')
    assert p.locator("#service-search").input_value() == ""
    p.click("[data-service=s2]")
    p.click("#basket-dock button")
    assert p.locator(".cart-row").count() == 2
    assert "".join(p.inner_text("#cart-total-final").split()) == "1100"
    p.locator(".cart-row .icon-action").first.click()
    assert p.inner_text("#cart-total-final") == "500"
    p.locator(".cart-row .icon-action").first.click()
    assert p.is_visible("#cart-empty")
    assert not p.is_visible("#basket-dock")
    p.keyboard.press("Escape")
    nav("files")
    p.fill("#file-search", "арх usb")
    assert p.locator(".dl-btn").count() == 1
    assert p.get_attribute(".dl-btn", "href").endswith("/usb.zip")
    fit()
    nav("reviews")
    p.wait_for_selector(".review-card")
    assert p.locator(".review-name").first.inner_text() == "Олег"
    p.select_option("#sort-feedback", "best")
    assert p.locator(".review-name").first.inner_text() == "Иван"
    p.click(".review-actions button")
    p.locator(".star").nth(2).press("Enter")
    assert p.locator(".star").nth(2).get_attribute("aria-pressed") == "true"
    p.keyboard.press("Escape")
    nav("loyalty")
    assert p.locator(".rates tr.current").count() == 1
    assert p.inner_text("#personal-rate") == "0%"
    nav("orders")
    p.wait_for_selector(".blank-orders")
    offline = True
    p.goto(ORIGIN + "/services")
    p.wait_for_selector("#services-container [data-refresh]")
    assert not p.is_visible("#customUiModal")
    offline = False
    p.click("#services-container [data-refresh]")
    p.wait_for_selector("[data-service=s1]")
    fit()
    assert not failures, failures
    assert not downloads, downloads
    p.close()
    print("Showroom, catalogue, files, reviews, basket and retry OK", width, height, flush=True)


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--mute-audio"])
        for dimensions in [(1440, 900, False), (390, 844, True), (320, 568, True)]:
            check(browser, *dimensions)
        browser.close()
