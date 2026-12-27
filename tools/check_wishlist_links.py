"""Check shop links independently of site builds and optionally notify Telegram."""

import argparse
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from html import escape
import http.client
import json
import os
from pathlib import Path
import re
import time
from urllib import request

from .wishlist_history import BROKEN, INCONCLUSIVE, OUT_OF_STOCK, decide, link_key


@dataclass(frozen=True)
class Offer:
    ref: str
    title: str
    href: str
    sole: bool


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
                offer = Offer(f'{ref} [{index}]', ' '.join(title.split()), href, len(item['links']) == 1)
                grouped.setdefault(link['url'], []).append(offer)
    return grouped


def check(browser=None, state_path=None):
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
                    return check_groups(groups, lambda url: browser_probe(
                        context, url, interactive=interactive), state_path)
    opener = request.build_opener(ShopRedirects(), request.ProxyHandler({}))
    return check_groups(groups, lambda url: probe(opener, url), state_path)


def inspect_link(fetch, url):
    kind, reason = fetch(url)
    if kind in ('ok', 'unknown'):
        return kind, reason
    time.sleep(2)
    again, second = fetch(url)
    if kind == 'missing' or kind != again:
        reason += f', повторно {second}'
    return (kind if again == kind else 'suspicious'), reason


def markdown(text):
    return re.sub(r'([_*\[\]()~\x60>#+\-=|{}.!\\])', r'\\\1', text)


def markdown_link(label, url):
    target = url.replace('\\', '\\\\').replace(')', '\\)')
    return f'[{markdown(label)}]({target})'


def offer_line(offers, reason):
    # Shared shop addresses use a single slot. The full table has all variants.
    labels = []
    for item in offers[:2]:
        title = item.title if len(item.title) <= 80 else item.title[:79] + '…'
        labels.append(markdown_link(title, item.href))
    if len(offers) > 2:
        labels.append(f'ещё {len(offers) - 2}')
    return '• ' + ' и '.join(labels) + (' — ' + markdown(reason) if reason else '')


def telegram_report(groups, results, snapshot, alerts, batch, report, outage):
    kinds = [kind for kind, _ in results.values()]
    lines = []
    if report:
        lines = [
            '*Проверка ссылок вишлистов*',
            f'Уникальных адресов — {len(groups)}',
            f'Без признаков проблемы — {kinds.count("ok")}',
            f'Обновить ссылки — {sum(k in BROKEN for k in kinds)}',
            f'Повторные 404/410 — {kinds.count("missing")}',
            f'Нет в наличии — {sum(k in OUT_OF_STOCK for k in kinds)}',
            f'Не удалось проверить — {sum(k in INCONCLUSIVE for k in kinds)}',
        ]
    if outage:
        lines.append('Не удалось проверить ни одного адреса в вишлистах')
    if not (lines or alerts or batch):
        return ''

    repo, run = os.getenv('GITHUB_REPOSITORY'), os.getenv('GITHUB_RUN_ID')
    footer = []
    if repo and run:
        footer = ['', markdown_link('Полный отчёт', f'https://github.com/{repo}/actions/runs/{run}')]

    # Reserve room for all seven review slots before adding any incident details.
    review = []
    if batch:
        review = ['', f'*Проверить вручную — {len(batch)}*']
        reasons = {results[url][1] for url in batch}
        common = len(reasons) == 1 and len(batch) > 1
        if common:
            review.append('_' + markdown(next(iter(reasons))) + '_')
        for url in batch:
            last_ok = snapshot['links'][link_key(url)].get('last_ok')
            detail = '' if common else results[url][1]
            if last_ok:
                detail = 'последняя проверка без проблем ' + date.fromisoformat(last_ok).strftime('%d.%m.%Y')
            review.append(offer_line(groups[url], detail))

    if alerts:
        lines.append(f'*Обновить ссылки — {len(alerts)}*')
        for index, url in enumerate(alerts):
            kind, reason = results[url]
            row = snapshot['links'][link_key(url)]
            if kind in INCONCLUSIVE:
                reason = 'проблема подтверждена ' + row['known_on'] + ', сейчас нет доступа'
            line = offer_line(groups[url], reason)
            candidate = '\n'.join(lines + [line] + review + footer)
            if index >= 7 or len(candidate.encode('utf-16-le')) > 8000:
                lines.append(f'Ещё {len(alerts) - index} в полном отчёте')
                break
            lines.append(line)
    return '\n'.join(lines + review + footer).strip()


def job_summary(groups, results, snapshot, batch):
    path = os.getenv('GITHUB_STEP_SUMMARY')
    if not path:
        return
    lines = ['## Ссылки вишлистов', '',
             f'Уникальных адресов — {len(groups)}. В подборке недели — {len(batch)}.', '',
             '| Желание и вариант | Сейчас | Последняя успешная проверка | В подборке |',
             '| --- | --- | --- | --- |']
    for url, offers in groups.items():
        row = snapshot['links'][link_key(url)]
        reason = results[url][1]
        if results[url][0] == 'suspicious':
            reason = 'требует подтверждения — ' + reason
        if results[url][0] in INCONCLUSIVE and row.get('last_known') in BROKEN:
            reason += ' (ранее подтверждена проблема)'
        for offer in offers:
            label = escape(offer.title).replace('|', r'\|').replace('[', r'\[').replace(']', r'\]')
            lines.append(f'| [{label}]({offer.href}) | {reason} | {row.get("last_ok", "—")} '
                         f'| {"Да" if url in batch else "—"} |')
    with Path(path).open('a', encoding='utf-8') as output:
        output.write('\n'.join(lines) + '\n')


def check_groups(groups, fetch, state_path=None, day=None):
    previous = {}
    if state_path and state_path.exists():
        previous = json.loads(state_path.read_text(encoding='utf-8'))
        if (not isinstance(previous, dict) or previous.get('version') != 1
                or not isinstance(previous.get('links'), dict)):
            raise ValueError('Invalid wishlist history')
    day = day or datetime.now(timezone(timedelta(hours=3))).date()
    report = os.getenv('WISHLIST_SEND_REPORT') == 'true'
    weekly = os.getenv('GITHUB_EVENT_NAME') == 'schedule'
    results = {}
    for url, items in groups.items():
        refs = ', '.join(item.ref for item in items)
        if len(items) > 1:
            print('Общая ссылка, сверить вручную —', refs)
        kind, reason = results[url] = inspect_link(fetch, url)
        if kind in BROKEN:
            reason = f'Обновить ссылку — {reason}'
        elif kind in INCONCLUSIVE:
            reason = f'Не удалось проверить — {reason}'
        print(refs, '—', reason, flush=True)

    kinds = {url: kind for url, (kind, _) in results.items()}
    sole = {url for url, items in groups.items() if any(item.sole for item in items)}
    snapshot, alerts, batch = decide(previous, kinds, sole, day, weekly=weekly, report=report)
    failed = sum(k in INCONCLUSIVE for k in kinds.values())
    outdated = sum(k in BROKEN for k in kinds.values())
    all_unknown = bool(groups) and failed == len(groups)
    outage = all_unknown and (report or previous.get('outage_alert') != snapshot.get('outage_alert'))
    print(f'Уникальных адресов {len(groups)}, обновить {outdated}, без результата {failed}.')
    print(f'Новых уведомлений и напоминаний {len(alerts)}, в подборке недели {len(batch)}.')
    message = telegram_report(groups, results, snapshot, alerts, batch, report, outage)
    job_summary(groups, results, snapshot, batch)
    if state_path:
        temporary = state_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(snapshot, sort_keys=True, indent=2) + '\n', encoding='utf-8')
        temporary.replace(state_path)
    return int(all_unknown), message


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
            'chat_id': chat_id, 'text': message, 'parse_mode': 'MarkdownV2',
            'link_preview_options': {'is_disabled': True},
        }).encode()
        # A direct connection never follows redirects with the token or chat ID.
        with closing(http.client.HTTPSConnection('api.telegram.org', timeout=15)) as conn:
            conn.request('POST', f'/bot{token}/sendMessage', body,
                         {'Content-Type': 'application/json'})
            response = conn.getresponse()
            receipt = json.loads(response.read()) if response.status == 200 else {}
            if receipt.get('ok') is True:
                print('Telegram принял сообщение.')
                entities = [e.get('type') for e in receipt.get('result', {}).get('entities', [])]
                print(f'MarkdownV2 — жирных фрагментов {entities.count("bold")}, '
                      f'ссылок {entities.count("text_link")}.')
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
    parser.add_argument('--state', type=Path)
    parser.add_argument('--browser', choices=('headless', 'visible'))
    args = parser.parse_args(argv)
    if args.action == 'notify':
        return notify(args.summary)
    try:
        code, message = check(args.browser, args.state)
    except (ImportError, OSError, ValueError, TypeError, KeyError):
        # A YAML parser error can quote entire lines containing shop links.
        code, message = 1, 'Не удалось запустить проверку вишлистов — проверьте данные и настройки'
        print(message)
        args.summary.write_text(message, encoding='utf-8')
        return code
    args.summary.write_text(message, encoding='utf-8')
    if args.state and os.getenv('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as output:
            print('ready=true', file=output)
    return code


if __name__ == '__main__':
    raise SystemExit(main())
