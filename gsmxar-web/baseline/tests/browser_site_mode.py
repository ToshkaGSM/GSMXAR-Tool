"""Exercise the administrator's mode switch in Chromium without touching the live API."""
from pathlib import Path
import shutil
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def check_modes(browser):
    page = browser.new_page(service_workers='block')
    page.set_default_timeout(5000)
    errors, requests = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    response = 200
    saved_mode = 'work'
    reads = []

    def serve(route):
        req = route.request
        url = urlparse(req.url)
        if url.hostname == 'localhost':
            if url.path == '/':
                html = (ROOT / 'index.html').read_text(encoding='utf-8')
                return route.fulfill(content_type='text/html; charset=utf-8', body=html.replace('<!--PLAYLIST-->', '[]'))
            file = (ROOT / ('logo.png' if url.path == '/logo.jpg' else url.path[1:])).resolve()
            if file.is_relative_to(ROOT) and file.is_file():
                return route.fulfill(path=file)
        if url.hostname != 'gsmxar.online':
            return route.abort()
        headers = {'Access-Control-Allow-Origin': '*'}
        if url.path == '/api/site-mode':
            reads.append(req.method)
            return route.fulfill(json={'mode': saved_mode}, headers=headers)
        if url.path == '/api/admin/site-mode':
            mode = req.post_data_json['mode']
            requests.append((req.method, mode, req.headers.get('x-admin-token')))
            if not response:
                return route.abort()
            body = {'status': 'ok', 'mode': mode} if response == 200 else {'detail': 'Доступ запрещён'}
            return route.fulfill(status=response, json=body, headers=headers)
        replies = {
            '/api/data': {'site_mode': 'work', 'prices': [], 'files': []},
            '/api/wallet': {'chips': 0, 'history': []},
            '/api/admin/login': {'status': 'ok'},
        }
        if url.path in replies:
            return route.fulfill(json=replies[url.path], headers=headers)
        return route.abort()

    page.route('**/*', serve)
    page.goto('http://localhost/')
    page.click('#adminBtn')
    page.fill('#admin-login', 'admin@example.test')
    page.fill('#admin-pass', 'test-only')
    page.click('#adminLoginModal button')
    page.click('#siteModeChip')
    page.click('.mode-opt:has-text("Режим ремонта")')
    page.click('#c-ui-cancel')
    assert not requests

    for mode, option, label in [('maintenance', 'Режим ремонта', 'ремонт'),
                                ('off', 'Отключён', 'отключён'), ('work', 'Рабочий режим', 'работает')]:
        if not page.is_visible('#siteModeModal'):
            page.click('#siteModeChip')
        page.click(f'.mode-opt:has-text("{option}")')
        page.click('#c-ui-ok')
        page.wait_for_selector('#customUiModal')
        assert requests == [('PUT', mode, 'test-only')], requests
        requests.clear()
        assert not page.is_visible('#siteModeModal'), page.inner_text('#c-ui-text')
        assert page.text_content('#c-ui-title') == 'Режим изменён', page.text_content('#c-ui-title')
        assert page.inner_text('#siteModeChipText') == 'Сайт: ' + label
        assert page.evaluate("localStorage.getItem('gsmSiteMode')") == mode
        assert not page.is_visible('body.site-locked')
        page.click('#c-ui-ok')

    page.click('#siteModeChip')
    for response, text in [(403, 'Доступ запрещён'), (404, 'Сервер ещё не умеет'), (0, 'Не удалось подтвердить')]:
        page.click('.mode-opt:has-text("Отключён")')
        page.click('#c-ui-ok')
        page.wait_for_selector('#customUiModal')
        assert text in page.inner_text('#c-ui-text'), page.inner_text('#c-ui-text')
        assert page.is_visible('#siteModeModal')
        assert page.evaluate("localStorage.getItem('gsmSiteMode')") == 'work'
        page.click('#c-ui-ok')
    assert reads == ['GET']
    assert requests == [('PUT', 'off', 'test-only')] * 3

    # A lost PUT response can still mean success. Read back the state, never repeat the write.
    saved_mode = 'off'
    requests.clear()
    page.click('.mode-opt:has-text("Отключён")')
    page.click('#c-ui-ok')
    page.wait_for_selector('#customUiModal')
    assert reads == ['GET', 'GET']
    assert requests == [('PUT', 'off', 'test-only')]
    assert not page.is_visible('#siteModeModal')
    assert page.text_content('#c-ui-title') == 'Режим изменён', page.text_content('#c-ui-title')
    assert page.evaluate("localStorage.getItem('gsmSiteMode')") == 'off'
    assert not errors, errors
    page.close()


if __name__ == '__main__':
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which('chromium'))
        check_modes(browser)
        browser.close()
        print('Site modes OK')
