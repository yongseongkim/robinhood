"""Exercise the production build against the actual API without opening a port."""
import argparse
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'robinhood-server/src'))


UI_INVARIANTS_JS = r"""
() => {
  const issues = [];
  if (document.documentElement.scrollWidth > window.innerWidth + 1) {
    issues.push(`horizontal_overflow:${document.documentElement.scrollWidth}>${window.innerWidth}`);
  }
  const bodyText = document.body.innerText || '';
  for (const bad of ['NaN', 'undefined', '[object Object]', 'Infinity']) {
    if (bodyText.includes(bad)) issues.push(`bad_text:${bad}`);
  }
  for (const svg of Array.from(document.querySelectorAll('svg.region-map'))) {
    const svgRect = svg.getBoundingClientRect();
    if (svgRect.width < 40 || svgRect.height < 40) continue;
    const nodes = Array.from(svg.querySelectorAll('path, text'));
    const lastPath = nodes.map(n => n.tagName.toLowerCase()).lastIndexOf('path');
    const firstText = nodes.findIndex(n => n.tagName.toLowerCase() === 'text');
    if (firstText !== -1 && firstText < lastPath) {
      issues.push(`svg_paint_order:${svg.getAttribute('class')}`);
    }
    const texts = Array.from(svg.querySelectorAll('text')).map(t => ({
      text: (t.textContent || '').trim(),
      rect: t.getBoundingClientRect(),
    })).filter(t => t.text.length > 0 && t.rect.width > 0 && t.rect.height > 0);
    for (const t of texts) {
      if (t.rect.left < svgRect.left - 2 || t.rect.right > svgRect.right + 2 ||
          t.rect.top < svgRect.top - 2 || t.rect.bottom > svgRect.bottom + 2) {
        issues.push(`svg_label_clipped:${t.text}`);
      }
    }
    for (let i = 0; i < texts.length; i++) {
      for (let j = i + 1; j < texts.length; j++) {
        const a = texts[i].rect, b = texts[j].rect;
        const ox = Math.min(a.right, b.right) - Math.max(a.left, b.left);
        const oy = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        if (ox > 2 && oy > 2) issues.push(`svg_label_overlap:${texts[i].text}/${texts[j].text}`);
      }
    }
  }
  for (const a of Array.from(document.querySelectorAll('a'))) {
    const r = a.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    const href = a.getAttribute('href');
    if (!href || href === '#') issues.push(`dead_link:${(a.textContent || '').trim()}`);
  }
  for (const el of Array.from(document.querySelectorAll('div, section, article, svg, g, path, span, p, li, tr'))) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    if (getComputedStyle(el).cursor !== 'pointer') continue;
    if (el.closest('a, button, label, summary, select, input, [role="button"], [role="tab"], [role="link"], [data-sheet-header]')) continue;
    issues.push(`false_pointer:${el.tagName}.${el.getAttribute('class') || ''}`);
  }
  return issues;
}
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', help='Test an existing server instead of the in-process API')
    parser.add_argument('--channel', default=None, help='For example: chrome')
    args = parser.parse_args()
    base = (args.url or 'http://robinhood.test').rstrip('/')
    output = ROOT / '.artifacts/implementation/screenshots'
    output.mkdir(parents=True, exist_ok=True)
    errors, requests_failed = [], []
    api = None
    if not args.url:
        from fastapi.testclient import TestClient
        from robinhood_server.app import create_app
        api = TestClient(create_app())
        assert (ROOT / 'robinhood-web/dist/index.html').is_file(), 'Run npm run build first.'
        assert api.get('/api/health').status_code == 200, 'Run robinhood index first.'

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, channel=args.channel)
        context = browser.new_context(viewport={'width': 1440, 'height': 1000}, locale='ko-KR')
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        if api:
            def serve(route):
                request = urlsplit(route.request.url)
                if request.netloc != 'robinhood.test':
                    return route.abort()  # Fonts and third-party SDK aren't part of this test.
                response = api.get(request.path + ('?' + request.query if request.query else ''))
                if response.status_code >= 400:
                    requests_failed.append((request.path, response.status_code))
                route.fulfill(status=response.status_code, body=response.content,
                              content_type=response.headers.get('content-type', 'application/octet-stream'))
            page.route('**/*', serve)

        metadata = api.get('/api/v1/meta').json() if api else context.request.get(base + '/api/v1/meta').json()
        latest_report = metadata['reports'][0]['id']
        latest_year = latest_report[3:7]
        council_year = str(metadata['councilYears'][0])

        def visit(path, title):
            page.goto(base + path)
            expect(page.get_by_role('heading', name=title, exact=True).first).to_be_visible()
            expect(page.locator('.loading')).to_have_count(0)

        def assert_ui_invariants(context_name):
            issues = page.evaluate(UI_INVARIANTS_JS)
            assert not issues, f'{context_name} ({page.url}): {issues}'

        def capture(name):
            assert_ui_invariants(name)
            page.screenshot(path=str(output / (name + '.png')), full_page=True)

        visit('/', '우리 지역 국회의원')
        expect(page.get_by_role('heading', name='지금 바로 볼 공개 기록 브리핑', exact=True)).to_be_visible()
        expect(page.locator('main')).not_to_contain_text('이 지역 지방의회 자료는 아직 연결되지 않았습니다.')
        expect(page.get_by_label('시·도', exact=True)).to_have_value('')
        national_labels = [t.strip() for t in page.locator('.region-map.national-map text').all_text_contents()]
        assert '서울' in national_labels and '세종' in national_labels, national_labels
        bar_widths = page.evaluate("""() => {
            const panel = Array.from(document.querySelectorAll('.panel')).find(p => p.innerText.includes('단골 식당 Top 4'));
            return panel ? Array.from(panel.querySelectorAll('.bar-track > span')).map(s => s.getBoundingClientRect().width) : [];
        }""")
        assert len(bar_widths) >= 2 and bar_widths[0] >= bar_widths[1], bar_widths
        capture('home-desktop')
        page.get_by_label('시·도', exact=True).select_option('서울')
        expect(page.locator('.region-map.fit-map text').first).to_be_visible()
        assert_ui_invariants('home-seoul-fit-map')
        page.get_by_label('시·군·구', exact=True).select_option('서울 마포구')
        expect(page.locator('.region-map.fit-map text').first).to_be_visible()
        assert_ui_invariants('home-mapo-fit-map')
        page.get_by_label('시·도', exact=True).select_option('경기')
        expect(page.locator('.region-map.fit-map text').first).to_be_visible()
        assert_ui_invariants('home-gyeonggi-fit-map')
        visit('/', '우리 지역 국회의원')
        page.get_by_role('tab', name='내 동네 (읍·면·동/구)', exact=True).click()
        page.get_by_label('통합 검색어', exact=True).fill('연수1동')
        page.get_by_role('button', name='목적별 검색').click()
        expect(page.get_by_role('heading', name='송영길', exact=True)).to_be_visible()
        expect(page.get_by_label('시·군·구', exact=True)).to_have_value('인천 연수구')
        visit('/', '우리 지역 국회의원')
        page.get_by_label('통합 검색어', exact=True).fill('마포구')
        page.get_by_role('button', name='목적별 검색').click()
        expect(page.get_by_label('시·군·구', exact=True)).to_have_value('서울 마포구')
        visit('/', '우리 지역 국회의원')
        page.get_by_label('통합 검색어', exact=True).fill('호텔')
        page.get_by_role('button', name='목적별 검색').click()
        expect(page.get_by_role('heading', name=re.compile(r'호텔.*검색 결과'))).to_be_visible()
        page.keyboard.press('Control+k')
        expect(page.locator('.search-query-box input')).to_be_focused()
        expect(page).to_have_url(re.compile(r'[?&]q='))
        expect(page.locator('main')).to_contain_text('라마다광주호텔')
        capture('search-desktop')
        page.get_by_role('tab', name=re.compile(r'의원·지역구')).click()
        page.get_by_role('button', name='지방의회 업무추진비로 전환 →', exact=True).click()
        expect(page.get_by_role('tab', name=re.compile(r'개별 거래 키워드'))).to_have_attribute('aria-selected', 'true')
        page.get_by_role('link', name='포착·이슈', exact=True).first.click()
        expect(page.get_by_role('heading', name='형광펜 포착 · 한 번 더 볼 지출 기록', exact=True)).to_be_visible()
        expect(page.locator('main')).to_contain_text('자동 포착 ≠ 법령 위반 확정')
        expect(page.locator('.finding-card').first).not_to_contain_text('공개 지출 기록')
        capture('findings-desktop')
        visit('/findings?subjectId=na-279', '형광펜 포착 · 한 번 더 볼 지출 기록')
        expect(page.locator('.notice')).to_be_visible()
        page.get_by_role('button', name=re.compile(r'^전체 포착 \(')).click()
        expect(page).not_to_have_url(re.compile(r'subjectId='))
        visit('/', '우리 지역 국회의원')
        expect(page.get_by_label('시·도', exact=True)).to_have_value('')
        page.get_by_label('시·도', exact=True).select_option('인천')
        page.get_by_label('시·군·구', exact=True).select_option('인천 연수구')
        page.get_by_label('읍·면·동', exact=True).select_option(label='연수1동')
        expect(page.get_by_role('heading', name='송영길', exact=True)).to_be_visible()
        expect(page.get_by_role('heading', name='박찬대', exact=True)).to_have_count(0)
        page.get_by_role('link', name='프로필 보기').click()
        expect(page.get_by_role('heading', name='송영길', exact=True)).to_be_visible()
        page.get_by_role('tab', name='신고재산', exact=True).click()
        expect(page.locator('main')).to_contain_text('1,363,149,000원')
        expect(page.locator('main')).to_contain_text('2026-09-22')
        visit('/members?view=assets', '의원·정당 찾아보기')
        expect(page.get_by_role('tab', name='재산 순위', exact=True)).to_have_attribute('aria-selected', 'true')
        expect(page.get_by_role('heading', name='신고 순재산 Top 10', exact=True)).to_be_visible()
        expect(page.locator('.member-ranking-card')).to_have_count(1)
        page.get_by_label('재산 지표', exact=True).select_option('share-securities')
        expect(page.get_by_role('heading', name='증권 비중 Top 10', exact=True)).to_be_visible()
        expect(page.locator('.member-ranking-value').first).to_contain_text('%')
        page.get_by_role('tab', name='연간 증감', exact=True).click()
        expect(page.locator('.asset-change-rankings > .member-ranking-card')).to_have_count(2)
        page.get_by_role('tab', name='정치자금', exact=True).click()
        expect(page.locator('.member-fund-rankings > .member-ranking-card')).to_have_count(2)
        page.get_by_role('tab', name='정당 비교', exact=True).click()
        expect(page.get_by_role('heading', name='전체 정당 순재산 중앙값·평균', exact=True)).to_be_visible()
        expect(page.locator('.party-wealth-ranking').get_by_role('columnheader', name='평균', exact=True)).to_be_visible()
        page.get_by_label('Top 10 정당', exact=True).select_option('국민의힘')
        expect(page.get_by_role('heading', name='국민의힘 재산 Top 10', exact=True)).to_be_visible()
        expect(page.locator('.member-ranking-card')).to_have_count(1)
        page.get_by_role('tab', name='회계 보고자', exact=True).click()
        page.get_by_label('정당', exact=True).select_option('더불어민주당')
        expect(page.locator('.scope-bar')).to_contain_text(latest_year)
        page.get_by_label('정당', exact=True).select_option('')
        page.get_by_role('textbox').fill('정청래')
        page.get_by_role('button', name='검색', exact=True).click()
        expect(page.locator('tbody tr')).to_have_count(1)
        page.get_by_role('link', name='정청래', exact=True).click()
        expect(page.get_by_role('heading', name='정청래', exact=True)).to_be_visible()
        callout_badge = page.locator('.dark-callout-card .inline-badge').first.bounding_box()
        assert callout_badge and callout_badge['width'] < 260, callout_badge
        for tab in ['정치자금', '신고재산', '법안·표결', '출처']:
            page.get_by_role('tab', name=tab, exact=True).click()
            expect(page.get_by_role('tab', name=tab, exact=True)).to_have_attribute('aria-selected', 'true')
            if tab in ('신고재산', '법안·표결', '출처'):
                expect(page.locator('.filters')).to_have_count(0)
            assert len(page.locator('main').inner_text()) > 300
        visit('/members/na-279?tab=money&month=2025-07', '정청래')
        chart_box = page.locator('.monthly-chart svg').first.bounding_box()
        assert chart_box and chart_box['height'] < 420, chart_box
        page.get_by_role('tab', name='법안·표결', exact=True).click()
        page.get_by_placeholder('법안명 검색').fill('존재하지않는법안xyz999')
        page.get_by_role('button', name='검색', exact=True).click()
        expect(page.locator('.empty')).to_be_visible()

        visit('/members?report=ka:2024-22&month=2024-06', '의원·정당 찾아보기')
        expect(page.locator('.scope-bar')).to_contain_text('2024.06.01')
        visit('/rankings', '비교·랭킹')
        expect(page.get_by_label('비교 정당')).to_have_value('all')
        expect(page.locator('.scope-bar')).to_contain_text(latest_year)
        page.get_by_role('tab', name='지방의회', exact=True).click()
        expect(page.locator('.scope-bar')).to_contain_text('의회운영업무추진비')
        page.get_by_role('tab', name='신고재산', exact=True).click()
        expect(page.locator('.scope-bar')).to_contain_text('2025-12-31')
        visit('/councils', '지방의회 · 직책 경비')
        expect(page.locator('.scope-bar')).to_contain_text(council_year)
        page.locator('section').filter(has=page.get_by_role('heading', name='직책·반기별 집행 현황', exact=True)).locator('tbody a').first.click()
        expect(page.get_by_role('tab', name='직책 경비', exact=True)).to_be_visible()
        expect(page.get_by_role('tab', name='신고재산', exact=True)).to_have_count(0)
        expect(page.get_by_role('tab', name='법안·표결', exact=True)).to_have_count(0)
        expect(page.locator('.metrics')).to_contain_text('거래 확인 개월')
        visit('/councils', '지방의회 · 직책 경비')
        page.get_by_label('경비 재원').select_option('COUNCIL_COMMON')
        expect(page.locator('.scope-bar')).to_contain_text('의정운영공통경비')

        visit('/places', '자주 결제한 장소')
        expect(page.locator('.place-card').first).to_be_visible()
        expect(page.locator('.scope-bar')).to_contain_text(latest_year)
        expect(page.locator('.map-current-region')).not_to_contain_text('▾')
        place_opts = page.get_by_label('장소 지역', exact=True).locator('option').all_text_contents()
        assert not any(bad in place_opts for bad in ('야포구', '영동포구', '중로구', '강사구', '깅남구')), place_opts
        capture('places-desktop')
        page.locator('.place-card').first.click()
        expect(page.locator('.scope-bar')).to_contain_text(latest_year)
        compact_svg = page.locator('.compact-map .region-map')
        assert 'is-interactive' not in (compact_svg.get_attribute('class') or '')
        hover_pt = compact_svg.evaluate('''svg => {
            for (const path of svg.querySelectorAll('.map-region:not(.selected-region) path')) {
                const r = path.getBoundingClientRect();
                const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
                if (document.elementFromPoint(cx, cy) === path) return { x: cx, y: cy };
            }
            return null;
        }''')
        assert hover_pt is not None
        page.mouse.move(hover_pt['x'], hover_pt['y'])
        hover_style = page.evaluate('''({x, y}) => {
            const el = document.elementFromPoint(x, y);
            return {
                fill: getComputedStyle(el).fill,
                cursor: getComputedStyle(el.parentElement).cursor,
            };
        }''', hover_pt)
        assert hover_style['fill'] == 'rgb(255, 255, 255)' and hover_style['cursor'] != 'pointer', hover_style
        capture('place-detail-desktop')
        page.get_by_role('tab', name='의회 경비', exact=True).click()
        expect(page.locator('.scope-bar')).to_contain_text(council_year)
        expect(page.locator('.scope-bar')).to_contain_text('의회운영업무추진비')
        visit('/transactions/ka25-25_099410', '거래 상세')
        expect(page.locator('main')).to_contain_text('대전 동구')
        expect(page.locator('main')).to_contain_text('131,000원')
        page.locator('main a[href*="mealOnly=false"]').first.click()
        expect(page.get_by_label('거래 범위')).to_have_value('false')
        expect(page.locator('.scope-bar')).to_contain_text('2025-01-01 – 2025-12-31')
        expect(page.locator('main')).to_contain_text('대전 동구')
        expect(page.locator('tbody tr').first).to_be_visible()
        assert 'start=2025-05-16&end=2025-05-16' not in page.url, page.url
        visit('/transactions/ka22-24_163113', '거래 상세')
        expect(page.locator('main')).to_contain_text('취소·반환')
        expect(page.locator('main')).to_contain_text('90,000원')
        expect(page.locator('.metrics')).not_to_contain_text('계산하지 않음')
        expect(page.locator('main')).not_to_contain_text('차량_주유')
        capture('transaction-desktop')
        visit('/transactions/mapo-f0a850f38629-28', '거래 상세')
        expect(page.locator('.metrics')).to_contain_text('27,500원')
        visit('/transactions/yangcheon-a08f8a0e72a6-216', '거래 상세')
        page.locator('main a[href*="mealOnly=false"]').first.click()
        page.get_by_label('거래 범위').select_option('true')
        expect(page.locator('.scope-bar')).to_contain_text('의정운영공통경비')
        page.get_by_role('link', name='같은 재원의 지방의회 경비', exact=False).click()
        expect(page.get_by_label('경비 재원')).to_have_value('COUNCIL_COMMON')
        visit('/fiscal?year=2024', '나라 살림')
        expect(page.locator('main')).to_contain_text('594.5조')
        page.get_by_role('tab', name='확정 예산', exact=True).click()
        expect(page.locator('.scope-bar')).to_contain_text('2026년 확정 예산')
        page.get_by_role('tab', name='예산안', exact=True).click()
        expect(page.locator('.scope-bar')).to_contain_text('2027년 예산안')
        visit('/sources?tab=methods', '데이터와 확인 방법')
        page.locator('details summary').first.click()
        expect(page.locator('details[open]')).to_have_count(1)
        page.get_by_placeholder('규칙 코드, 이름 또는 내용 검색').fill('A1')
        page.get_by_role('button', name='검색', exact=True).click()
        expect(page.locator('.rules-list details').first).to_contain_text('A1')
        page.get_by_placeholder('규칙 코드, 이름 또는 내용 검색').fill('존재하지않는규칙xyz')
        page.get_by_role('button', name='검색', exact=True).click()
        expect(page.locator('.empty')).to_be_visible()
        page.get_by_role('tab', name='다시 볼 표시', exact=True).click()
        expect(page.get_by_role('link', name='근거 거래 →').first).to_be_visible()
        page.get_by_role('button', name='다음 페이지', exact=True).click()
        expect(page).to_have_url(re.compile(r'[?&]page=2(?:&|$)'))

        page.get_by_label('표시 범위').select_option('DISCLOSURE_GAP')
        expect(page.get_by_role('link', name='의회 공개 게시판').first).to_be_visible()
        expect(page.locator('main')).to_contain_text('게시글을 찾지 못한 달')
        expect(page).not_to_have_url(re.compile(r'[?&]page=2(?:&|$)'))

        page.set_viewport_size({'width': 768, 'height': 900})
        for path, title in [('/', '우리 지역 국회의원'), ('/places', '자주 결제한 장소')]:
            visit(path, title)
            assert_ui_invariants(f'tablet-768-{path}')

        page.set_viewport_size({'width': 390, 'height': 844})
        for path, title, name in [('/', '우리 지역 국회의원', 'home-mobile'),
                                   ('/search?q=호텔', '"호텔" 검색 결과', 'search-mobile'),
                                   ('/findings', '형광펜 포착 · 한 번 더 볼 지출 기록', 'findings-mobile'),
                                   ('/places', '자주 결제한 장소', 'places-mobile'),
                                   ('/members/na-279', '정청래', 'profile-mobile'),
                                   ('/fiscal', '나라 살림', 'fiscal-mobile')]:
            visit(path, title)
            if path == '/':
                expect(page.get_by_role('link', name='현직 의원 전체 보기')).to_be_visible()
            elif path not in ('/search?q=호텔', '/findings'):
                expect(page.locator('.scope-bar').first).to_be_visible()
            capture(name)
        menu_box = page.get_by_role('button', name='메뉴 열기').bounding_box()
        assert menu_box and menu_box['height'] >= 44, menu_box
        page.get_by_role('button', name='메뉴 열기').click()
        expect(page.get_by_role('navigation', name='모바일 주 메뉴')).to_be_visible()
        assert not errors, errors
        assert not requests_failed, requests_failed
        browser.close()
    if api:
        api.close()
    print('Passed: navigation, filters, profiles, funding separation, sources and mobile layout.')


if __name__ == '__main__':
    main()
