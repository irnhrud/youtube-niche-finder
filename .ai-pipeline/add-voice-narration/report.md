# Звіт: add-voice-narration

## Що зроблено
Додано локальний CLI `narrate.py` (пакет `narrator/`): профіль голосу зі зразка з підтвердженням згоди, озвучка сценарію по блоках із перегенерацією лише зміненого, складання в один WAV. Рушій замінний: Chatterbox (MIT) для справжньої озвучки, `stub` для перевірки без моделі. `niche_finder.py` не змінювався.

## Стан
- Автотести: `python3 -B -m unittest discover -s tests` → 172 тести, OK. Покрито 89 із 89 сценаріїв (27 voice-profile, 62 script-narration).
- `openspec validate add-voice-narration --strict` → valid.
- tasks.md: невідмічені 7.1 (.gitignore, немає дозволу) і 8.1–8.5 (ручна перевірка на Mac).
- Реальний рушій Chatterbox жодного разу не запускався з моделлю.
- Ліміт у 2 ітерації виправлень вичерпано; лишилася 1 blocking-знахідка (R1).

## Відкрита blocking-знахідка
R1 (`narrator/pipeline.py`, `speak` і `_same_script`): шлях сценарію в маніфесті зберігається «як задано». Якщо запустити `speak ep.md` з папки `a`, а потім `speak ep.md` з папки `b` без `--out`, другий запуск вважає вихідну папку своєю й видаляє аудіо першого сценарію. Обхід до виправлення: запускати з кореня проєкту або завжди вказувати `--out`. Виправлення: зберігати й порівнювати абсолютний шлях.

## Нові й змінені файли
narrate.py; narrator/{__init__,cli,profiles,script,audio,manifest,pipeline}.py; narrator/engines/{__init__,base,stub,chatterbox}.py; requirements-voice.txt; tests/ (10 файлів); README.md (розділ «Озвучка сценаріїв»); openspec/ (config.yaml, project.md, changes/add-voice-narration/).

## Як перевірити вручну (Mac)
1. Без моделі: `python3 narrate.py profile add test --sample <зразок.wav> --consent own`, далі `speak <сценарій> --voice test --engine stub --first 3` і `assemble <сценарій> --partial` (замість голосу тестовий тон).
2. З моделлю: `python3 -m venv .venv-voice`, `.venv-voice/bin/pip install -r requirements-voice.txt`, `.venv-voice/bin/python narrate.py speak <сценарій> --voice <профіль> --first 3`.
3. Критерій приймання (task 8.3): упізнаваний тембр, усі слова розбірливі, без артефактів, хвилина мовлення синтезується не довше 10 хвилин.

## Non-blocking і ризики
- Chatterbox на Mac: немає переходу на cpu, якщо на mps падає синтез, а не завантаження; не перевірено встановлення, MPS, швидкість, ліцензію ваг.
- Збій між фазами перейменувань блоків змушує синтезувати зсунуті блоки наново (дані узгоджені, але час втрачається).
- У `.txt` рядок із відступом у 4+ пробіли вважається кодом і не озвучується.
- `--first N` понад кількість блоків дає помилку.
- Немає блокування паралельних запусків в одній папці.

## Файли для прибирання користувачем
`.openspec-test-1794936154340-gkz33ofj9nr`, старий `__pycache__/` у корені, демо-звіти в `reports/report_demo_*`.
