"""Read the status of an offer without copying shop content to logs or messages."""

from contextlib import suppress
from html.parser import HTMLParser
import http.client
import re
from urllib import request
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlsplit


def same_shop(source_url, target_url):
    source, target = urlsplit(source_url), urlsplit(target_url)
    shop = source.hostname.removeprefix('www.')
    return (target.scheme in (source.scheme, 'https')
            and target.username is None
            and target.port in (None, 443 if target.scheme == 'https' else 80)
            and target.hostname in (shop, 'www.' + shop))


class ShopRedirects(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not same_shop(req.full_url, newurl):
            raise HTTPError(req.full_url, code, 'Redirect declined', headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class ShopPage(HTMLParser):
    """Approximate visible text when running without Chromium."""

    def __init__(self):
        super().__init__()
        self.words = []
        self.skip = []
        self.captcha_form = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form' and '/checkcaptcha' in (attrs.get('action') or '').lower():
            self.captcha_form = True
        if tag in ('area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
                   'meta', 'param', 'source', 'track', 'wbr'):
            return
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.append(tag)
            return
        if (tag in ('script', 'style', 'template', 'noscript', 'aside', 'nav', 'footer')
                or 'hidden' in attrs or attrs.get('aria-hidden') == 'true'
                or re.search(r'display\s*:\s*none|visibility\s*:\s*hidden', attrs.get('style') or '', re.I)
                or 'recommendations' in (attrs.get('class') or '').split()):
            self.skip.append(tag)

    def handle_endtag(self, tag):
        if self.skip and self.skip[-1] == tag:
            self.skip.pop()

    def handle_data(self, data):
        if not self.skip:
            self.words.append(data)


# Each code identifies a repeatable observation. Return only our own wording.
NOTICES = (
    (r'продавец удалил (?:этот )?товар|товар удал[её]н(?: продавцом)?',
     'removed', 'продавец удалил товар'),
    (r'объявление (?:уже )?(?:снято с публикации|удалено)',
     'delisted', 'объявление снято с публикации'),
    (r'товар (?:уже |полностью )?распродан', 'sold_out', 'товар распродан'),
    (r'товар (?:закончился|снят с продажи|больше не прода[её]тся|больше недоступен)|товара нет в наличии',
     'unavailable', 'нет в наличии'),
)


def classify(original, final, status, text, captcha_form=False, *, empty_body=False):
    if 300 <= status < 400 or not same_shop(original, final):
        return 'unknown', f'переадресация отклонена (HTTP {status})'
    target = urlsplit(final)
    text = ' '.join(text.casefold().replace('\u200b', '').split())
    if ('captcha' in target.path.lower() or captcha_form
            or re.search(r'\bcaptcha\b|капча|(?:вы|я) не робот|вы человек|verify you are human|are you a robot', text)):
        return 'unknown', f'капча (HTTP {status})'
    if (status in (401, 403, 429, 451)
            or re.search(r'access denied|checking your browser|just a moment|похоже, нет соединения|'
                         r'доступ (?:к сайту )?(?:временно )?ограничен', text)):
        return 'unknown', f'блокировка (HTTP {status})'
    if status in (404, 410):
        return 'missing', f'HTTP {status}'
    if not 200 <= status < 300:
        return 'unknown', f'HTTP {status}'
    if not text or empty_body:
        return 'unknown', 'страница без текста'
    if (urlsplit(original).path.strip('/') and not target.path.strip('/')
            and not target.fragment
            and not any(k.lower() in ('id', 'product', 'sku', 'offer') for k, _ in parse_qsl(target.query))):
        return 'home', 'переход на главную магазина'
    for pattern, kind, reason in NOTICES:
        if re.search(rf'(?<!если )\b(?:{pattern})\b(?!\s*\?)', text):
            return kind, reason
    return 'ok', f'HTTP {status}'


def probe(opener, url):
    try:
        try:
            response = opener.open(url, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read(1024 * 1024)
            try:
                html = raw.decode(response.headers.get_content_charset('utf-8'), errors='replace')
            except (LookupError, UnicodeError):
                html = raw.decode('utf-8', errors='replace')
            page = ShopPage()
            page.feed(html)
            page.close()
            return classify(url, response.geturl(), response.status, ' '.join(page.words), page.captcha_form)
    except URLError as error:
        return 'unknown', 'тайм-аут' if isinstance(error.reason, TimeoutError) else 'ошибка сети'
    except TimeoutError:
        return 'unknown', 'тайм-аут'
    except (OSError, ValueError, http.client.HTTPException):
        return 'unknown', 'ошибка сети или ответа магазина'


def browser_probe(context, url, *, interactive=False):
    """Inspect the last main-frame document, including client-side navigation."""
    from playwright.sync_api import Error, TimeoutError as BrowserTimeout

    page = context.new_page()
    page.set_default_timeout(10000)
    status = 0

    def observe(response):
        nonlocal status
        if response.request.is_navigation_request() and response.frame == page.main_frame:
            status = response.status

    def allow_navigation(route):
        req = route.request
        if req.is_navigation_request() and req.frame == page.main_frame and not same_shop(url, req.url):
            return route.abort()
        return route.fallback()

    def inspect():
        # A shop may show a loading screen before replacing the offer or URL.
        with suppress(BrowserTimeout):
            page.wait_for_load_state('load', timeout=3000)
        page.wait_for_timeout(1600)
        if not same_shop(url, page.url):
            return 'unknown', 'переадресация отклонена'
        text, captcha, empty_body = page.evaluate("""() => {
            const ignored = document.querySelectorAll(
              'aside, nav, footer, [hidden], [aria-hidden=true], .recommendations, [data-widget*="recommend" i]'
            );
            const styles = Array.from(ignored, node => node.style.cssText);
            ignored.forEach(node => node.style.setProperty('display', 'none', 'important'));
            const body = document.body?.innerText.trim() || '';
            ignored.forEach((node, i) => { node.style.cssText = styles[i]; });
            const captcha = !!document.querySelector('form[action*="checkcaptcha" i]');
            return [document.title + ' ' + body.slice(0, 1000000), captcha, !body];
        }""")
        return classify(url, page.url, status, text, captcha, empty_body=empty_body)

    try:
        page.on('response', observe)
        page.route('**/*', allow_navigation)
        page.goto(url, wait_until='domcontentloaded')
        result = inspect()
        if interactive and result[0] == 'unknown':
            input('Проверьте страницу в Chromium. Нажмите Enter, чтобы перечитать её. ')
            result = inspect()
        return result
    except BrowserTimeout:
        return 'unknown', 'тайм-аут браузера'
    except (Error, OSError, ValueError):
        return 'unknown', 'ошибка загрузки в браузере'
    finally:
        page.close()
