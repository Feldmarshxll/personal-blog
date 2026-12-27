"""Stage deterministic public Markdown without editing authored sources."""

from datetime import date
from copy import deepcopy
import os
from pathlib import Path, PurePosixPath
import shutil
import tomllib
from urllib.parse import urlsplit

import yaml

from .catalog import decorate, summary
from .content import load_articles, load_projects, load_series, load_site, load_wishlists, read_markdown
from .markup import anchor, cards, h, intro, taxonomy_links, wishlist_html
from .validation import boolean, fail, inside


def settings(root):
    source = root / 'zensical.toml'
    try:
        project = tomllib.loads(source.read_text(encoding='utf-8'))['project']
    except (OSError, ValueError, KeyError) as exc:
        fail(source, str(exc))
    for field, expected in (('docs_dir', '.build/docs'), ('site_dir', '.build/site')):
        if project.get(field) != expected:
            fail(source, f'{field} должен быть {expected}')
    base = urlsplit(project.get('site_url', '')).path.rstrip('/') + '/'
    if not base.startswith('/') or '..' in base.split('/'):
        fail(source, 'некорректный site_url')
    if project.get('extra', {}).get('base_path') != base:
        fail(source, f'extra.base_path должен совпадать с путём site_url: {base}')
    inside(root / '.build', root)
    inside(root / '.build/docs', root / '.build')
    inside(root / '.build/site', root / '.build')
    return project, base


def _page(pages, path, title, body, *, source='генерируемый каталог', **metadata):
    # foo.md and foo/index.md are distinct files but produce the same URL.
    route = PurePosixPath(path).with_suffix('')
    if route.name.casefold() == 'index':
        route = route.parent
    key = str(route).casefold()
    if key in pages:
        previous = pages[key]
        fail(source, f'конфликт адреса {path} с {previous["path"]} ({previous["source"]})')
    meta = dict(title=title, template='main.html')
    meta.update(metadata)
    pages[key] = dict(path=path, meta=meta, body=body, source=source)


def _assets(root):
    files = {}
    for folder in ('theme/assets', 'content/assets'):
        source = root / folder
        if source.is_dir():
            for path in sorted(source.rglob('*')):
                if path.is_file():
                    inside(path, source)
                    relative = path.relative_to(source)
                    key = relative.as_posix().casefold()
                    if key in files:
                        fail(path, f'конфликт файла assets/{relative} с {files[key][0]}')
                    files[key] = (path, relative)
    return files.values()


def _runtime_config(root, project, site):
    config = deepcopy(project)
    config.update(site_name=site['name'], site_description=site['tagline'])
    config.update(docs_dir='docs', site_dir='site')
    theme = config.get('theme', {})
    if theme.get('custom_dir'):
        theme['custom_dir'] = os.path.relpath(root / theme['custom_dir'], root / '.build').replace('\\', '/')
    config.setdefault('extra', {})['site'] = site
    return yaml.safe_dump(config, allow_unicode=True, sort_keys=False)


def _count_label(count):
    if 11 <= count % 100 <= 14:
        noun = 'желаний'
    elif count % 10 == 1:
        noun = 'желание'
    elif 2 <= count % 10 <= 4:
        noun = 'желания'
    else:
        noun = 'желаний'
    return f'{count} {noun}'


def _write_catalog(output, site, articles, projects, wishlists, series, base, resume):
    categories, groups, tags = decorate(articles, projects, site['categories'], series, base)
    featured = [summary(p) for p in projects if p['featured']]
    public_groups = [g for g in groups if g['articles']]
    categories = [c for c in categories if any(a['category'] == c['id'] for a in articles)]
    sections = [('Статьи', 'articles', articles), ('Серии', 'series', public_groups),
                ('Проекты', 'projects', projects), ('Резюме', 'resume', resume)]
    site['sections'] = [dict(title=name, url=f'{base}blog/{slug}/')
                        for name, slug, visible in sections if visible]
    site['wishlists'] = [dict(id=w['id'], title=w['title'], count=_count_label(len(w['items'])),
                              url=f'{base}personal/wishlists/{w["id"]}/') for w in wishlists]

    for path in ('index.md', 'personal/index.md'):
        _page(output, path, site['name'], '', template='home.html',
              latest_articles=[summary(a) for a in articles[:3]], featured_projects=featured[:3],
              description=site['tagline'])
    if site['sections']:
        _page(output, 'blog/index.md', 'Блог и портфолио',
              intro('Блог и портфолио') + cards(site['sections'], ''))
    if articles:
        _page(output, 'blog/articles/index.md', 'Статьи',
              intro('Статьи') + taxonomy_links(categories) + cards(articles, ''))
    for category in categories:
        related = [a for a in articles if a['category'] == category['id']]
        _page(output, f'blog/categories/{category["id"]}.md', category['title'],
              intro(category['title']) + cards(related, ''))
    if tags:
        _page(output, 'blog/tags/index.md', 'Теги', intro('Теги') + taxonomy_links(tags))
    for tag in tags:
        _page(output, f'blog/tags/{tag["id"]}.md', tag['title'],
              intro(tag['title']) + cards(tag['articles'], ''))
    if public_groups:
        _page(output, 'blog/series/index.md', 'Серии', intro('Серии') + cards(public_groups, ''))
    for group in public_groups:
        _page(output, f'blog/series/{group["id"]}.md', group['title'],
              intro(group['title'], group['description']) + cards(group['articles'], ''))
    for article in articles:
        metadata = dict(date_label=article['date_label'], category=article['category_info'],
                        tags=article['tag_info'], authors=article['authors'], series=article.get('series_info'))
        _page(output, f'blog/articles/{article["slug"]}.md', article['title'], article['body'],
              template='article.html', article=metadata, description=article['description'],
              draft=article['draft'], source=article['source'])
    if projects:
        _page(output, 'blog/projects/index.md', 'Проекты', intro('Проекты') + cards(projects, ''))
    for project in projects:
        body = intro(project['title'], project['summary'])
        body += '<p class="card-meta">' + h(project['status']) + '</p>\n\n'
        body += '<div class="tag-list">' + ' '.join(f'<span class="tag">{h(t)}</span>' for t in project['technologies']) + '</div>\n\n'
        body += '<div class="wish-links">' + ' '.join(anchor(l['label'], l['url']) for l in project['links']) + '</div>\n\n'
        body += project['body']
        _page(output, f'blog/projects/{project["slug"]}.md', project['title'], body,
              description=project['summary'], source=project['source'])
    if resume:
        meta, body = resume
        title = meta.get('title', 'Резюме')
        _page(output, 'blog/resume.md', title, intro(title) + body,
              description=meta.get('description', ''))
    for wishlist in wishlists:
        target = f'{base}personal/wishlists/{wishlist["id"]}/'
        _page(output, f'personal/wishlists/{wishlist["id"]}.md', wishlist['title'], wishlist_html(wishlist, base),
              wishlist=wishlist['id'], description=wishlist['description'] or site['tagline'])
        if wishlist.get('legacy_path'):
            if wishlist['legacy_path'].casefold() == 'blog':
                fail(wishlist['source'], 'legacy_path: blog зарезервирован для блога')
            _page(output, wishlist['legacy_path'] + '.md', wishlist['title'],
                  intro(wishlist['title'], 'У вишлиста новый адрес.')
                  + anchor('Открыть вишлист', target), template='redirect.html', redirect_url=target,
                  search={'exclude': True}, source=wishlist['source'])


def generate(root, preview=False, today=None):
    root = Path(root).resolve()
    project, base = settings(root)
    # Validate the whole input before touching the previous successful staging.
    site, wishlists = load_site(root), load_wishlists(root)
    articles = load_articles(root, today or date.today(), preview)
    projects, series = load_projects(root, preview), load_series(root)
    resume_path = root / 'content/pages/resume.md'
    resume = read_markdown(resume_path)
    if boolean(resume[0].get('draft', False), resume_path, 'draft') and not preview:
        resume = None
    pages = {}
    _write_catalog(pages, site, articles, projects, wishlists, series, base, resume)
    assets = _assets(root)
    runtime_config = _runtime_config(root, project, site)
    build_root = inside(root / '.build', root)
    build_root.mkdir(exist_ok=True)
    output = inside(build_root / 'docs', build_root)
    pending = inside(build_root / 'docs-next', build_root)
    config_path = inside(build_root / 'zensical.yml', build_root)
    if pending.exists():
        shutil.rmtree(pending)
    pending.mkdir()
    for page in pages.values():
        target = inside(pending / page['path'], pending)
        target.parent.mkdir(parents=True, exist_ok=True)
        page['meta']['site'] = site
        target.write_text('---\n' + yaml.safe_dump(page['meta'], allow_unicode=True, sort_keys=False)
                          + '---\n\n' + page['body'] + '\n', encoding='utf-8', newline='\n')
    for source, relative in assets:
        target = inside(pending / 'assets' / relative, pending / 'assets')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    if output.exists():
        shutil.rmtree(output)
    pending.rename(output)
    config_path.write_text(runtime_config, encoding='utf-8', newline='\n')
    return output
