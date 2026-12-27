"""Check shop links independently of site builds and optionally notify Telegram."""

import argparse
from contextlib import closing
from html import escape
import http.client
import json
import os
from pathlib import Path
import time
from urllib import request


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


def check(browser=None):
    # The notification step must work even when Python setup or pip fails.
    import tomllib
    from .site_builder.wishlists import load_wishlists
    from .wishlist_page import ShopRedirects, browser_probe, probe

    with Path('zensical.toml').open('rb') as config:
        site_url = tomllib.load(config)['project']['site_url']
    groups = product_links(load_wishlists(Path.cwd()), site_url)
    if browser:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as engine:
            interactive = browser == 'visible'
            with engine.chromium.launch(headless=not interactive) as chromium:
                with chromium.new_context(locale='ru-RU', accept_downloads=False,
                                          service_workers='block') as context:
                    return check_groups(groups, lambda url: browser_probe(context, url, interactive=interactive))
    opener = request.build_opener(ShopRedirects(), request.ProxyHandler({}))
    return check_groups(groups, lambda url: probe(opener, url))


def check_groups(groups, fetch):
    failed = missing = outdated = 0
    alerts, manual = [], []
    for url, items in groups.items():
        refs = ', '.join(ref for ref, _ in items)
        if len(items) > 1:
            print('Общая ссылка, сверить вручную —', refs)
        state, reason = fetch(url)
        if state not in ('ok', 'unknown'):
            time.sleep(2)
            again, second = fetch(url)
            if state == 'missing' or state != again:
                reason += f', повторно {second}'
            if state == again:
                outdated += 1
                missing += int(state == 'missing')
                alerts.extend(f'{anchor} — {reason}' for _, anchor in items)
                reason = f'Обновить ссылку — {reason}'
            else:
                state = 'ok' if again == 'ok' else 'unknown'
        if state == 'unknown':
            failed += 1
            manual.extend(f'{anchor} — {reason}' for _, anchor in items)
            reason = f'Не удалось проверить — {reason}'
        print(refs, '—', reason, flush=True)

    total = len(groups)
    print(f'Уникальных адресов {total}, обновить {outdated}, без результата {failed}.')
    all_unknown = total > 0 and failed == total
    if all_unknown:
        alerts.append('Не удалось проверить ни одного адреса в вишлистах. '
                      'Причины указаны в журнале GitHub Actions.')
    elif alerts:
        alerts.insert(0, '<b>Обновить ссылки</b>')

    if os.environ.get('WISHLIST_SEND_REPORT') == 'true':
        report = [
            '<b>Проверка ссылок вишлистов</b>',
            f'Уникальных адресов — {total}',
            f'Без признаков проблемы — {total - outdated - failed}',
            f'Обновить ссылки — {outdated}',
            f'  Повторные 404/410 — {missing}',
            f'Не удалось проверить — {failed}',
        ]
        repo = os.environ.get('GITHUB_REPOSITORY')
        run = os.environ.get('GITHUB_RUN_ID')
        if repo and run:
            url = escape(f'https://github.com/{repo}/actions/runs/{run}')
            report.append(f'<a href="{url}">Журнал проверки</a>')
        alerts = report + alerts
        if manual:
            alerts.extend(['\n<b>Проверить вручную</b>', *manual])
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
    parser.add_argument('--browser', choices=('headless', 'visible'))
    args = parser.parse_args(argv)
    if args.action == 'notify':
        return notify(args.summary)
    try:
        code, message = check(args.browser)
    except (ImportError, OSError, ValueError, TypeError, KeyError):
        # A YAML parser error can quote entire lines containing shop links.
        code, message = 1, 'Не удалось запустить проверку вишлистов. Проверьте данные и настройки.'
        print(message)
    args.summary.write_text(message, encoding='utf-8')
    return code


if __name__ == '__main__':
    raise SystemExit(main())
