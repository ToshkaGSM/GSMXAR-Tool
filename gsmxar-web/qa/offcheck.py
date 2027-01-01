from look import *
with sync_playwright() as pw:
 br=pw.chromium.launch(args=['--mute-audio'])
 for w,h in [(1440,900),(375,812)]:
  p=br.new_page(viewport={'width':w,'height':h}, locale='ru-RU')
  errors=[]
  p.on('pageerror',lambda e: errors.append(str(e)))
  p.on('request',lambda r: errors.append(r.url[:70]) if r.url.startswith('http') else None)
  p.on('console',lambda msg:errors.append(msg.text[:240]) if msg.type=='error' else None)
  p.set_default_timeout(3700)
  p.goto((ROOT/"GSMXAR-preview.html").as_uri())
  p.evaluate('document.fonts.ready')
  print(w,'initial',errors,flush=True)
  p.wait_for_selector('#home-rating')
  assert p.locator('.specimen img').first.evaluate('async img=>{await img.decode();return img.naturalWidth}')==1760
  p.click('#inspect-phone')
  p.click('#mode-board')
  assert p.locator('.board-plate img').first.evaluate('async img=>{await img.decode();return img.naturalWidth}')==1760
  p.locator('.pin').nth(1).click()
  assert 'плата' in p.inner_text('#part-title')
  p.keyboard.press('Escape')
  p.click('.hero-cta [data-view=price]')
  p.locator('[data-service]').first.click()
  p.click('.cart-icon')
  p.click('#submit-order')
  assert 'локальный просмотр' in p.inner_text('#customUiModal')
  p.keyboard.press('Escape')
  p.keyboard.press('Escape')
  p.go_back()
  assert p.is_visible('#home-view')
  p.click('#home-rating')
  p.wait_for_selector('#reviews-view.active')
  p.click('#themeBtn')
  assert p.locator('html').get_attribute('data-theme')=='light'
  print(w,'offline',errors,flush=True)
  assert not errors
  p.close()
 br.close()
