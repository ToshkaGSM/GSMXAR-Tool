"""Run after the static build. All requests stay in the test process."""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / 'public'
sys.path.insert(0, str(ROOT / 'backend'))


def check_browser(client, pw):
    errors, submits, music = [], [], []

    def route(r):
        req = r.request
        u = urlparse(req.url)
        if u.path.startswith('/music/'):
            music.append(u.path)
        if u.hostname == "localhost":
            name = u.path.strip('/') or 'index.html'
            path = (PUBLIC / name).resolve()
            if name in ['services', 'files', 'orders', 'reviews', 'loyalty']:
                path = PUBLIC / 'index.html'
            if path.is_relative_to(PUBLIC) and path.is_file():
                return r.fulfill(path=path)
        if u.hostname == 'gsmxar.online':
            if u.path == '/api/orders':
                submits.append(req.post_data_json['expected_kopecks'])
                time.sleep(.2)
            res = client.request(req.method, u.path + ('?' + u.query if u.query else ''),
                                 content=req.post_data, headers={'content-type': 'application/json'})
            if res.status_code != 200:
                errors.append((u.path, res.status_code))
            return r.fulfill(status=res.status_code, body=res.content, content_type='application/json',
                             headers={'Access-Control-Allow-Origin': '*'})
        return r.abort()

    browser = pw.chromium.launch(executable_path=shutil.which('chromium'))
    p = browser.new_page(viewport={'width': 390, 'height': 844})
    p.on('pageerror', lambda e: errors.append(str(e)))
    p.route('**/*', route)
    p.goto('http://localhost/')
    theme = p.locator('#themeBtn')
    assert theme.get_attribute('aria-pressed') == 'false'
    assert p.locator('html').get_attribute('data-theme') == 'dark'
    theme.click()
    p.reload()
    assert theme.get_attribute('aria-pressed') == 'true'
    assert p.locator('html').get_attribute('data-theme') == 'light'
    assert not music, music
    p.evaluate('document.fonts.ready')
    for w in [320, 360, 390, 768, 961, 1024, 1181, 1280, 1440, 390]:
        p.set_viewport_size(dict(width=w, height=844))
        p.wait_for_timeout(280)
        assert p.evaluate("""['.header-inner','.tabbar','h1'].every(s => {
            const e = document.querySelector(s);
            return e.scrollWidth <= e.clientWidth + 1;
        })"""), w
    theme.click()
    assert p.locator('html').get_attribute('data-theme') == 'dark'
    p.locator('.hero-cta button').first.click()
    assert p.url.endswith('/services')
    p.reload()
    p.locator('#service-search').fill('realme диаг')
    p.get_by_text('Уточнить цену', exact=True).wait_for()
    p.locator('#service-search').fill('')
    first_price = p.locator('#services-container .item-info').first
    first_price.get_by_text('300 ₽', exact=True).wait_for()
    assert first_price.locator('.usd').text_content() == '5 $'
    assert p.locator('button[data-service]').count() == 3
    for i in range(3):
        p.locator('.order-btn').nth(i).click()
    p.locator('.cart-icon').click()
    assert ''.join(p.locator('#cart-total-final').text_content().split()) == '2300'
    p.fill('#order-tg', '@test_demo')
    p.fill('#order-desc', 'Redmi Note 10, диагностика')
    p.locator('#submit-order').dblclick()
    p.locator('#c-ui-ok').click()
    assert submits == [230000], submits
    p.locator('.tabbar [data-view="orders"]').click()
    p.locator('.order-card').wait_for()
    p.locator('[title="Отменить заказ"]').click()
    p.locator('#c-ui-ok').click()
    p.locator('.is-canceled').wait_for()
    p.locator('.profile-icon').click()
    p.locator('#d-guest-stats').get_by_text('Выполнено', exact=False).wait_for()
    assert not errors, errors
    browser.close()
    print('Chromium OK')


if __name__ == '__main__':
    os.environ.update(ADMIN_TOKEN='test-only', TG_BOT_TOKEN='', PYTHON_DOTENV_DISABLED='1')
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        import main
        with TestClient(main.app) as client, sync_playwright() as pw:
            with main.SessionLocal() as db:
                items = [main.DBService(id='s_'+str(i), name="Тест ' "+str(i), price=price,
                                        price_rub=main.price_rub(price))
                         for i, price in enumerate(['300₽ | 5$', '500₽ | 7$', '1 500 ₽ | 20$'])]
                db.add(main.DBCategory(id='c_1', name='Xiaomi', items=items))
                db.add(main.DBCategory(id='c_2', name='Realme', items=[
                    main.DBService(id='s_x', name='Диагностика', price='от 2000 ₽')]))
                db.commit()
            check_browser(client, pw)
        main.engine.dispose()
        os.chdir(ROOT)
