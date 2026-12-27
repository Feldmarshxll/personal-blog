"""Integration checks with synthetic addresses, without reaching shops or Telegram."""

from contextlib import redirect_stdout
from datetime import date
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import check_wishlist_links as monitor


class ReportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.history = self.root / 'state.json'
        self.table = self.root / 'table.md'
        self.enterContext(patch.dict(os.environ, GITHUB_REPOSITORY='owner/site', GITHUB_RUN_ID='32',
                                    GITHUB_STEP_SUMMARY=str(self.table), WISHLIST_SEND_REPORT='false',
                                    GITHUB_EVENT_NAME='schedule'))
        self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(patch('time.sleep'))

    def links(self, count=10, title='Карточка'):
        items = [{'kind': 'product', 'title': f'{title} {n}', 'id': f'item-{n}',
                  'links': [{'label': 'Вариант', 'url': f'https://private.invalid/{n}'}]}
                 for n in range(count)]
        return monitor.product_links([{'id': 'mine', 'title': 'supme', 'items': items}],
                                     'https://site.test/path/')

    @staticmethod
    def fetch(url):
        return ('ok', 'HTTP 200') if url.endswith('/0') else ('unknown', 'капча (HTTP 200)')

    def test_summary_only_then_monday_then_rerun_with_real_state_file(self):
        links = self.links()
        with patch.dict(os.environ, WISHLIST_SEND_REPORT='true', GITHUB_EVENT_NAME='workflow_dispatch'):
            _, message = monitor.check_groups(links, self.fetch, self.history, date(2026, 12, 27))
        self.assertIn('Не удалось проверить — 9', message)
        self.assertNotIn('Карточка', message)
        self.assertNotIn('private.invalid', self.history.read_text(encoding='utf-8'))
        self.assertNotIn('Карточка', self.history.read_text(encoding='utf-8'))
        table = self.table.read_text(encoding='utf-8')
        self.assertEqual(table.count('Карточка'), 10)
        self.assertNotIn('private.invalid', table)
        _, monday = monitor.check_groups(links, self.fetch, self.history, date(2026, 12, 28))
        self.assertEqual(monday.count('Карточка'), 7)
        self.assertIn('Проверить вручную', monday)
        self.assertEqual(monday.count('капча'), 1)
        self.assertIn('[Полный отчёт](https://github.com/owner/site/actions/runs/32)', monday)
        self.assertNotIn('private.invalid', monday)
        self.assertEqual(monitor.check_groups(links, self.fetch, self.history, date(2026, 12, 28))[1], '')
        self.assertEqual(len(json.loads(self.history.read_text(encoding='utf-8'))['links']), 10)

    def test_invalid_state_does_not_restart_the_queue(self):
        self.history.write_text('{"version":123}', encoding='utf-8')
        with self.assertRaises(ValueError):
            monitor.check_groups(self.links(), self.fetch, self.history)
        self.assertEqual(self.history.read_text(encoding='utf-8'), '{"version":123}')

    def test_markdown_special_characters_cannot_break_the_link(self):
        title = 'Тест *x* [A](B)! +_ ' + chr(96) + r'~>#-=|{}.\C'
        _, message = monitor.check_groups(self.links(2, title), self.fetch, self.history)
        self.assertIn(r'\*x\* \[A\]\(B\)\! \+\_ ', message)
        self.assertIn(r'\~\>\#\-\=\|\{\}\.\\C', message)
        self.assertIn('](https://site.test/path/personal/wishlists/mine/#item-1)', message)
        self.assertIn(r'капча \(HTTP 200\)', message)
        self.assertEqual(monitor.markdown_link('Тест', 'https://a/b)c'), r'[Тест](https://a/b\)c)')

    def test_shared_url_uses_one_line_and_counts_once(self):
        links = self.links(3)
        duplicate = links.pop('https://private.invalid/2')
        links['https://private.invalid/1'].extend(duplicate)
        _, message = monitor.check_groups(links, self.fetch, self.history)
        lines = [line for line in message.splitlines() if 'Карточка' in line]
        self.assertEqual(len(lines), 1)
        self.assertIn('Карточка 1', lines[0])
        self.assertIn('Карточка 2', lines[0])

    def test_many_long_titles_do_not_overflow_or_cut_a_link(self):
        _, msg = monitor.check_groups(self.links(50, 'A' * 800), lambda _: ('removed', 'удалён'),
                                     self.history)
        self.assertLessEqual(len(msg), 4096)
        self.assertIn('Полный отчёт', msg)
        self.assertEqual(msg.count(']('), msg.count(')'))
        self.assertEqual(self.table.read_text(encoding='utf-8').count('item-'), 50)

    def test_older_links_show_the_age_of_the_last_success(self):
        links = self.links(2)
        monitor.check_groups(links, lambda _: ('ok', 'HTTP 200'), self.history, date(2026, 12, 1))
        _, msg = monitor.check_groups(links, self.fetch, self.history, date(2027, 1, 1))
        self.assertIn(r'01\.12\.2026', msg)

    def test_alerts_cannot_crowd_out_the_weekly_selection(self):
        links = self.links(28, '*' * 110)
        def check(url):
            if int(url.rsplit('/',1)[1]) < 20:
                return 'removed', 'продавец удалил товар'
            return 'unknown', 'капча (HTTP 200)'
        _, msg = monitor.check_groups(links, check, self.history)
        self.assertEqual(msg.split('Проверить вручную')[1].count('• '), 7)
        self.assertLessEqual(len(msg.encode('utf-16-le')), 8192)

    def test_outage_message_is_suppressed_until_the_next_incident(self):
        def blocked(_):
            return 'unknown', 'HTTP 503'

        links = self.links(2)
        code, first = monitor.check_groups(links, blocked, self.history, date(2026, 12, 28))
        self.assertEqual(code, 1)
        self.assertIn('ни одного', first)
        self.assertEqual(monitor.check_groups(links, blocked, self.history, date(2027, 1, 4))[1], '')
        monitor.check_groups(links, self.fetch, self.history, date(2027, 1, 5))
        self.assertIn('ни одного', monitor.check_groups(links, blocked, self.history, date(2027, 1, 6))[1])
