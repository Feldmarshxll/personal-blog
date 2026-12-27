"""Exercise the real template engine with published and private content."""

from datetime import date
from html import unescape
from pathlib import Path
import shutil
import unittest

import yaml

import test_generate
from tools.site_builder.__main__ import build
from tools.site_builder.check import check_links


def populate_preview(root):
    """Create isolated, explicitly synthetic content for integration and visual QA."""
    (root / 'content/site.yml').write_text(yaml.safe_dump({
        'name': 'Проверка & шаблоны', 'tagline': 'Единая подпись из YAML',
        'intro': 'Тестовый материал для проверки вёрстки.',
        'categories': [{'id': 'development', 'title': 'Разработка'}],
    }, allow_unicode=True), encoding='utf-8')
    (root / 'content/series.yml').write_text(yaml.safe_dump({'series': [{
        'id': 'build', 'title': 'Серия для проверки', 'description': 'Две части по порядку.',
    }]}, allow_unicode=True), encoding='utf-8')
    posts = [('first', 1, date(2020, 9, 1)), ('second', 2, date(2020, 9, 4)),
             ('private-draft', 3, date(2020, 9, 5)), ('future-post', 4, date(2099, 1, 1))]
    for slug, order, published in posts:
        metadata = dict(title=f'Проверка статьи: часть {order}', date=published,
                        description='Проверяем текст, код, таблицу и связи между публикациями.',
                        category='development', tags=['Python', 'тест & шаблоны'],
                        slug=slug, series='build', series_order=order,
                        authors=['Тестовый автор'], draft=slug == 'private-draft')
        body = ('Вводный абзац с **выделением** и [ссылкой на каталог](../index.md).\n\n'
                '## Подход\n\nКороткий абзац для проверки читаемости.\n\n'
                '```python\nprint("Hello, universe")\n```\n\n'
                '## Результат\n\n| Параметр | Значение |\n| --- | --- |\n| Части | 2 |\n')
        (root / f'content/articles/{slug}.md').write_text(
            '---\n' + yaml.safe_dump(metadata, allow_unicode=True) + '---\n\n' + body,
            encoding='utf-8')
    (root / 'content/projects').mkdir(exist_ok=True)
    for slug, draft in [('example-project', False), ('private-project', True)]:
        metadata = dict(title='Тестовый проект', summary='Проверка карточки проекта.',
                        slug=slug, draft=draft, status='Готов', technologies=['Python'],
                        featured=True, links=[dict(label='Исходники', url='https://example.com/')])
        (root / f'content/projects/{slug}.md').write_text(
            '---\n' + yaml.safe_dump(metadata, allow_unicode=True)
            + '---\n\n## Задача\n\nПроверить отображение проекта.\n', encoding='utf-8')


class RealBuildTests(unittest.TestCase):
    def setUp(self):
        fixture = test_generate.GenerationTests('test_legacy_url_has_new_target')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.root = fixture.root
        repository = Path(__file__).resolve().parents[1]
        shutil.copytree(repository / 'theme', self.root / 'theme')
        shutil.copyfile(repository / 'zensical.toml', self.root / 'zensical.toml')

    def test_empty_sections_hidden_and_whole_owners_are_links(self):
        resume = self.root / 'content/pages/resume.md'
        resume.write_text('---\ntitle: Резюме\ndraft: true\n---\n\nПозже.', encoding='utf-8')
        self.fixture.write_article('later', date=date(2099, 1, 1))
        build(self.root)
        site = self.root / '.build/site'
        self.assertFalse((site / 'blog').exists())
        for path in ('index.html', 'personal/index.html', '404.html', 'sitemap.xml', 'search.json',
                     'personal/wishlists/mine/index.html'):
            html = unescape((site / path).read_text(encoding='utf-8'))
            self.assertNotRegex(html, r'(?<!-)blog/')
            if path in ('index.html', 'personal/index.html'):
                self.assertRegex(html, r'(?s)<a [^>]*href="/personal-blog/personal/wishlists/mine/"[^>]*>'
                                       r'(?:(?!</a>).)*Мой список(?:(?!</a>).)*1 желание.*?</a>')
        self.assertEqual(check_links(site, '/personal-blog/',
                                     'https://feldmarshxll.github.io/personal-blog/'), [])

    def test_counts_follow_wishlist_additions_and_removals(self):
        items = self.fixture.wishlist['items']
        site = self.root / '.build/site'

        def check_count(expected):
            self.fixture.write_list()
            build(self.root)
            for path in ('index.html', 'personal/index.html', 'personal/wishlists/mine/index.html'):
                self.assertIn(f'>{expected}</', (site / path).read_text(encoding='utf-8'), path)

        check_count('1 желание')
        items.append(dict(items[0], id='second-book', title='Вторая книга'))
        check_count('2 желания')
        items.pop()
        check_count('1 желание')

    def test_legacy_redirect_keeps_wish_anchor_and_works_without_scripts(self):
        build(self.root)
        html = unescape((self.root / '.build/site/Старый wishlist/index.html').read_text(encoding='utf-8'))
        self.assertIn('location.hash', html)
        self.assertIn('<noscript><meta http-equiv="refresh" content="0; url=/personal-blog/personal/wishlists/mine/', html)

    def test_home_collections_appear_independently(self):
        projects = self.root / 'content/projects'
        projects.mkdir()
        for published, featured in ((False, False), (True, False), (False, True)):
            with self.subTest(published=published, featured=featured):
                self.fixture.write_article('note', date=date(2020, 1, 1), draft=not published)
                project = dict(title='Проект', slug='case', summary='Описание', status='Готов',
                               featured=featured)
                (projects / 'case.md').write_text(
                    '---\n' + yaml.safe_dump(project, allow_unicode=True) + '---\n\nТекст.\n',
                    encoding='utf-8')
                build(self.root)
                home = unescape((self.root / '.build/site/index.html').read_text(encoding='utf-8'))
                site = self.root / '.build/site'
                self.assertEqual((site / 'blog/articles/index.html').exists(), published)
                self.assertTrue((site / 'blog/projects/index.html').is_file())
                self.assertTrue((site / 'blog/resume/index.html').is_file())
                self.assertFalse((site / 'blog/series/index.html').exists())
                self.assertEqual(check_links(site, '/personal-blog/',
                                             'https://feldmarshxll.github.io/personal-blog/'), [])
                self.assertEqual('Последние статьи' in home, published)
                self.assertEqual('Избранные проекты' in home, featured)
                self.assertEqual(home.count('href="/personal-blog/blog/articles/note/"'), int(published))
                self.assertEqual(home.count('href="/personal-blog/blog/projects/case/"'), int(featured))

    def test_templates_routes_metadata_and_publication_boundary(self):
        root = self.root
        populate_preview(root)

        build(root)
        output = root / '.build/site'
        read = lambda path: (output / path).read_text(encoding='utf-8')
        self.assertEqual(check_links(output, '/personal-blog/',
                                     'https://feldmarshxll.github.io/personal-blog/'), [])
        for path in ('index.html', 'blog/articles/first/index.html',
                     'blog/projects/example-project/index.html', '404.html'):
            html = read(path)
            self.assertIn('Проверка &amp; шаблоны', html)
            self.assertIn('Единая подпись из YAML', html)
            self.assertNotIn('Feldmarshxll', html)
        first = unescape(read('blog/articles/first/index.html'))
        second = unescape(read('blog/articles/second/index.html'))
        self.assertIn('Следующая часть', first)
        self.assertIn('/personal-blog/blog/articles/second/', first)
        self.assertNotIn('Предыдущая часть', first)
        self.assertIn('Предыдущая часть', second)
        self.assertNotIn('Следующая часть', second)
        self.assertIn('<table>', first)
        self.assertIn('Hello, universe', first)
        self.assertIn('1 сентября 2020', first)
        self.assertIn('Тестовый автор', first)
        series = unescape(read('blog/series/build/index.html'))
        self.assertLess(series.index('articles/first/'), series.index('articles/second/'))
        homepage = unescape(read('index.html'))
        self.assertLess(homepage.index('articles/second/'), homepage.index('articles/first/'))
        self.assertIn('/personal-blog/blog/projects/example-project/', homepage)
        all_html = '\n'.join(p.read_text(encoding='utf-8') for p in output.rglob('*.html'))
        for slug in ('private-draft', 'future-post', 'private-project'):
            self.assertNotIn(slug, all_html)
        for folder in ('articles/private-draft', 'articles/future-post', 'projects/private-project'):
            self.assertFalse((output / 'blog' / folder).exists())


if __name__ == '__main__':
    unittest.main()
