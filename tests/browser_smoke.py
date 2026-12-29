"""Optional Playwright check against the running localhost dashboard; no mutations."""
import re
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

VERSION = Path(__file__).resolve().parents[1].joinpath('README.md').read_text().splitlines()[0].split()[-1]
VIEWS = 'history details models settings logs trends bench servers agents overview'.split()


def check(browser, width, height):
    page = browser.new_page(viewport=dict(width=width, height=height))
    page.set_default_timeout(5000)
    errors = []
    page.on('pageerror', lambda err: errors.append(str(err)))
    page.on('console', lambda msg: errors.append(msg.text) if msg.type == 'error' else None)
    page.goto('http://127.0.0.1:8590/', wait_until='domcontentloaded')
    page.wait_for_selector('body.ui-graphite')
    menu = page.locator('#g-menu')
    for view in VIEWS:
        if menu.is_visible():
            menu.click()
        expect(page.locator('#g-side small')).to_have_text(VERSION)
        page.locator(f'#g-nav [data-page="{view}"]').click()
        expect(page.locator('body')).to_have_attribute('data-page', view)
        page.wait_for_timeout(600)  # SSE stays open; allow resize callbacks to settle.
        overflow = page.evaluate('''() => [document.documentElement,...document.querySelectorAll('main,section,.card,button,input,select')]
            .filter(e=>e.clientWidth && (e===document.documentElement ? e.scrollWidth>innerWidth :
              e.getBoundingClientRect().right>innerWidth+1 && !e.closest('#g-side,[hidden]')))
            .map(e=>e.id||e.tagName)''')
        if view == 'overview':
            expect(page.locator('#g-memory')).to_contain_text('Dashboard host RAM')
            expect(page.locator('#g-memory')).to_contain_text('Inference budget')
        if view == 'logs':
            for mode in ('raw','table'):
                toggle = page.locator(f'#log-{mode}-btn')
                toggle.click()
                expect(toggle).to_have_attribute('aria-pressed', 'true')
                assert toggle.evaluate("""e=>{
                    const probe=document.createElement('span');
                    probe.style.color='var(--mint)';e.append(probe);
                    const matches=getComputedStyle(e).color===getComputedStyle(probe).color;
                    probe.remove();return matches;
                }""")
        if view == 'servers':
            expect(page.locator('#g-servers article').first).to_contain_text('telemetry')
            expect(page.locator('#g-servers article').last).to_contain_text('Adapter: inventory')
        if view == 'agents':
            expect(page.locator('#g-profiles')).not_to_contain_text('Reading local counters')
            expect(page.locator('#g-profiles')).not_to_contain_text('Cannot read')
            expect(page.locator('#g-method')).to_contain_text('observed')
            page.select_option('#g-mode', 'records')
            expect(page.locator('#g-method')).to_contain_text('earlier activity')
            page.select_option('#g-hours', '1')
            page.select_option('#g-mode', 'observed')
            expect(page.locator('#g-method')).to_contain_text('observed')
        if overflow:
            errors.append((view, overflow))
    if menu.is_visible():
        menu.click()
    page.locator('#theme-toggle').click()
    theme = page.locator('html').get_attribute('data-theme')
    for layout in ('omlx-mod', 'dense', 'graphite'):
        page.select_option('#ui-theme-select', layout)
        page.reload(wait_until='domcontentloaded')
        expect(page.locator('body')).to_have_class(re.compile(r'\bui-' + layout + r'\b'))
        expect(page.locator('html')).to_have_attribute('data-theme', theme)
        if layout != 'graphite':
            expect(page.locator('#nav-version')).to_have_text(VERSION)
    page.close()
    print(width, VERSION, VIEWS, errors, flush=True)
    assert not errors, errors


if __name__ == '__main__':
    with sync_playwright() as pw:
        chromium = pw.chromium.launch()
        try:
            for size in [(1440, 920), (390, 844)]:
                check(chromium, *size)
        finally:
            chromium.close()
