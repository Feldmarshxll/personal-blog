"""Exercise the monitor offline. No shop or Telegram credentials are needed."""

from contextlib import chdir, redirect_stderr, redirect_stdout
from http.client import HTTPMessage
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.response import addinfourl

import yaml

from tools import check_wishlist_links as monitor

ROOT = Path(__file__).resolve().parents[1]


def run_command(*args):
    log = StringIO()
    with redirect_stdout(log), redirect_stderr(log):
        code = monitor.main(list(args))
    return code, log.getvalue()


SHOP = 'https://store.invalid/one'
OTHER = 'https://store.invalid/two'


def reply(code=200, data='Product', url=SHOP, location=None, charset='utf-8'):
    headers = HTTPMessage()
    headers['Content-Type'] = f'text/html; charset={charset}'
    if location:
        headers['Location'] = location
    fp = BytesIO(data.encode(charset))
    if code >= 400:
        return HTTPError(url, code, 'private response', headers, fp)
    response = addinfourl(fp, headers, url, code)
    response.msg = 'private response'
    return response


class CheckTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(chdir(folder.name))
        Path('content/wishlists').mkdir(parents=True)
        Path('zensical.toml').write_text(
            '[project]\nsite_url = "https://site.invalid/base/"\n', encoding='utf-8')
        self.wishlist('his', 'Feldmarshxll', 'cube', 'Кубик', [('Синий', SHOP)])
        self.wishlist('mine', 'supme', 'book', 'Книга <A>',
                      [('Том & 1', SHOP), ('Том 2', OTHER)])
        self.path = Path('summary.md')
        self.enterContext(patch.dict(os.environ, GITHUB_EVENT_NAME='workflow_dispatch',
                                     GITHUB_REPOSITORY='', GITHUB_RUN_ID='', GITHUB_OUTPUT='',
                                     WISHLIST_SEND_REPORT='false', GITHUB_STEP_SUMMARY=''))
        self.enterContext(patch('socket.create_connection', side_effect=AssertionError))
        self.fetch = self.enterContext(patch('urllib.request.HTTPSHandler.https_open'))
        for target in ('HTTPHandler.http_open', 'FTPHandler.ftp_open'):
            self.enterContext(patch('urllib.request.' + target, side_effect=AssertionError))
        self.sleep = self.enterContext(patch('time.sleep'))

    def wishlist(self, slug, owner, key, title, variants):
        data = {
            'id': slug, 'title': owner, 'categories': [{'id': 'cat', 'title': 'Тест'}],
            'items': [{
                'id': key, 'title': title, 'kind': 'product', 'status': 'wanted',
                'category': 'cat',
                'links': [{'label': label, 'url': url} for label, url in variants],
            }],
            'footer_links': [{'label': 'Вниз', 'url': 'https://footer.invalid'}],
        }
        Path(f'content/wishlists/{slug}.yml').write_text(yaml.safe_dump(data), encoding='utf-8')

    def check(self, *replies, expected=0):
        self.fetch.side_effect = replies
        code, log = run_command('check', str(self.path))
        self.assertEqual(code, expected, log)
        self.assertNotRegex(log, r'https?://|\.invalid|private response')
        return log, self.path.read_text(encoding='utf-8')

    def test_only_completed_observations_can_publish_state_even_on_total_outage(self):
        output = Path('outputs')
        state = Path('state.json')
        with patch.dict(os.environ, GITHUB_OUTPUT=str(output), WISHLIST_SEND_REPORT='true'):
            self.fetch.side_effect = [reply(403), reply(429, url=OTHER)]
            code, _ = run_command('check', str(self.path), '--state', str(state))
            self.assertEqual(code, 1)
            self.assertTrue(output.exists())
            self.assertEqual(output.read_text().splitlines(), ['ready=true'])
            self.assertEqual(len(json.loads(state.read_text())['links']), 2)
            output.write_text('')
            state.write_text('broken')
            code, _ = run_command('check', str(self.path), '--state', str(state))
            self.assertEqual(code, 1)
            self.assertEqual(output.read_text(), '')
            self.assertEqual(state.read_text(), 'broken')

    def test_checks_product_urls_once_and_flags_shared_addresses_even_when_available(self):
        log, summary = self.check(reply(), reply(url=OTHER))
        self.assertEqual([call.args[0].full_url for call in self.fetch.call_args_list], [SHOP, OTHER])
        self.sleep.assert_not_called()
        self.assertIn('his/#cube', log)
        self.assertIn('mine/#book', log)
        self.assertIn('свер', log.lower())
        self.assertNotIn('Кубик', log)
        self.assertEqual(summary, '')

    def test_optional_report_counts_unique_addresses_even_without_missing_products(self):
        with patch.dict(os.environ, WISHLIST_SEND_REPORT='false'):
            _, quiet = self.check(reply(), reply(403, url=OTHER))
        self.assertEqual(quiet, '')
        with patch.dict(os.environ, WISHLIST_SEND_REPORT='true'):
            _, report = self.check(reply(), reply(403, url=OTHER))
        self.assertIn('Уникальных адресов — 2', report)
        self.assertIn('Без признаков проблемы — 1', report)
        self.assertIn('Повторные 404/410 — 0', report)
        self.assertIn('Не удалось проверить — 1', report)
        self.assertNotIn('store.invalid', report)

    def test_manual_summary_includes_totals_and_link_to_the_run_without_items(self):
        with patch.dict(os.environ, WISHLIST_SEND_REPORT='true',
                        GITHUB_REPOSITORY='owner/site', GITHUB_RUN_ID='321'):
            _, report = self.check(reply(404), reply(410), reply(url=OTHER))
        self.assertIn('Повторные 404/410 — 1', report)
        self.assertNotIn('/his/#cube', report)
        self.assertNotIn('/mine/#book', report)
        self.assertIn('*Проверка ссылок вишлистов*', report)
        self.assertIn('https://github.com/owner/site/actions/runs/321', report)

    def test_report_keeps_failure_status_if_all_stores_are_blocked(self):
        with patch.dict(os.environ, WISHLIST_SEND_REPORT='true'):
            _, report = self.check(reply(429), reply(403, url=OTHER), expected=1)
        self.assertIn('Не удалось проверить — 2', report)
        self.assertIn('ни одного', report)

    def test_product_notice_in_a_successful_page_needs_confirmation_and_names_only_its_link(self):
        for html, reason in [
            ('<h1>Продавец <span>удалил</span> этот&nbsp;товар</h1>', 'продавец удалил товар'),
            ('<div>ТОВАР\u202fРАСПРОДАН!</div>', 'товар распродан'),
            ('<p>Объявление <b>снято</b> с\nпубликации.</p>', 'объявление снято с публикации'),
            ('<section>Товар закончился</section>', 'нет в наличии'),
            ('<h1>Этот товар больше недоступен</h1>', 'нет в наличии'),
            ('<style>' + ' ' * 70000 + '</style><h2>Товар распродан</h2>', 'товар распродан'),
        ]:
            with self.subTest(reason=reason):
                self.sleep.reset_mock()
                log, summary = self.check(reply(), reply(data=html, url=OTHER),
                                          reply(data=html, url=OTHER))
                self.sleep.assert_called_once_with(2)
                if reason in ('товар распродан', 'нет в наличии'):
                    self.assertIn(reason, log.lower())
                    self.assertEqual(summary, '')
                    continue
                self.assertIn('Обновить', log)
                self.assertIn(reason, summary.lower())
                self.assertIn('Том 2', summary)
                self.assertNotIn('Том & 1', summary)
                self.assertNotIn('Кубик', summary)

    def test_redirect_to_store_root_counts_once_across_both_lists(self):
        root = 'https://www.store.invalid/?utm_source=offer'
        with patch.dict(os.environ, WISHLIST_SEND_REPORT='true'):
            log, summary = self.check(reply(302, location=root), reply(url=root),
                                      reply(301, location=root), reply(url=root), reply(url=OTHER))
        self.assertIn('главную', log)
        self.assertIn('Обновить ссылки — 1', summary)
        self.assertIn('Повторные 404/410 — 0', summary)
        self.assertNotIn('Кубик', summary)
        self.assertNotIn('Том & 1', summary)
        self.assertNotIn('Том 2', summary)
        self.assertNotIn('utm_source', log)

    def test_intentional_homepage_and_regular_product_redirects_are_quiet(self):
        self.wishlist('his', 'Feldmarshxll', 'car', 'Авто', [('Сайт', 'https://store.invalid')])
        self.wishlist('mine', 'supme', 'book', 'Книга', [('Купить', OTHER)])
        log, summary = self.check(reply(url='https://www.store.invalid/'),
                                  reply(url='https://store.invalid/product/book/'))
        self.assertEqual(summary, '')
        self.sleep.assert_not_called()

    def test_challenges_and_server_errors_take_priority_over_an_unavailable_product_or_root(self):
        for response in [
            reply(403, 'Товар распродан', url='https://store.invalid/'),
            reply(429, 'Объявление снято с публикации'),
            reply(503, 'Продавец удалил этот товар'),
            reply(data='CAPTCHA Товар распродан', url='https://store.invalid/'),
            reply(data='<title>Похоже, нет соединения</title>', url='https://store.invalid/'),
        ]:
            with self.subTest(status=response.status):
                log, summary = self.check(response, reply(url=OTHER))
                self.assertIn('Не удалось проверить', log)
                self.assertEqual(summary, '')
                self.sleep.assert_not_called()

    def test_hidden_and_related_offers_or_faq_do_not_trigger_warnings(self):
        for template in ['<script>{}</script>', '<style>{}</style>', '<template>{}</template>',
                         '<div hidden><span>{}</span></div>', '<div aria-hidden="true">{}</div>',
                         '<div style="display: none">{}</div>', '<aside>{}</aside>',
                         '<section class="recommendations">{}</section>',
                         '<div>Что делать, если {}?</div>']:
            with self.subTest(template=template):
                html = '<h1>Доступный товар</h1>' + template.format('Товар распродан')
                _, summary = self.check(reply(data=html), reply(url=OTHER))
                self.assertEqual(summary, '')
                self.sleep.assert_not_called()

    def test_unconfirmed_notice_is_not_reported_as_a_missing_product(self):
        for next_reply in [reply(), reply(429), reply(data='Проверка CAPTCHA')]:
            _, summary = self.check(reply(data='Товар распродан'), next_reply, reply(url=OTHER))
            self.assertEqual(summary, '')

    def test_manual_report_separates_blocked_offers_from_actionable_and_healthy_ones(self):
        with patch.dict(os.environ, WISHLIST_SEND_REPORT='true'):
            _, summary = self.check(reply(data='Продавец удалил этот товар'),
                                    reply(data='Продавец удалил этот товар'), reply(403, url=OTHER))
        self.assertIn('Обновить ссылки — 1', summary)
        self.assertIn('Не удалось проверить — 1', summary)
        self.assertIn('без признаков проблемы — 0', summary.lower())
        self.assertNotIn('Проверить вручную', summary)
        self.assertNotIn('Кубик', summary)
        self.assertNotIn('Том 2', summary)
        self.assertNotIn('store.invalid', summary)

    def test_redirect_to_store_with_www_is_followed(self):
        destination = 'https://www.store.invalid/item'
        _, summary = self.check(reply(302, location=destination), reply(url=destination),
                                reply(url=OTHER))
        self.assertEqual([call.args[0].full_url for call in self.fetch.call_args_list],
                         [SHOP, destination, OTHER])
        self.assertEqual(summary, '')

    def test_untrusted_redirects_remain_inconclusive(self):
        for link in ('https://other.invalid/shop', 'https://store.invalid:8443/path',
                     'https://user@store.invalid', 'http://store.invalid', 'ftp://store.invalid'):
            with self.subTest(link=link):
                self.fetch.reset_mock()
                log, summary = self.check(reply(302, location=link), reply(url=OTHER))
                self.assertEqual([call.args[0].full_url for call in self.fetch.call_args_list],
                                 [SHOP, OTHER])
                self.assertIn('Не удалось проверить', log)
                self.assertIn('пере', log)
                self.assertEqual(summary, '')

    def test_no_product_links_is_a_quiet_run(self):
        self.wishlist('his', 'Feldmarshxll', 'cube', 'Кубик', [])
        self.wishlist('mine', 'supme', 'book', 'Книга', [])
        self.path.write_text('old warning', encoding='utf-8')
        _, summary = self.check()
        self.assertEqual(summary, '')
        self.fetch.assert_not_called()

    def test_bad_input_produces_a_sanitized_failure_without_fetching_anything(self):
        Path('content/wishlists/his.yml').write_text(f'items: [{SHOP}', encoding='utf-8')
        log, summary = self.check(expected=1)
        self.assertIn('вишлист', log.lower())
        self.assertNotIn('store.invalid', summary)
        self.assertIn('провер', summary)
        self.fetch.assert_not_called()

    def test_failed_rechecks_of_every_address_warn_about_the_run_only(self):
        log, summary = self.check(reply(404), reply(503), reply(410, url=OTHER),
                                  TimeoutError(OTHER), expected=1)
        self.assertEqual(log.count('Не удалось проверить'), 2)
        self.assertIn('503', log)
        self.assertIn('тайм-аут', log.lower())
        self.assertIn('ни одного', summary)
        self.assertNotIn('href', summary)

    def test_stateless_local_previews_do_not_share_alerts(self):
        _, first = self.check(reply(), reply(410, url=OTHER), reply(410, url=OTHER))
        _, second = self.check(reply(), reply(410, url=OTHER), reply(410, url=OTHER))
        _, recovered = self.check(reply(), reply(url=OTHER))
        self.assertIn('Том 2', first)
        self.assertNotIn('Том & 1', first)
        self.assertEqual(first, second)
        self.assertEqual(recovered, '')

    def test_partial_captcha_or_block_is_report_only(self):
        examples = [
            ('CAPTCHA', SHOP, 'капч'),
            ('Access Denied', SHOP, 'блокиров'),
            ('<h1>Доступ временно ограничен</h1>', SHOP, 'блокиров'),
            ('<title>Verify you are human</title>', SHOP, 'капч'),
            ('<title>Ой!</title><form action="/checkcaptcha">', SHOP, 'капч'),
            ('<title>Checking your browser...</title>', SHOP, 'блокиров'),
            ('<title>Подтвердите, что вы не робот</title>', SHOP, 'капч'),
            ('<title>Just a moment...</title>', SHOP, 'блокиров'),
            ('', 'https://store.invalid/showcaptcha?next=one', 'капч'),
        ]
        for data, url, reason in examples:
            with self.subTest(data=data, url=url):
                log, summary = self.check(
                    reply(data=data, url=url),
                    reply(data='<title>Book</title><script src="/recaptcha.js">', url=OTHER))
                self.assertEqual(log.count('Не удалось проверить'), 1)
                self.assertIn(reason, log.lower())
                self.assertNotIn('<title>', log)
                self.assertEqual(summary, '')
        self.sleep.assert_not_called()

    def test_when_all_checks_are_blocked_the_run_fails_with_one_general_warning(self):
        log, summary = self.check(reply(data='<title>CAPTCHA</title>'),
                                  reply(data='<title>Access Denied</title>'), expected=1)
        self.assertIn('капч', log.lower())
        self.assertIn('блокиров', log.lower())
        self.assertIn('ни одного', summary)
        self.assertNotIn('Кубик', summary)
        self.assertNotIn('Книга', summary)

    def test_captcha_in_declared_legacy_charset_is_not_a_missing_product(self):
        page = '<title>Подтвердите, что вы не робот</title>'
        log, summary = self.check(reply(404), reply(404, page, charset='windows-1251'), reply(url=OTHER))
        self.assertIn('капча', log)
        self.assertEqual(summary, '')

    def test_unknown_charset_does_not_interrupt_other_shops(self):
        response = reply(410, '<h1>Доступ к сайту ограничен</h1>')
        response.headers.replace_header('Content-Type', 'text/html; charset=unknown-encoding')
        log, summary = self.check(reply(410), response, reply(url=OTHER))
        self.assertIn('блокировка', log)
        self.assertIn('mine/#book [2] — HTTP 200', log)
        self.assertEqual(summary, '')

    def test_challenge_in_a_404_body_cancels_the_alert(self):
        examples = [
            ('<h1>Доступ к сайту ограничен</h1>', 'блокиров'),
            ('<h1>Are you a robot?</h1>', 'капч'),
            ('<html><body>Доступ временно ограничен</body></html>', 'блокиров'),
            ('<h1><span>Verify you are human</span></h1>', 'капч'),
            ('<title>Ой!</title><button>Я&nbsp;не <span>робот</span></button>', 'капч'),
            ('<div>Подтвердите, что <b>вы</b> \n не&nbsp;робот</div>', 'капч'),
        ]
        for page, reason in examples:
            with self.subTest(page=page):
                log, summary = self.check(reply(404), reply(404, page), reply(url=OTHER))
                self.assertEqual(summary, '')
                self.assertIn('Не удалось проверить', log)
                self.assertIn(reason, log)

    def test_captcha_words_in_scripts_and_styles_do_not_hide_a_working_page(self):
        for code in ('<script>const text = "Подтвердите, что вы не робот"</script>',
                     '<style>.hint::after { content: "Вы не робот" }</style>',
                     '<script>const path = "/checkcaptcha"</script>'):
            with self.subTest(code=code):
                log, _ = self.check(reply(data=code + '<h1>Товар</h1>'), reply(url=OTHER))
                self.assertNotIn('Не удалось проверить', log)

    def test_partial_outages_never_trigger_retries_or_notifications(self):
        examples = [
            (reply(403), 'блокиров'), (reply(429), '429'), (reply(503), '503'),
            (reply(404, '<title>Captcha</title>'), 'капч'),
            (reply(410, '<title>Доступ ограничен</title>'), 'блокиров'),
            (URLError(TimeoutError(SHOP)), 'тайм-аут'), (TimeoutError(SHOP), 'тайм-аут'),
            (URLError(SHOP), 'сети'),
        ]
        for error, reason in examples:
            with self.subTest(reason=reason):
                log, summary = self.check(error, reply(url=OTHER))
                self.assertEqual(log.count('Не удалось проверить'), 1)
                self.assertIn(reason, log.lower())
                self.assertEqual(summary, '')
        self.sleep.assert_not_called()

    def test_recovered_or_inconclusive_recheck_stays_quiet(self):
        for second in (reply(), reply(429), TimeoutError(SHOP), reply(data='<title>Captcha</title>')):
            with self.subTest(second=second):
                log, summary = self.check(reply(404), second, reply(url=OTHER))
                self.assertIn('404', log)
                self.assertEqual(summary, '')

    def test_consecutive_missing_responses_include_all_affected_wishes_and_only_bad_variants(self):
        for first in (404, 410):
            for second in (404, 410):
                with self.subTest(first=first, second=second):
                    self.sleep.reset_mock()
                    self.fetch.reset_mock()
                    log, summary = self.check(reply(first), reply(second), reply(503, url=OTHER))
                    self.assertEqual([call.args[0].full_url for call in self.fetch.call_args_list],
                                     [SHOP, SHOP, OTHER])
                    self.assertEqual(self.sleep.call_count, 1)
                    self.assertGreater(self.sleep.call_args.args[0], 0)
                    self.assertIn('503', log)
                    for part in ('Feldmarshxll · Кубик', 'Синий', r'supme · Книга <A\>',
                                 'Том & 1', str(first), str(second),
                                 'https://site.invalid/base/personal/wishlists/his/#cube',
                                 'https://site.invalid/base/personal/wishlists/mine/#book'):
                        self.assertIn(part, summary)
                    self.assertNotRegex(summary, r'Том 2|store\.invalid|503')


class NotificationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'summary.md'
        self.path.write_text('private summary', encoding='utf-8')
        self.enterContext(patch.object(os, 'environ', {
            'TELEGRAM_BOT_TOKEN': 'fake-token', 'TELEGRAM_CHAT_ID': 'fake-chat',
        }))
        self.connect = self.enterContext(patch('http.client.HTTPSConnection'))

    def test_notification_without_secrets_is_skipped(self):
        result = subprocess.run(
            [sys.executable, '-m', 'tools.check_wishlist_links', 'notify', self.path],
            cwd=ROOT, env={'PYTHONUTF8': '1'}, text=True, encoding='utf-8',
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('отключ', result.stdout)
        self.assertNotIn('private summary', result.stdout)

    def test_empty_summary_and_incomplete_settings_make_no_request(self):
        self.path.write_text('', encoding='utf-8')
        self.assertEqual(run_command('notify', str(self.path))[0], 0)
        self.path.write_text('private summary', encoding='utf-8')
        for key in ('TELEGRAM_BOT_TOKEN', 'TELEGRAM_CHAT_ID'):
            with self.subTest(key=key), patch.dict(os.environ, {key: ''}):
                self.assertEqual(run_command('notify', str(self.path))[0], 0)
        self.connect.assert_not_called()

    def test_single_post_to_telegram_uses_request_body_for_message_and_chat(self):
        connection = self.connect.return_value
        response = connection.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"ok":true,"result":{"entities":[{"type":"bold"},{"type":"text_link"}]}}'
        code, log = run_command('notify', str(self.path))
        self.assertEqual(code, 0)
        self.assertIn('Telegram принял сообщение', log)
        self.assertIn('MarkdownV2', log)
        self.assertIn('ссылок 1', log)
        self.assertEqual(self.connect.call_args.args[0], 'api.telegram.org')
        self.assertEqual(connection.request.call_count, 1)
        method, path, body = connection.request.call_args.args[:3]
        self.assertEqual((method, path), ('POST', '/botfake-token/sendMessage'))
        data = json.loads(body)
        self.assertEqual(data['chat_id'], 'fake-chat')
        self.assertEqual(data['text'], 'private summary')
        self.assertEqual(data['parse_mode'], 'MarkdownV2')
        self.assertNotRegex(log, r'fake-|telegram\.org|private summary')

    def test_delivery_errors_fail_without_leaking_details_or_retrying(self):
        response = self.connect.return_value.getresponse.return_value
        for status, body in [(302, b'fake-token'), (400, b'fake-chat'),
                             (200, b'{"ok":false}'), (200, b'bad payload'),
                             (200, TimeoutError('fake-token, fake-chat'))]:
            with self.subTest(status=status, body=body):
                self.connect.reset_mock()
                response.status = status
                response.read.side_effect = [body]
                code, log = run_command('notify', str(self.path))
                self.assertEqual(code, 1)
                self.assertIn('Telegram', log)
                self.assertNotIn('Telegram принял сообщение', log)
                self.assertNotRegex(log, r'fake-|telegram\.org|payload|private summary')
                self.assertEqual(self.connect.return_value.request.call_count, 1)


if __name__ == '__main__':
    unittest.main()
