# AGENTS.md — youtube-niche-finder

Вхід для AI-агентів і розробників. Повна інструкція користувача — у [README.md](README.md).

## Суть

Два незалежні інструменти для запуску YouTube-каналу:

1. **`niche_finder.py`** — аналіз ніш через офіційний YouTube Data API v3 (лише stdlib Python 3).
   Для кожної теми: пошук відео за N днів, статистика відео й каналів, метрики (медіана переглядів,
   «вистріли ≥3×», «перемоги малих каналів», частка молодих каналів, концентрація топ-3) → бал 0–100 →
   звіт `reports/report_*.md` і `.csv`. Кеш відповідей API — `data/cache/` на 7 днів.
2. **`narrate.py` + пакет `narrator/`** — локальна озвучка сценаріїв **власним клонованим голосом**
   (рушій Chatterbox, MIT; або `stub` для тестів) з профілями голосу, згодою власника, поблочним
   інкрементальним синтезом і складанням у один WAV.

## Структура

| Шлях | Призначення |
|---|---|
| `niche_finder.py` | Увесь аналізатор ніш: CLI, клієнт API, кеш, `niche_metrics()` (ваги балу), звіти; `--demo` без ключа |
| `seeds*.txt` | Списки тем для аналізу |
| `narrate.py` | Точка входу озвучки → `narrator/cli.py` (`profile add/list/remove`, `speak`, `assemble`) |
| `narrator/script.py` | Розбір сценарію на блоки (абзаци/речення), викидання markdown, `[ремарок]`, коду |
| `narrator/profiles.py` | Профілі голосу `data/voices/<ім'я>/`, згода (`own` / `permission` + `--voice-owner`), хеш зразка |
| `narrator/pipeline.py`, `manifest.py` | Інкрементальний синтез: переозвучка лише змінених блоків, перенумерація, `--redo`, `--adopt` |
| `narrator/engines/` | `base` (інтерфейс), `chatterbox` (реальна модель, `.venv-voice`), `stub` (тестовий тон) |
| `narrator/audio.py` | Перевірка гучності/кліпінгу зразка, ffmpeg для m4a/mp3, складання WAV з паузами |
| `tests/` | unittest/pytest для narrator (у т.ч. `test_safety.py` — правила згоди) |
| `openspec/`, `.ai-pipeline/` | Специфікації змін і артефакти мультиагентного пайплайну (review, test-report) |

## Запуск і тести

```bash
python3 niche_finder.py --demo                     # без ключа
cp .env.example .env                               # YOUTUBE_API_KEY=...
python3 niche_finder.py --seeds seeds.txt --days 90
python3 narrate.py speak script.md --voice myvoice --engine stub --first 3
python3 -m pytest tests/                           # або: python3 -m unittest
```

## Правила для агента

- **Квота API: 10 000 одиниць/день**, тема ≈ 244 одиниці. Не прибирай кеш і не збільшуй кількість
  запитів на тему без потреби; для розробки використовуй `--demo`.
- `niche_finder.py` має лишатися **без сторонніх залежностей** (лише stdlib).
- **Етика озвучки — жорстка вимога:** лише власний голос або голос з явною згодою; зразок тільки локальний
  файл (не URL, не ім'я людини); згода фіксується в профілі; зміна зразка після згоди блокує синтез.
  Не послаблюй ці перевірки (`tests/test_safety.py`).
- Тяжкі ML-залежності — лише в `requirements-voice.txt` / `.venv-voice`, не в основному середовищі.
- `data/` (кеш, профілі голосу — біометрія, озвучка) і `reports/` не комітити.
- Файл `.openspec-test-*` у корені — випадковий артефакт тестового запуску, його можна видалити.
