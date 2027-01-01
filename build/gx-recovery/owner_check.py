from pathlib import Path
import hashlib, sys, json, os
from playwright.sync_api import sync_playwright
folder=Path("build/gx-library" if "--test" in sys.argv else "Preloaders-1.2").resolve(strict=True)
if "--test" not in sys.argv:
    sums = (folder/"SHA256SUMS.txt").read_text('utf8').splitlines()
    for line in sums:
        h,s = line.split('  ',1)
        p = (folder/s).resolve(strict=True)
        assert p.is_relative_to(folder) and hashlib.sha256(p.read_bytes()).hexdigest()==h
    print("Sums checked",len(sums))
with sync_playwright() as playwright:
    browser=playwright.chromium.launch(headless=True)
    for width,height in [(1366,800),(820,610),(390,840),(320,620)]:
        context=browser.new_context(offline=True,viewport=dict(width=width,height=height))
        page=context.new_page()
        page.set_default_timeout(4000)
        errors=[]; loads=[]
        page.on("pageerror", lambda e:errors.append(str(e)))
        page.on("request", lambda r:loads.append(r.url))
        page.goto((folder/"index.html").as_uri())
        def check():
            assert not errors, errors
            assert not any(u.startswith(('https:','http:')) for u in loads), loads
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"),width
        check()
        assert page.locator("#results article").count()==24
        page.locator("#next").click()
        assert page.locator("#page").inner_text().startswith("25")
        page.locator("#prev").click()
        assert page.locator("#page").inner_text().startswith("1–")
        query=page.locator("#query")
        query.fill("Redmi 9A Global")
        count=page.locator("#results article").count()
        assert count and page.locator("#results article").first.inner_text().startswith("Redmi 9A Global")
        query.fill("Редми 9А глобал")
        assert page.locator("#results article").count()==count
        page.locator("#memory").select_option(value="yes")
        info=page.locator("#results article").first
        info.locator(".grid button").click()
        details=info.locator(".details")
        path=Path(details.locator('code').nth(0).inner_text()).resolve(strict=True)
        sha=details.locator("code").nth(1).inner_text()
        assert path.is_relative_to(folder/"factory") and sha==hashlib.sha256(path.read_bytes()).hexdigest()
        assert details.locator("a").get_attribute("href").startswith("https://cdnorg.d.miui.com/")
        check()
        page.evaluate("window.scrollTo(0,0)")
        if width in (1366,390):
            page.screenshot(path="build/gx-recovery/owner-"+str(width)+".png")
        query.fill(sha)
        assert page.locator("#results article").count()
        query.fill("ничего нет_999999")
        assert not page.locator("#results article").count()
        query.fill("")
        page.locator("#memory").select_option(value="no")
        assert page.locator("#results article").count()>0 and not page.locator("#results .emi").count()
        page.locator("#memory").select_option(value="")
        page.locator("#type").select_option(value="preloader_raw.img")
        assert page.locator("#results article").count() and "preloader_raw.img" in info.inner_text()
        check()
        print("OK",width,height, "images",page.locator("#images").inner_text(),"global matches",count)
        context.close()
    browser.close()
