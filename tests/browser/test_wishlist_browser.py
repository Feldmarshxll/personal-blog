"""Run with the optional link-check dependencies and Chromium. No shop traffic."""

import unittest
from playwright.sync_api import sync_playwright

from tools.wishlist_page import browser_probe


class RenderedPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine = cls.enterClassContext(sync_playwright())
        cls.browser = engine.chromium.launch()
        cls.addClassCleanup(cls.browser.close)

    def visit(self, paths, source='/product'):
        with self.browser.new_context(service_workers='block') as context:
            def fixture(route):
                path = route.request.url.removeprefix('https://store.invalid')
                status, body = paths.get(path, (404, 'missing'))
                route.fulfill(status=status, body=body, content_type='text/html; charset=utf-8')

            context.route('**/*', fixture)
            return browser_probe(context, 'https://store.invalid' + source)

    def test_notice_rendered_by_javascript(self):
        state, reason = self.visit({'/product': (200, """
            <main>Загрузка</main>
            <script>setTimeout(() => document.querySelector('main').textContent =
              'Продавец удалил этот товар', 250)</script>
        """)})
        self.assertEqual(state, 'removed')
        self.assertIn('удалил', reason)

    def test_empty_app_shell_does_not_count_as_a_working_page(self):
        state, _ = self.visit({'/product': (200, '<title>Магазин</title><div id="app"></div>')})
        self.assertEqual(state, 'unknown')

    def test_client_navigation_to_homepage(self):
        state, _ = self.visit({'/product': (200, '<script>location.replace("/?utm_source=x")</script>'),
                               '/?utm_source=x': (200, '<h1>Магазин</h1>')})
        self.assertEqual(state, 'home')

    def test_client_navigation_to_block_page_is_not_a_removed_product(self):
        state, _ = self.visit({'/product': (200, '<script>location.replace("/")</script>'),
                               '/': (403, '<h1>Forbidden</h1>')})
        self.assertEqual(state, 'unknown')

    def test_css_hidden_and_recommended_items_do_not_describe_the_offer(self):
        state, _ = self.visit({'/product': (200, """
            <style>.gone {display:none}</style><main><h1>Книга</h1>
            <span class="gone">Товар распродан</span><button>Купить</button></main>
            <aside>Продавец удалил этот товар</aside>
        """)})
        self.assertEqual(state, 'ok')


if __name__ == '__main__':
    unittest.main()
