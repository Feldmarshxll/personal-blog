"""Check shop links independently of site builds and optionally notify Telegram."""

import argparse
from contextlib import closing
from html import escape
from html.parser import HTMLParser
import http.client
import json
import os
from pathlib import Path
import re
import time
from urllib import request
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit


def product_links(wishlists, site_url):
    grouped = {}
    for wishlist in wishlists:
        for item in wishlist['items']:
            if item['kind'] != 'product':
                continue
            ref = f'{wishlist["id"]}/#{item["id"]}'
            href = f'{site_url.rstrip("/")}/personal/wishlists/{ref}'
            for index, link in enumerate(item['links'], 1):
                title = f'{wishlist["title"]} · {item["title"]}'
                if link['label'] != item['title']:
                    title += f' ({link["label"]})'
                anchor = f'<a href="{escape(href)}">{escape(title)}</a>'
                grouped.setdefault(link['url'], []).append((f'{ref} [{index}]', anchor))
    return grouped


class ChallengePage(HTMLParser):
    """Collect page text without strings from scripts and stylesheets."""

    def __init__(self):
        super().__init__()
        self.words = []
        self.hidden = False
        self.captcha_form = False

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.hidden = True
        elif tag == 'form' and '/checkcaptcha' in (dict(attrs).get('action') or '').lower():
            self.captcha_form = True

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hidden = False

    def handle_data(self, data):
        if not self.hidden:
            self.words.extend(data.lower().split())


def challenge_reason(response):
    path = urlsplit(response.geturl()).path.lower()
    page = ChallengePage()
    raw = response.read(65536)
    try:
        text = raw.decode(response.headers.get_content_charset('utf-8'), errors='replace')
    except (LookupError, UnicodeError):
        text = raw.decode('utf-8', errors='replace')
    page.feed(text)
    page.close()
    text = ' '.join(page.words)
    if ('captcha' in path or page.captcha_form
            or re.search(r'\bcaptcha\b|капча|(?:вы|я) не робот|вы человек|verify you are human|are you a robot', text)):
        return 'капча'
    if re.search(r'access denied|checking your browser|just a moment|'
                 r'доступ (?:к сайту )?(?:временно )?ограничен', text):
        return 'блокировка'
    return ''


class ShopRedirects(request.HTTPRedirectHandler):
    """Stay on the original shop, allowing its www alias and upgrades to HTTPS."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        source = urlsplit(req.full_url)
        target = urlsplit(newurl)
        shop = source.hostname.removeprefix('www.')
        if (target.scheme not in (source.scheme, 'https')
                or target.username is not None
                or target.port not in (None, 443 if target.scheme == 'https' else 80)
                or target.hostname not in (shop, 'www.' + shop)):
            raise HTTPError(req.full_url, code, 'Redirect declined', headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def probe(opener, url):
    try:
        try:
            response = opener.open(url, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            status = response.status
            if 300 <= status < 400:
                return None, f'переадресация отклонена (HTTP {status})'
            reason = challenge_reason(response)
            if reason:
                return None, f'{reason} (HTTP {status})'
            if status in (401, 403, 429, 451):
                return None, f'блокировка (HTTP {status})'
            if status in (404, 410) or 200 <= status < 300:
                return status, f'HTTP {status}'
            return None, f'HTTP {status}'
    except URLError as error:
        return None, 'тайм-аут' if isinstance(error.reason, TimeoutError) else 'ошибка сети'
    except TimeoutError:
        return None, 'тайм-аут'
    except (OSError, ValueError, http.client.HTTPException):
        return None, 'ошибка сети или ответа магазина'


def check():
    # The notification step must work even when Python setup or pip fails.
    import tomllib
    from .site_builder.wishlists import load_wishlists

    with Path('zensical.toml').open('rb') as config:
        site_url = tomllib.load(config)['project']['site_url']
    groups = product_links(load_wishlists(Path.cwd()), site_url)
    opener = request.build_opener(ShopRedirects(), request.ProxyHandler({}))
    failed = missing = 0
    alerts = []
    for url, items in groups.items():
        refs = ', '.join(ref for ref, _ in items)
        if len(items) > 1:
            print('Общая ссылка, сверить вручную —', refs)
        status, reason = probe(opener, url)
        if status in (404, 410):
            time.sleep(2)
            status, second = probe(opener, url)
            reason += f', повторно {second}'
            if status in (404, 410):
                missing += 1
                alerts.extend(f'{anchor} — {reason}' for _, anchor in items)
        if status is None:
            failed += 1
            reason = f'Не удалось проверить — {reason}'
        print(refs, '—', reason)
    total = len(groups)
    print(f'Уникальных адресов {total}, пропавших {missing}, без результата {failed}.')
    all_unknown = total > 0 and failed == total
    if all_unknown:
        alerts.append('Не удалось проверить ни одного адреса в вишлистах. '
                      'Причины указаны в журнале GitHub Actions.')
    elif alerts:
        alerts.insert(0, 'Проверьте ссылки в вишлистах')

    if os.environ.get('WISHLIST_SEND_REPORT') == 'true':
        report = [
            '<b>Проверка ссылок вишлистов</b>',
            f'Уникальных адресов — {total}',
            f'Ответили 2xx — {total - missing - failed}',
            f'Повторные 404/410 — {missing}',
            f'Не удалось проверить — {failed}',
        ]
        repo = os.environ.get('GITHUB_REPOSITORY')
        run = os.environ.get('GITHUB_RUN_ID')
        if repo and run:
            url = escape(f'https://github.com/{repo}/actions/runs/{run}')
            report.append(f'<a href="{url}">Журнал проверки</a>')
        alerts = report + alerts
    return int(all_unknown), '\n'.join(alerts)


def notify(path):
    token = os.environ.get('TELEGRAM_BOT_TOKEN')
    chat_id = os.environ.get('TELEGRAM_CHAT_ID')
    if not token or not chat_id:
        print('Уведомления в Telegram отключены. Нужны токен бота и ID чата.')
        return 0
    try:
        message = path.read_text(encoding='utf-8')
        if not message:
            print('Предупреждений нет. Отправка в Telegram пропущена.')
            return 0
        body = json.dumps({
            'chat_id': chat_id, 'text': message, 'parse_mode': 'HTML',
            'link_preview_options': {'is_disabled': True},
        }).encode()
        # A direct connection never follows redirects with the token or chat ID.
        with closing(http.client.HTTPSConnection('api.telegram.org', timeout=15)) as conn:
            conn.request('POST', f'/bot{token}/sendMessage', body,
                         {'Content-Type': 'application/json'})
            response = conn.getresponse()
            if response.status == 200 and json.loads(response.read()).get('ok') is True:
                print('Telegram принял сообщение.')
                return 0
    except Exception:
        # Even a malformed request exception may contain the bot token.
        pass
    print('Не удалось отправить уведомление в Telegram.')
    return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['check', 'notify'])
    parser.add_argument('summary', type=Path)
    args = parser.parse_args(argv)
    if args.action == 'notify':
        return notify(args.summary)
    try:
        code, message = check()
    except (ImportError, OSError, ValueError, TypeError, KeyError):
        # A YAML parser error can quote entire lines containing shop links.
        code, message = 1, 'Не удалось запустить проверку вишлистов. Проверьте данные и настройки.'
        print(message)
    args.summary.write_text(message, encoding='utf-8')
    return code


if __name__ == '__main__':
    raise SystemExit(main())
