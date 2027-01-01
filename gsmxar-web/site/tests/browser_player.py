"""Run with python tests/browser_player.py. Use local audio and intercept all requests."""
import json
import os
import shutil
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
AUDIO = sorted(Path(os.environ.get('GSMXAR_TEST_MUSIC', ROOT / 'music')).glob('*.mp3'))[:3]
TRACKS = [dict(name=p.name, title=p.stem, artist='GSMXAR', src='/logo.jpg',
               url=f'/audio/{i}', lite=f'/audio/{i}', original=f'/audio/{i}') for i, p in enumerate(AUDIO)]


def check_player(browser, mobile):
    errors, downloads = [], []
    page = browser.new_page(viewport={'width': 390 if mobile else 1440, 'height': 844},
                            is_mobile=mobile, has_touch=mobile, service_workers='block',
                            reduced_motion='reduce' if mobile else 'no-preference')
    page.set_default_timeout(7000)
    page.on('pageerror', lambda e: errors.append(str(e)))

    def serve(route):
        url = urlparse(route.request.url)
        if url.hostname == 'localhost':
            if url.path == '/':
                html = (ROOT / 'index.html').read_text(encoding='utf-8')
                return route.fulfill(content_type='text/html; charset=utf-8',
                                     body=html.replace('<!--PLAYLIST-->', json.dumps(TRACKS)))
            if url.path.startswith('/audio/'):
                downloads.append(url.path)
                return route.fulfill(path=AUDIO[int(url.path.split('/')[-1])], content_type='audio/mpeg')
            path = (ROOT / ('logo.png' if url.path == '/logo.jpg' else url.path[1:])).resolve()
            if path.is_relative_to(ROOT) and path.is_file():
                return route.fulfill(path=path)
        if url.hostname == 'gsmxar.online':
            return route.fulfill(json={'site_mode': 'work', 'prices': [], 'files': [], 'chips': 0},
                                 headers={'Access-Control-Allow-Origin': '*'})
        return route.abort()

    page.route('**/*', serve)
    page.goto('http://localhost/')
    page.locator('#npDrive').scroll_into_view_if_needed()
    page.wait_for_selector('#deck.in-frame')
    assert not downloads
    tap = page.tap if mobile else page.click
    tap('#npDrive')
    page.wait_for_selector('#deck.loaded.is-playing')
    page.wait_for_function('audio.currentTime > 0 && !audio.paused')
    assert page.text_content('#npTitle') == AUDIO[0].stem
    assert page.evaluate('motor.target > 0') == (not mobile)
    tap('#npNextBtn')
    page.wait_for_selector('#deck.is-playing')
    assert page.text_content('#npTitle') == AUDIO[1].stem
    tap('#npPrevBtn')
    tap('#npPlayBtn')
    page.wait_for_function('audio.paused && !np.busy && !exchange.size')
    assert page.text_content('#npTitle') == AUDIO[0].stem
    tap('#npPlayBtn')
    page.wait_for_function('!audio.paused && !np.busy && Number.isFinite(audio.duration)')
    page.locator('#transport input').press('Home')
    page.locator('#transport input').press('ArrowRight')
    page.wait_for_function('audio.currentTime > 0')
    tap('.hero-cta button:first-child')
    page.wait_for_selector('#price-view.active')
    page.wait_for_function('motor.raf === 0')
    if mobile:
        tap('#soundBtn')
    else:
        page.hover('#soundBtn')
    page.wait_for_selector('#np.show')
    tap('#np .track-play')
    page.wait_for_function('audio.paused')
    assert page.get_attribute('#soundBtn', 'aria-pressed') == 'false'
    assert not errors, errors
    page.close()


if __name__ == '__main__':
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which('chromium'), args=['--mute-audio'])
        check_player(browser, False)
        check_player(browser, True)
        browser.close()
        print('Desktop and mobile music controls OK')
