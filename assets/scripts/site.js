/* The static page already contains all wishes and store links. */
(() => {
  'use strict';
  const root = document.querySelector('[data-wishlist]');
  if (!root) return;

  const cards = [...root.querySelectorAll('[data-wish]')];
  const toolbar = root.querySelector('[data-wishlist-toolbar]');
  const search = toolbar.querySelector('[data-filter-search]');
  const category = toolbar.querySelector('[data-filter-category]');
  const status = toolbar.querySelector('[data-filter-status]');
  const currency = toolbar.querySelector('[data-filter-currency]');
  const budget = toolbar.querySelector('[data-filter-budget]');
  const reset = toolbar.querySelector('[data-filter-reset]');
  const details = toolbar.querySelector('details');
  const count = root.querySelector('[data-filter-count]');
  const total = count.textContent;
  const grid = root.querySelector('.wishlist-grid');
  const empty = root.querySelector('[data-filter-empty]');
  const compact = matchMedia('(max-width: 60rem)');
  const normalize = (s) => s.trim().toLowerCase().replaceAll('ё', 'е');
  const texts = cards.map((card) => normalize(
    [...card.querySelectorAll('h2, .wish-description')].map((node) => node.textContent).join(' ')
  ));

  function update() {
    const query = normalize(search.value);
    const limit = budget?.valueAsNumber >= 0 ? budget.valueAsNumber : Infinity;
    let visible = 0;
    cards.forEach((card, i) => {
      const item = card.dataset;
      const matches = texts[i].includes(query)
        && (!category.value || category.value === item.category)
        && (!status?.value || status.value === item.status)
        && (!currency?.value || !item.price || currency.value === item.currency)
        && (!item.price || Number(item.price) <= limit);
      card.hidden = !matches;
      if (matches) visible += 1;
    });
    const filtered = category.value || status?.value || currency?.value || budget?.value;
    reset.hidden = !filtered && !search.value;
    count.textContent = reset.hidden ? total : `Найдено ${visible} из ${cards.length}`;
    grid.hidden = visible === 0;
    empty.hidden = visible !== 0;
  }

  function clearFilters() {
    toolbar.reset();
    update();
  }

  function revealWish() {
    const target = document.getElementById(location.hash.slice(1));
    if (!target?.matches('[data-wish]')) return;
    if (target.hidden) clearFilters();
    target.scrollIntoView({ block: 'center' });
  }

  toolbar.addEventListener('submit', (event) => event.preventDefault());
  toolbar.addEventListener('input', (event) => {
    if (currency && budget) {
      // Never compare amounts in different currencies.
      if (event.target === currency && !currency.value) budget.value = '';
      if (budget.value && !currency.value) currency.selectedIndex = 1;
    }
    update();
  });
  for (const button of [reset, empty.querySelector('[data-clear]')]) {
    button.addEventListener('click', () => {
      clearFilters();
      search.focus();
    });
  }
  details.open = !compact.matches;
  compact.addEventListener('change', () => { details.open = !compact.matches; });
  toolbar.hidden = false;
  update();
  revealWish();
  window.addEventListener('hashchange', revealWish);

  cards.forEach((card) => {
    const button = card.querySelector('[data-copy]');
    const feedback = card.querySelector('.copy-feedback');
    let timer;
    button.hidden = false;
    button.addEventListener('click', async () => {
      const url = new URL(location.pathname, location.origin);
      url.hash = card.id;
      try {
        await navigator.clipboard.writeText(url.href);
        feedback.textContent = 'Ссылка скопирована';
        window.clearTimeout(timer);
        timer = window.setTimeout(() => { feedback.textContent = ''; }, 2000);
      } catch {
        window.prompt('Скопируйте ссылку на желание', url.href);
      }
    });
  });
})();
