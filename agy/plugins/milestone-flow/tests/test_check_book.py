import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BOOK_DIR = Path(__file__).resolve().parents[1] / "skills" / "book"
SCRIPT = BOOK_DIR / "check_book.py"
sys.path.insert(0, str(BOOK_DIR))

import check_book as cb  # noqa: E402


VALID_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00"
    b"\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


class CheckBookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "demo-project"
        self.repo.mkdir()
        self.write_bytes("book/assets/hero.png", VALID_PNG_BYTES)
        self.write_text("book/assets/flow.svg", '<svg xmlns="http://www.w3.org/2000/svg"></svg>\n')
        self.write_text("reports/perf.html", "<!doctype html><title>Perf</title>\n")
        self.write_text(
            ".agent/project.toml",
            'name = "Demo Project"\n'
            'status = "active"\n'
            'group = "personal"\n'
            'summary = "Human-readable demo system"\n'
            'image = "book/assets/hero.png"\n'
            'book_lang = "ru"\n\n'
            "[[apps]]\n"
            'name = "Dashboard"\n'
            'url = "http://127.0.0.1:10031/"\n'
            "port = 10031\n\n"
            "[[reports]]\n"
            'path = "reports/perf.html"\n'
            'name = "Latency Report"\n\n'
            "[theme]\n"
            'preset = "quantitative-essayist"\n'
            'accent = "#3C468A"\n'
            'accent_dark = "#9CA8F5"\n',
        )
        self.write_text(
            "book/posts/001-why-hub.md",
            "---\n"
            'title: "Зачем мы разделили книгу проекта и технический журнал"\n'
            "date: 2026-12-02\n"
            "milestone: M1\n"
            'summary: "Как устроена книга проекта на пальцах и почему она не смешивается с черновыми логами."\n'
            "cover: book/assets/hero.png\n"
            "tags: [architecture, domain]\n"
            "lang: ru\n"
            "---\n\n"
            "Когда проект живёт месяцами, главная проблема — не забыть, *почему* система устроена именно так.\n\n"
            "![Схема потока](../assets/flow.svg)\n\n"
            "Задержка чтения упала с 420 мс до 35 мс при 20 репозиториях.\n",
        )
        self.write_text(
            "book/glossary.md",
            "# Словарь терминов\n\n"
            "Ключевые понятия системы простым языком.\n\n"
            "## Архитектура\n\n"
            "### Порт-реестр\n"
            "Единая таблица фиксированных портов `10000–10100`, чтобы сервисы не конфликтовали.\n\n"
            "## Данные\n\n"
            "- **Снимок состояния** — срез всех проектов в памяти без записи на диск.\n",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def write_text(self, rel: str, content: str) -> Path:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def write_bytes(self, rel: str, content: bytes) -> Path:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_clean_ru_book_and_project_toml_pass_from_repo_or_book_dir(self):
        self.assertEqual(cb.problems(self.repo), [])
        self.assertEqual(cb.problems(self.repo / "book"), [])

    def test_clean_en_book_with_block_yaml_and_folded_summary_passes(self):
        self.write_text(".agent/project.toml", 'book_lang = "en"\nimage = "covers/cover-01.webp"\n')
        (self.repo / "book" / "glossary.md").unlink()
        self.write_text(
            "book/posts/001-why-hub.md",
            "---\n"
            "title: 'Why the hub stays read-only'\n"
            "date: 2026-12-02\n"
            "milestone:\n"
            "  - M1\n"
            "  - M2\n"
            "summary: >\n"
            "  A two-line summary explaining the read-only design\n"
            "  and why zero mutation keeps 20 repos safe.\n"
            "tags:\n"
            "  - architecture\n"
            "  - safety\n"
            "lang: en\n"
            "---\n\n"
            "Reading 20 repositories in place takes under 40 ms.\n\n"
            "![Hero](book/assets/hero.png)\n",
        )
        self.assertEqual(cb.problems(self.repo), [])

    def test_missing_book_and_empty_posts(self):
        empty = Path(self.tmp.name) / "no-book"
        empty.mkdir()
        self.assertTrue(any("no such folder" in e for e in cb.problems(empty)))

        (self.repo / "book" / "posts" / "001-why-hub.md").unlink()
        self.assertIn("book/posts/: no posts found", cb.problems(self.repo))

    def test_stray_root_markdown_bad_filename_and_duplicate_prefix(self):
        self.write_text("book/002-misplaced.md", "# Oops\n")
        self.write_text("book/posts/Bad_Name.md", "---\ntitle: X\n---\nhi\n")
        self.write_text(
            "book/posts/001-duplicate.md",
            "---\n"
            'title: "Дубликат префикса"\n'
            "date: 2026-12-02\n"
            'summary: "Проверка дубликата."\n'
            "tags: [test]\n"
            "lang: ru\n"
            "---\n\n"
            "Текст второго поста с тем же номером.\n",
        )
        errs = cb.problems(self.repo)
        self.assertTrue(any("book/002-misplaced.md" in e for e in errs))
        self.assertTrue(any("book/posts/Bad_Name.md" in e for e in errs))
        self.assertTrue(any("duplicate sequence prefix '001'" in e for e in errs))

    def test_frontmatter_missing_malformed_and_invalid_fields(self):
        self.write_text("book/posts/002-no-fm.md", "Just markdown without frontmatter.\n")
        self.write_text(
            "book/posts/003-bad-fields.md",
            "---\n"
            "date: 2026-02-30\n"
            "milestone: invalid-tag\n"
            "tags: []\n"
            "lang: fr\n"
            "extra_key: nope\n"
            "---\n\n"
            "Body text.\n",
        )
        errs = cb.problems(self.repo)
        self.assertTrue(any("002-no-fm.md: missing YAML frontmatter" in e for e in errs))
        self.assertTrue(any("003-bad-fields.md: unknown frontmatter key 'extra_key'" in e for e in errs))
        self.assertTrue(any("003-bad-fields.md: missing required frontmatter key 'title'" in e for e in errs))
        self.assertTrue(any("003-bad-fields.md: frontmatter 'date' is not a valid calendar date" in e for e in errs))
        self.assertTrue(any("003-bad-fields.md: missing required frontmatter key 'summary'" in e for e in errs))
        self.assertTrue(any("003-bad-fields.md: frontmatter 'tags' must be a non-empty list" in e for e in errs))
        self.assertTrue(any("003-bad-fields.md: frontmatter 'lang' must be 'ru' or 'en'" in e for e in errs))
        self.assertTrue(any("003-bad-fields.md: frontmatter 'milestone' must name M<n>" in e for e in errs))

    def test_lang_mismatch_and_ru_without_cyrillic(self):
        self.write_text(
            "book/posts/002-english-in-ru-repo.md",
            "---\n"
            'title: "Wrong language"\n'
            "date: 2026-12-02\n"
            'summary: "Declared English in a Russian repo."\n'
            "tags: [lang]\n"
            "lang: en\n"
            "---\n\n"
            "English prose in a book_lang = ru repository.\n",
        )
        self.write_text(
            "book/posts/003-fake-ru.md",
            "---\n"
            'title: "No Cyrillic at all"\n'
            "date: 2026-12-02\n"
            'summary: "Stamped ru but written in English."\n'
            "tags: [lang]\n"
            "lang: ru\n"
            "---\n\n"
            "Pure ASCII prose without a single Cyrillic character.\n",
        )
        errs = cb.problems(self.repo)
        self.assertTrue(any("002-english-in-ru-repo.md" in e and "does not match" in e for e in errs))
        self.assertTrue(any("003-fake-ru.md" in e and "no Cyrillic text" in e for e in errs))

    def test_cover_and_inline_image_validation_matches_hq(self):
        outside = Path(self.tmp.name) / "outside.png"
        outside.write_bytes(VALID_PNG_BYTES)
        (self.repo / "book" / "assets" / "escape.png").symlink_to(outside)
        self.write_bytes(".agent/review/M1/shot.png", VALID_PNG_BYTES)

        self.write_text(
            "book/posts/002-bad-assets.md",
            "---\n"
            'title: "Ошибки в картинках"\n'
            "date: 2026-12-02\n"
            'summary: "Проверка обложек и вложений."\n'
            "cover: book/assets/flow.svg\n"
            "tags: [assets]\n"
            "lang: ru\n"
            "---\n\n"
            "![Отсутствует](../assets/missing.png)\n"
            "![Побег](../../outside.png)\n"
            "![Симлинк](../assets/escape.png)\n"
            "![Из агента](.agent/review/M1/shot.png)\n"
            "![[hero.png]]\n",
        )
        errs = cb.problems(self.repo)
        self.assertTrue(any("uses .svg, which is rejected for covers" in e for e in errs))
        self.assertTrue(any("does not exist" in e for e in errs))
        self.assertTrue(any("disallowed traversal" in e for e in errs))
        self.assertTrue(any("escapes allowed directory" in e for e in errs))
        self.assertTrue(any("internal .agent/ path" in e for e in errs))
        self.assertTrue(any("Obsidian embed" in e for e in errs))

    def test_glossary_validation_modes_and_failures(self):
        # Flat ## Term + preamble bold bullet is valid
        self.write_text(
            "book/glossary.md",
            "# Словарь\n\n"
            "- **Слаг** — короткий идентификатор проекта в URL.\n\n"
            "## Индекс\n"
            "Кэш заголовков для мгновенного поиска.\n",
        )
        self.assertEqual(cb.problems(self.repo), [])

        # Empty glossary fails
        self.write_text("book/glossary.md", "# Словарь\n\nТолько вступление без терминов.\n")
        self.assertTrue(any("no parseable glossary entries" in e for e in cb.problems(self.repo)))

        # Duplicate term + empty H3 + lang mismatch fail
        self.write_text(
            "book/glossary.md",
            "---\n"
            "lang: en\n"
            "---\n"
            "# Glossary\n\n"
            "## Core\n\n"
            "### Ledger\n"
            "Registry of ports.\n\n"
            "### ledger\n"
            "Duplicate entry.\n\n"
            "### EmptyTerm\n",
        )
        errs = cb.problems(self.repo)
        self.assertTrue(any("does not match .agent/project.toml book_lang" in e for e in errs))
        self.assertTrue(any("duplicate glossary term 'ledger'" in e for e in errs))
        self.assertTrue(any("term '### EmptyTerm' has an empty definition" in e for e in errs))

    def test_project_toml_validation_catches_syntax_fields_and_port_range(self):
        # Invalid TOML syntax
        self.write_text(".agent/project.toml", "book_lang = [unclosed\n")
        self.assertTrue(any("invalid TOML" in e for e in cb.problems(self.repo)))

        # Semantic errors across fields
        self.write_text(
            ".agent/project.toml",
            'book_lang = "de"\n'
            'status = "broken"\n'
            'image = "book/assets/flow.svg"\n'
            'unknown_key = 123\n\n'
            "[[apps]]\n"
            'name = "OutOfRange"\n'
            'url = "http://127.0.0.1:8080/"\n'
            "port = 8080\n\n"
            "[[apps]]\n"
            'name = "Mismatch"\n'
            'url = "http://127.0.0.1:10040/"\n'
            "port = 10041\n\n"
            "[[reports]]\n"
            'path = "reports/not-html.txt"\n\n'
            "[theme]\n"
            'accent = "blue"\n',
        )
        errs = cb.problems(self.repo)
        self.assertTrue(any("unknown key 'unknown_key'" in e for e in errs))
        self.assertTrue(any("book_lang must be 'ru' or 'en'" in e for e in errs))
        self.assertTrue(any("status must be one of" in e for e in errs))
        self.assertTrue(any("must use a raster cover extension" in e for e in errs))
        self.assertTrue(any("port 8080 is outside reserved range 10000-10100" in e for e in errs))
        self.assertTrue(any("port 10041 disagrees with url port 10040" in e for e in errs))
        self.assertTrue(any("must be an .html or .htm file" in e for e in errs))
        self.assertTrue(any("[theme].accent must be #RRGGBB hex" in e for e in errs))

    def test_agent_process_leakage_detected_and_fences_ignored(self):
        # Code fences containing examples do not trigger false positives
        self.write_text(
            "book/posts/002-code-example.md",
            "---\n"
            'title: "Пример кода в эссе"\n'
            "date: 2026-12-02\n"
            'summary: "Код внутри блока не считается утечкой процесса."\n'
            "tags: [example]\n"
            "lang: ru\n"
            "---\n\n"
            "Вот иллюстрация формата конфигурации:\n\n"
            "```text\n"
            "Status: active\n"
            "Branch: feat/example\n"
            "## Checks\n"
            "```\n",
        )
        self.assertEqual(cb.problems(self.repo), [])

        # Real leaks in prose are rejected (while inline-code `.agent/archive/` explanations stay allowed)
        self.write_text(
            "book/posts/003-leaked.md",
            "---\n"
            'title: "Пост с техническим шумом"\n'
            "date: 2026-12-02\n"
            'summary: "Здесь просочились детали процесса."\n'
            "tags: [leak]\n"
            "lang: ru\n"
            "---\n\n"
            "Status: active\n"
            "Branch: feat/m25-demo\n\n"
            "## Checks\n\n"
            "Мы прогнали `suites.py` и записали (ruling) в лог после milestone-evaluator.\n"
            "Подробности см. в [M1](.agent/archive/M1.md).\n"
            "- [ ] (you) Нажать кнопку деплоя\n",
        )
        errs = cb.problems(self.repo)
        self.assertTrue(any("Status: active" in e for e in errs))
        self.assertTrue(any("Branch: feat/m25-demo" in e for e in errs))
        self.assertTrue(any("## Checks" in e for e in errs))
        self.assertTrue(any("suites.py" in e for e in errs))
        self.assertTrue(any("(ruling)" in e for e in errs))
        self.assertTrue(any(".agent/archive/" in e for e in errs))
        self.assertTrue(any("(you)" in e for e in errs))

    def test_cli_exit_codes_and_output(self):
        ok = subprocess.run([sys.executable, str(SCRIPT), str(self.repo)], capture_output=True, text=True, check=False)
        self.assertEqual(ok.returncode, 0)
        self.assertEqual(ok.stdout, "1 posts, 2 glossary entries, no problems\n")

        self.write_text("book/posts/001-why-hub.md", "---\ntitle: broken\n---\nStatus: done\n")
        bad = subprocess.run([sys.executable, str(SCRIPT), str(self.repo / "book")], capture_output=True, text=True, check=False)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("Status: done", bad.stdout)

    def test_reviewer_edge_cases_symlinks_titles_ports_header_style_and_line_numbers(self):
        # 1. Symlink masking extension on project.toml image and reports is rejected post-realpath
        (self.repo / "book" / "assets" / "fake_cover.png").symlink_to(self.repo / "book" / "assets" / "flow.svg")
        self.write_text("README.md", "# Readme\n")
        (self.repo / "reports" / "fake.html").symlink_to(self.repo / "README.md")
        self.write_text(
            ".agent/project.toml",
            'book_lang = "ru"\n'
            'image = "book/assets/fake_cover.png"\n'
            'live_url = "http://127.0.0.1:8080/"\n\n'
            "[[reports]]\n"
            'path = "reports/fake.html"\n\n'
            "[theme]\n"
            'header_style = "editorial"\n',
        )
        errs = cb.problems(self.repo)
        self.assertTrue(any("disallowed cover extension '.svg'" in e for e in errs))
        self.assertTrue(any("is not an .html or .htm file" in e for e in errs))
        self.assertTrue(any("live_url: port 8080 is outside reserved range" in e for e in errs))
        self.assertTrue(any("[theme].header_style must be one of" in e for e in errs))

        # 2. Nested bundled cover rejected matching cover rules
        self.write_text(".agent/project.toml", 'book_lang = "ru"\nimage = "covers/sub/cover-01.webp"\n')
        self.assertTrue(any("invalid bundled cover image" in e for e in cb.problems(self.repo)))

        # 3. Clean project.toml + dangling/non-md symlinks + image with Markdown title + accurate line number
        self.write_text(".agent/project.toml", 'book_lang = "ru"\n[theme]\nheader_style = "broadsheet"\n')
        (self.repo / "book" / "posts" / "002-dangling.md").symlink_to(self.repo / "nonexistent.md")
        self.write_text("book/posts/sub/secret.txt", "not markdown\n")
        (self.repo / "book" / "posts" / "004-nonmd.md").symlink_to(self.repo / "book" / "posts" / "sub" / "secret.txt")
        (self.repo / "book" / "glossary.md").unlink()
        (self.repo / "book" / "glossary.md").symlink_to(self.repo / "book" / "assets" / "hero.png")
        self.write_text(
            "book/posts/003-prose-and-titles.md",
            "---\n"                      # line 1
            'title: "Замеры скорости"\n'  # line 2
            "date: 2026-12-02\n"          # line 3
            'summary: "Сравнение до и после."\n'  # line 4
            "tags: [perf]\n"              # line 5
            "lang: ru\n"                  # line 6
            "---\n\n"                     # line 7, 8
            "Before: 420 ms.\n"           # line 9
            "After: 35 ms.\n"             # line 10 (must NOT false-positive!)
            '![Hero](../assets/hero.png "Title")\n'  # line 11
            "Status: active\n",           # line 12
        )
        errs2 = cb.problems(self.repo)
        self.assertTrue(any("002-dangling.md: broken symlink" in e for e in errs2))
        self.assertTrue(any("004-nonmd.md: resolved target is not a .md file" in e for e in errs2))
        self.assertTrue(any("glossary.md: resolved target is not a .md file" in e for e in errs2))
        self.assertFalse(any("After: 35 ms." in e for e in errs2))
        self.assertTrue(any("003-prose-and-titles.md:11:" in e and "optional Markdown title" in e for e in errs2))
        self.assertTrue(any("003-prose-and-titles.md:12:" in e and "Status: active" in e for e in errs2))

    def test_cli_passes_in_standalone_mode(self):
        import os

        env = dict(os.environ)
        ok = subprocess.run(
            [sys.executable, str(SCRIPT), str(self.repo)],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertEqual(ok.stdout, "1 posts, 2 glossary entries, no problems\n")

    def test_glossary_and_frontmatter_edge_cases(self):
        import os

        # 1. Code-only H2 definition, inner-colon bold bullets, and flat H2 sections with Note bullets
        self.write_text(
            "book/glossary.md",
            "# Словарь\n\n"
            "## Полезная нагрузка\n\n"
            "```json\n"
            '{"ok": true}\n'
            "```\n\n"
            "## Компоненты\n\n"
            "- **Виджет:** элемент интерфейса.\n\n"
            "## Альфа\n"
            "Первая подсистема.\n"
            "- **Примечание** — общая деталь.\n\n"
            "## Бета\n"
            "Вторая подсистема.\n"
            "- **Примечание** — та же подпись без конфликта терминов.\n",
        )
        self.assertEqual(cb.problems(self.repo), [])

        # 2. Quoted scalar with trailing `# comment` works in standalone fallback mode (standalone mode)
        self.write_text(
            "book/posts/001-why-hub.md",
            "---\n"
            'title: "Комментарий после кавычек" # trailing comment\n'
            "date: 2026-12-02\n"
            'summary: "Проверка парсера."\n'
            "tags: [parser]\n"
            'lang: "ru" # inline comment\n'
            "---\n\n"
            "Текст на русском языке для проверки.\n",
        )
        env = dict(os.environ)
        ok = subprocess.run(
            [sys.executable, str(SCRIPT), str(self.repo)],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertEqual(ok.stdout, "1 posts, 4 glossary entries, no problems\n")

        # 3. Malformed unindented frontmatter line without ':' fails cleanly
        self.write_text(
            "book/posts/002-bad-fm-line.md",
            "---\n"
            'title: "Сломанный заголовок"\n'
            "date: 2026-12-02\n"
            "stray line without colon\n"
            'summary: "Описание."\n'
            "tags: [bad]\n"
            "lang: ru\n"
            "---\n\n"
            "Текст поста.\n",
        )
        self.assertTrue(any("malformed YAML frontmatter line" in e for e in cb.problems(self.repo)))
        bad_fb = subprocess.run(
            [sys.executable, str(SCRIPT), str(self.repo)],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertEqual(bad_fb.returncode, 1)
        self.assertIn("malformed YAML frontmatter line", bad_fb.stdout)


if __name__ == "__main__":
    unittest.main()
