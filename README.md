# Вишлисты supme и Feldmarshxll

На главной выберите, кому ищете подарок. В списке можно найти желание по названию и комментарию, ограничить бюджет или скопировать ссылку на одну карточку.

Сайт собирается из YAML и Markdown с помощью Python и Zensical. Блог, проекты и резюме появятся в меню, когда авторы опубликуют материалы.

## Запуск

Нужен Python 3.14. В PowerShell выполните команды из корня проекта.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements/lock.txt
.\.venv\Scripts\python.exe -m tools.site_builder serve
```

Команды для Linux и macOS приведены ниже.

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements/lock.txt
.venv/bin/python -m tools.site_builder serve
```

Откройте [локальный предпросмотр](http://127.0.0.1:8000/personal-blog/). После изменения `content/`, `theme/` или `zensical.toml` сайт пересобирается автоматически. Обновите страницу браузера. После правок Python-кода перезапустите `serve`. Для другого порта добавьте `--port 8001`. Для локального просмотра черновиков и будущих статей используйте `serve --drafts`. Остановка — Ctrl+C.

## Структура

| Каталог | Назначение |
| --- | --- |
| `content/` | Редактируемые статьи, проекты, страницы, вишлисты и настройки содержимого |
| `content/assets/wishes/` | Локальные фотографии, обложки и рисунки для карточек |
| `theme/overrides/` | Собственные HTML-шаблоны Zensical |
| `theme/assets/` | Стили, JavaScript и изображения интерфейса |
| `tools/site_builder/` | Валидация, каталоги публикаций, генератор, предпросмотр и проверка ссылок |
| `tools/check_wishlist_links.py` | Отдельная проверка внешних адресов и отправка предупреждения в Telegram |
| `tests/` | Проверки генерации и правил публикации |
| `docs/examples/` | Образцы статьи и проекта |
| `docs/` | Документация для авторов и разработчиков |
| `requirements/` | Зафиксированные зависимости |
| `.build/` | Результаты сборки и локальные отчёты |

`zensical.toml` задаёт адрес и параметры сборки. Генератор формирует меню по доступным материалам. В `.gitignore` исключены виртуальное окружение, кэши, локальные настройки и результаты сборки. Сгенерированные файлы не редактируются вручную.

## Проверки

Проверить сборку можно из PowerShell.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m tools.site_builder build
.\.venv\Scripts\python.exe -m tools.site_builder check
```

Для Linux/macOS замените путь к интерпретатору на `.venv/bin/python`.

`build` сначала проверяет содержимое, затем выполняет чистую строгую сборку Zensical. `check` проверяет файлы и якоря внутренних ссылок в готовом HTML. Внешние магазины и сайты он не опрашивает. `generate` выполняет только подготовку Markdown.

## Публикация

GitHub Actions проверяет pull request, основную ветку и ветки `codex/**`. После успешных проверок push в `main` или `master` публикует `.build/site` в существующую ветку `gh-pages`. Источник Pages в настройках репозитория должен оставаться **Deploy from a branch → gh-pages → /(root)**. Ручной запуск workflow выполняет только проверки.

Статьи с `draft: true` или датой в будущем исключаются из публичной сборки. Чтобы опубликовать материал с наступившей датой, нужна новая сборка, например после push. RSS в этой версии отсутствует.

## Справка

- [Ведение вишлистов и публикаций](docs/authoring.md)
- [Фотографии и иллюстрации](docs/images.md)
- [Проверка ссылок и настройка Telegram](docs/link-checks.md)
- [Устройство и обслуживание сайта](docs/development.md)
