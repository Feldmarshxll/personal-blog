"""HTML fragments for generated catalogs; all YAML strings are escaped."""

from html import escape


def h(value):
    return escape(str(value), quote=True)


def anchor(title, url, css=''):
    return f'<a class="{h(css)}" href="{h(url)}">{h(title)}</a>'


def intro(title, description=''):
    detail = f'<p>{h(description)}</p>' if description else ''
    return f'<header class="page-intro"><h1>{h(title)}</h1>{detail}</header>\n\n'


def empty(message):
    return f'<div class="empty-state"><p>{h(message)}</p></div>\n'


def cards(entries, empty_message):
    if not entries:
        return empty(empty_message) if empty_message else ''
    result = ['<div class="card-grid">']
    for entry in entries:
        meta = entry.get('date_label', entry.get('label', ''))
        result.append('<article class="content-card">')
        result.append(f'<h2>{anchor(entry["title"], entry["url"])}</h2>')
        if meta:
            result.append(f'<p class="card-meta">{h(meta)}</p>')
        if entry.get('description'):
            result.append(f'<p>{h(entry["description"])}</p>')
        result.append('</article>')
    return '\n'.join(result) + '\n</div>\n'


def taxonomy_links(entries):
    return '<div class="tag-list">' + ' '.join(anchor(e['title'], e['url'], 'tag') for e in entries) + '</div>\n\n'


def money(item):
    if 'price' not in item:
        return 'Цель' if item['kind'] == 'goal' else 'Цена не указана'
    amount = f'{item["price"]:,.2f}'.rstrip('0').rstrip('.').replace(',', '\u202f').replace('.', ',')
    return f'≈ {amount} {"₽" if item["currency"] == "RUB" else "$"}'


def _store_link(link, content, css='', title=''):
    label = f'{title or link["label"]} — открыть в новой вкладке'
    return (f'<a class="{css}" href="{h(link["url"])}" target="_blank" rel="noopener noreferrer" '
            f'aria-label="{h(label)}">{content}</a>')


def _wish_card(item, category, base_path):
    links = item['links']
    title = h(item['title'])
    parts = []
    if item.get('image'):
        parts.append(f'<img class="wish-image" src="{h(base_path + item["image"])}" alt="" '
                     'loading="lazy" width="480" height="360">')
    parts.append('<div class="wish-info">')
    received = ' · Подарено' if item['status'] == 'received' else ''
    parts.append(f'<p class="wish-category">{h(category)}{received}</p>')
    parts.append(f'<h2>{title}</h2>')
    if item['description']:
        parts.append(f'<p class="wish-description">{h(item["description"])}</p>')
    if item.get('priority'):
        priority = {'low': 'Низкий', 'normal': 'Обычный', 'high': 'Высокий'}[item['priority']]
        parts.append(f'<p class="card-meta">Приоритет: {priority}</p>')
    if item.get('checked_at'):
        parts.append(f'<p class="card-meta">Цена проверена: {h(item["checked_at"])}</p>')
    parts.append(f'<p class="wish-price">{h(money(item))}</p>')
    if len(links) > 1:
        choices = ' '.join(_store_link(link, h(link['label'])) for link in links)
        parts.append(f'<div class="wish-links">{choices}</div>')
    parts.append('</div>')
    body = '\n'.join(parts)
    if len(links) == 1:
        body = _store_link(links[0], body, 'wish-open', item['title'])

    return (f'<article class="wish-card" id="{h(item["id"])}" data-wish '
            f'data-category="{h(item["category"])}" data-status="{h(item["status"])}" '
            f'data-currency="{h(item.get("currency", ""))}" data-price="{h(item.get("price", ""))}">\n'
            f'{body}\n'
            f'<button type="button" class="wish-copy" data-copy hidden title="Скопировать ссылку" '
            f'aria-label="Скопировать ссылку на желание «{title}»">'
            '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            'stroke-width="1.8" stroke-linecap="round" aria-hidden="true">'
            '<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7L12 5'
            'M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7L12 19"/></svg></button>'
            '<span class="copy-feedback" role="status"></span>\n</article>')


def wishlist_html(data, base_path):
    categories = {c['id']: c['title'] for c in data['categories']}
    options = ''.join(f'<option value="{h(c["id"])}">{h(c["title"])}</option>' for c in data['categories'])
    currencies = sorted({i['currency'] for i in data['items'] if 'currency' in i})
    currency_options = ''.join(f'<option value="{c}">{c}</option>' for c in currencies)
    result = [intro(data['title'], data['description']),
              '<section class="wishlist" data-wishlist>',
              '<div class="wishlist-toolbar" data-wishlist-toolbar hidden>',
              f'<label>Категория<select data-filter-category><option value="">Все категории</option>{options}</select></label>',
              '<label>Статус<select data-filter-status><option value="">Все</option><option value="wanted">Хочу</option><option value="received">Подарено</option></select></label>',
              f'<label>Валюта<select data-filter-currency><option value="">Все валюты</option>{currency_options}</select></label>',
              '<label>Бюджет до<input data-filter-budget type="number" min="0" step="any" inputmode="decimal" placeholder="Любой" aria-describedby="budget-note"></label>',
              '<button type="button" data-filter-reset>Сбросить</button>',
              '<p id="budget-note" class="filter-note">Для фильтра по бюджету выберите валюту. Позиции без цены остаются в списке.</p>',
              '</div>',
              f'<p class="wishlist-count" data-filter-count aria-live="polite">Всего: {len(data["items"])}</p>',
              '<div class="card-grid wishlist-grid">']
    for item in data['items']:
        result.append(_wish_card(item, categories[item['category']], base_path))
    result.extend(['</div>', '<div class="empty-state" data-filter-empty hidden><p>По этим условиям ничего не найдено.</p></div>', '</section>'])
    if data['footer_links']:
        result.append('<footer class="wishlist-footer">' + ' '.join(anchor(link['label'], link['url']) for link in data['footer_links']) + '</footer>')
    return '\n'.join(result)
