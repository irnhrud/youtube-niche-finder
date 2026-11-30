# Test report: add-voice-narration

Дата: 2026-11-17, друге коло (після рев'ю й «Ітерації 2» розробника). Середовище: Linux-VM, Python 3.10.12, ffmpeg є (`/usr/bin/ffmpeg`), torch і моделі немає, мережа в тестах заборонена підміною `socket`. Усі тести пишуть лише в `tempfile.TemporaryDirectory()` (системний tmp), `NARRATOR_HOME` вказує туди; у папці проєкту змінено тільки файли в `tests/`, `tasks.md` і цей звіт. Код продукту тестувальник не змінював.

## Підсумок

- Тестів: **172**. Пройшло **172**, впало **0**, пропущено **0**.
- Сценаріїв у специфікаціях: 27 (`voice-profile`) + 62 (`script-narration`) = **89**. Покрито **89 з 89**, усі зелені (122 сценарні тести, ще 50 поза сценаріями).
- Нових багів у другому колі не знайдено. BUG-1…3 з першого кола виправлено: три тести в `tests/test_script_edge_cases.py` тепер зелені.

## Що додано в другому колі

| Що | Де | Тестів |
|---|---|---|
| 4 сценарії вимоги «Захист вихідної папки іншого сценарію» (9.3) | `tests/test_safety.py::ForeignFolderTests` | 8 |
| «Невдала перегенерація зберігає попередній дубль» (9.4) | `tests/test_safety.py::RedoKeepsPreviousTakeTests` | 2 |
| «Недоступний рушій не чистить вихідну папку», «Рушій не стартував» (9.5) | `tests/test_safety.py::EngineCannotStartTests` | 5 |
| «Зразок профілю не відповідає контрольній сумі» (9.6) | `tests/test_safety.py::SampleChecksumTests` | 3 |
| B1 (9.1): переривання посеред фінальних перейменувань | `tests/test_safety.py::InterruptedRenameTests` | 5 |
| «Вихідний файл не може замінити маніфест чи блок», «Вихідний файл не WAV» (9.7) | `tests/test_assemble.py` | 3 |
| `FakeEngine.warm_up` (лічильник і керована відмова `EngineUnavailable`) | `tests/helpers.py` | — |

Як перевірено «папка без змін»: `snapshot()` порівнює вміст кожного файла побайтово разом з `mtime_ns`, плюс перелік імен (нічого не додано, не видалено, не перейменовано).

Тести B1: після вставки абзацу (і окремо після видалення першого) фейковий `os.replace` кидає `KeyboardInterrupt` або `OSError` на 1-му…4-му фінальному перейменуванні. Після повторного запуску PCM кожного `block-NNN.wav` побайтово дорівнює сигналу фейкового рушія для тексту саме цього блока (сигнал залежить від тексту), тривалості в маніфесті збігаються з файлами, тимчасових файлів немає, третій запуск нічого не синтезує, а складений файл містить аудіо всіх абзаців у порядку сценарію. Абзаци в цих тестах однакової довжини, тож перевірка тривалості сама цього не зловила б: результат тримається на порядку «маніфест → фінальні імена».

T5 з рев'ю: `test_default_engine_without_dependencies` і сусідній тест уже мають `skipIf(_model_dependencies_installed())` (так було й у першому колі), тому на Mac із `.venv-voice` обидва пропускаються й модель не вантажать. Новий тест зі звертанням до рушія за замовчуванням (`test_default_engine_without_dependencies_does_not_clean_the_folder`) пропускається за тією самою умовою. У цій VM залежностей немає, тому всі три виконалися. На Mac із встановленою моделлю набір не запускався.

## Команди й результати

Усі з `PYTHONDONTWRITEBYTECODE=1` у корені проєкту.

| Команда | Результат |
|---|---|
| `python3 -B -m unittest discover -s tests -v` | `Ran 172 tests in 2.595s` → `OK`, код 0; 172 ok, 0 failed, 0 skipped |
| `py_compile` для 10 файлів `tests/*.py` | усі компілюються. Виконано як `py_compile.compile(f, cfile=<tmp>, doraise=True)`, бо `python3 -B -m py_compile` завжди пише `__pycache__`, який у проєкті не видалити |
| `python3 -B niche_finder.py --help` | код 0; md5 файла `f25c892dc0ecb6719eac017a3ef39bac` (не змінювався). `--demo` не запускався |
| `openspec validate add-voice-narration --strict` | `Change 'add-voice-narration' is valid`, код 0 (після правок `tasks.md`) |
| `python3 -m pyflakes` | недоступний; лінтера й тайпчекера в проєкті немає. Невикористані імпорти в тестах перевірено скриптом на `ast` — немає |

Тести з реальним ffmpeg (`test_m4a_sample_with_real_ffmpeg`, `test_short_m4a_with_real_ffmpeg_is_rejected`) тут виконалися; без ffmpeg вони пропускаються, а сценарій окремо покрито фейком.

## Баги

Відкритих немає.

Закрито з першого кола (усі в `narrator/script.py`, вимога «Вилучення невимовного вмісту»):

| Баг | Було | Тепер |
|---|---|---|
| BUG-1: URL посилання з дужками | `See Europa) for more.` | `test_link_url_with_parentheses_is_removed_completely` зелений |
| BUG-2: рядок-визначення посилання-виноски озвучував URL | блок `: https://example.com/docs` | `test_reference_link_definition_url_is_not_spoken` зелений |
| BUG-3: позначка з вкладеними дужками | `here] Jupiter is big.` | `test_stage_direction_with_nested_brackets_is_removed_completely` зелений |

## Спостереження (не баги, без червоних тестів)

Нові, з другого кола:

1. Невдалий `--redo` не лишає сліду в маніфесті (примітка 3 розробника): запис `ok` без поля помилки. Сценарій саме цього й вимагає (статус `ok`, попередня тривалість); збій видно у виводі й коді виходу.
2. Відносний шлях сценарію, запущений з іншої робочої папки, вважається «іншим сценарієм» і вимагає `--adopt` (примітка 1 розробника). Відмова безпечна. Інше написання того самого шляху (`work/./story.md`) розпізнається як той самий сценарій — перевірено тестом.
3. Після успішного `warm_up()` пізній `EngineUnavailable` із `synthesize` зупиняє прогін уже після змін у папці (примітка 4 розробника). Сценарій «Рушій не стартував» описує відмову завантаження моделі, яку покриває `warm_up`; цей залишковий випадок тестом не покрито.
4. Перевірка тривалості при повторному використанні не відрізняє підмінені файли однакової довжини; узгодженість після переривання забезпечує порядок запису маніфесту (перевірено тестами B1).

Лишилися з першого кола, рішення за користувачем: відхилення 5 (`--first N` понад кількість блоків → помилка), відхилення 8 (у абзаці з відступом у 4 пробіли губиться перший рядок, також у `.txt`), відхилення 1 (`cuda` першим, не перевіряється без torch). Автопосилання `<https://…>`, голі URL, HTML-теги, таблиці й setext-заголовки озвучуються як є — повторно не перевірялося.

## Що не покрито й чому

- `narrator/engines/chatterbox.py` з моделлю, зокрема `ChatterboxEngine.warm_up`: немає torch; `warm_up` перевірено лише на фейковому рушії. Задачі 8.x на Mac.
- Реальне декодування `.mp3` (з ffmpeg перевірено `.m4a`; mp3 покрито фейком).
- Справжній термінал і справжній Ctrl+C: імітуються підмінами `stdin.isatty`/`input`, `KeyboardInterrupt` з рушія та з `os.replace`.
- N3 з рев'ю (`ENOSPC` на записі WAV і маніфесту): сценарію в специфікації немає, тест не писався; розробник перевіряв вручну.
- Запис у типову `data/` проєкту; macOS і Python 3.13.

## tasks.md

Відмічено в другому колі: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7, 9.9 (9.8 відмітив розробник; 7.4 уже було відмічено до початку цього кола, не мною).

Не відмічено: 7.1 і 8.1–8.5 (не чіпалися: рішення й ручна перевірка користувача).

## Файли, які треба прибрати

Нічого нового. Тимчасових файлів і `__pycache__` тести в проєкті не лишили (старий `./__pycache__` у корені існував раніше).

## Таблиця «Scenario → тест → статус»

У дужках — кількість тестів на сценарій.

| № | Spec | Requirement | Scenario | Тест | Статус |
|---|---|---|---|---|---|
| 1 | voice-profile | Створення іменованого профілю зі зразка | Профіль із WAV-зразка | `test_profiles.py::test_profile_from_wav_sample` | passed (1) |
| 2 | voice-profile | Створення іменованого профілю зі зразка | Стереозразок зводиться до моно | `test_profiles.py::test_stereo_sample_is_mixed_down_to_mono` | passed (1) |
| 3 | voice-profile | Створення іменованого профілю зі зразка | Вихідний файл зразка не змінюється | `test_profiles.py::test_source_sample_file_is_left_untouched` | passed (1) |
| 4 | voice-profile | Створення іменованого профілю зі зразка | Недопустиме ім'я профілю | `test_profiles.py::test_invalid_profile_name_is_rejected` | passed (1) |
| 5 | voice-profile | Створення іменованого профілю зі зразка | Ім'я вже зайняте | `test_profiles.py::test_existing_name_without_replace_is_rejected` | passed (1) |
| 6 | voice-profile | Створення іменованого профілю зі зразка | Заміна наявного профілю | `test_profiles.py::test_replace_overwrites_sample_and_metadata` | passed (1) |
| 7 | voice-profile | Перевірка якості зразка | Надто короткий зразок | `test_profiles.py::test_too_short_sample` | passed (1) |
| 8 | voice-profile | Перевірка якості зразка | Надто тихий зразок | `test_profiles.py::test_too_quiet_sample` | passed (1) |
| 9 | voice-profile | Перевірка якості зразка | Зразок із кліпінгом | `test_profiles.py::test_clipped_sample` | passed (1) |
| 10 | voice-profile | Перевірка якості зразка | Файл зразка відсутній | `test_profiles.py::test_missing_sample_file` | passed (1) |
| 11 | voice-profile | Перевірка якості зразка | Непідтримуваний або пошкоджений файл | `test_profiles.py::test_unsupported_extension`<br>`test_profiles.py::test_damaged_wav_file`<br>`test_profiles.py::test_compressed_sample_that_ffmpeg_cannot_decode` | passed (3) |
| 12 | voice-profile | Перевірка якості зразка | Попередження про довгий зразок | `test_profiles.py::test_long_sample_warns_but_creates_profile` | passed (1) |
| 13 | voice-profile | Зразки у стиснених форматах потребують ffmpeg | M4A-зразок за наявності ffmpeg | `test_profiles.py::test_m4a_sample_with_fake_ffmpeg`<br>`test_profiles.py::test_m4a_sample_goes_through_the_same_quality_checks`<br>`test_profiles.py::test_m4a_sample_with_real_ffmpeg`<br>`test_profiles.py::test_short_m4a_with_real_ffmpeg_is_rejected` | passed (4) |
| 14 | voice-profile | Зразки у стиснених форматах потребують ffmpeg | MP3-зразок без ffmpeg | `test_profiles.py::test_mp3_sample_without_ffmpeg` | passed (1) |
| 15 | voice-profile | Зразки у стиснених форматах потребують ffmpeg | WAV-зразок без ffmpeg | `test_profiles.py::test_wav_sample_without_ffmpeg` | passed (1) |
| 16 | voice-profile | Підтвердження згоди на використання голосу | Власний голос, підтверджений прапорцем | `test_profiles.py::test_own_voice_confirmed_by_flag` | passed (1) |
| 17 | voice-profile | Підтвердження згоди на використання голосу | Голос іншої людини за згодою | `test_profiles.py::test_other_persons_voice_with_permission` | passed (1) |
| 18 | voice-profile | Підтвердження згоди на використання голосу | Згода іншої людини без імені власника | `test_profiles.py::test_permission_without_owner_name` | passed (1) |
| 19 | voice-profile | Підтвердження згоди на використання голосу | Без підтвердження в неінтерактивному запуску | `test_cli.py::test_non_interactive_profile_add_without_consent`<br>`test_profiles.py::test_no_consent_in_non_interactive_run` | passed (2) |
| 20 | voice-profile | Підтвердження згоди на використання голосу | Інтерактивний запит прийнято | `test_profiles.py::test_interactive_prompt_accepted` | passed (1) |
| 21 | voice-profile | Підтвердження згоди на використання голосу | Інтерактивний запит відхилено | `test_profiles.py::test_interactive_prompt_declined` | passed (1) |
| 22 | voice-profile | Лише власні голоси та голоси за згодою | Свіже встановлення не має голосів | `test_profiles.py::test_fresh_install_has_no_voices` | passed (1) |
| 23 | voice-profile | Лише власні голоси та голоси за згодою | URL замість файлу зразка | `test_profiles.py::test_url_instead_of_sample_file` | passed (1) |
| 24 | voice-profile | Лише власні голоси та голоси за згодою | Довідка називає призначення | `test_profiles.py::test_help_states_the_purpose` | passed (1) |
| 25 | voice-profile | Перелік і видалення профілів | Перелік профілів | `test_profiles.py::test_list_profiles` | passed (1) |
| 26 | voice-profile | Перелік і видалення профілів | Видалення профілю | `test_profiles.py::test_remove_profile` | passed (1) |
| 27 | voice-profile | Перелік і видалення профілів | Видалення неіснуючого профілю | `test_profiles.py::test_remove_missing_profile` | passed (1) |
| 28 | script-narration | Нарізання сценарію на блоки | Абзаци й розділи | `test_script.py::test_paragraphs_and_sections`<br>`test_script.py::test_paragraphs_and_sections_in_manifest` | passed (2) |
| 29 | script-narration | Нарізання сценарію на блоки | Довгий абзац ділиться за реченнями | `test_script.py::test_long_paragraph_splits_at_sentences` | passed (1) |
| 30 | script-narration | Нарізання сценарію на блоки | Речення, довше за ліміт | `test_script.py::test_sentence_longer_than_limit_splits_at_punctuation`<br>`test_script.py::test_sentence_longer_than_limit_without_punctuation_splits_at_spaces` | passed (2) |
| 31 | script-narration | Нарізання сценарію на блоки | Скорочення не розривають речення | `test_script.py::test_abbreviations_do_not_end_a_sentence` | passed (1) |
| 32 | script-narration | Нарізання сценарію на блоки | Однакове нарізання при повторі | `test_script.py::test_same_chunking_on_repeat` | passed (1) |
| 33 | script-narration | Вилучення невимовного вмісту | Розмітка markdown прибирається | `test_script.py::test_markdown_markup_is_removed` | passed (1) |
| 34 | script-narration | Вилучення невимовного вмісту | Режисерські позначки прибираються | `test_script.py::test_stage_directions_are_removed` | passed (1) |
| 35 | script-narration | Вилучення невимовного вмісту | Абзац лише з позначкою пропускається | `test_script.py::test_paragraph_with_only_a_direction_is_skipped`<br>`test_script.py::test_paragraph_with_only_a_direction_leaves_no_gap_in_files` | passed (2) |
| 36 | script-narration | Вилучення невимовного вмісту | Код, коментарі й front matter не озвучуються | `test_script.py::test_code_comments_and_front_matter_are_not_spoken` | passed (1) |
| 37 | script-narration | Вилучення невимовного вмісту | Заголовки не озвучуються за замовчуванням | `test_script.py::test_headings_are_not_spoken_by_default` | passed (1) |
| 38 | script-narration | Вилучення невимовного вмісту | Озвучення заголовків за прапорцем | `test_script.py::test_headings_are_spoken_with_flag` | passed (1) |
| 39 | script-narration | Попередній перегляд нарізання без синтезу | Сухий прогін | `test_pipeline.py::test_dry_run`<br>`test_pipeline.py::test_dry_run_with_out_creates_nothing`<br>`test_pipeline.py::test_dry_run_does_not_touch_existing_narration` | passed (3) |
| 40 | script-narration | Аудіо та маніфест на кожен блок | Повний прогін | `test_pipeline.py::test_full_run` | passed (1) |
| 41 | script-narration | Аудіо та маніфест на кожен блок | Маніфест називає голос і рушій | `test_pipeline.py::test_manifest_names_voice_and_engine` | passed (1) |
| 42 | script-narration | Аудіо та маніфест на кожен блок | Власна вихідна папка | `test_pipeline.py::test_custom_output_folder` | passed (1) |
| 43 | script-narration | Перегенерація лише змінених блоків | Повторний запуск без змін | `test_pipeline.py::test_rerun_without_changes` | passed (1) |
| 44 | script-narration | Перегенерація лише змінених блоків | Змінено один абзац | `test_pipeline.py::test_one_paragraph_changed` | passed (1) |
| 45 | script-narration | Перегенерація лише змінених блоків | Вставлено новий абзац | `test_pipeline.py::test_new_paragraph_inserted` | passed (1) |
| 46 | script-narration | Перегенерація лише змінених блоків | Абзац видалено | `test_pipeline.py::test_paragraph_removed` | passed (1) |
| 47 | script-narration | Перегенерація лише змінених блоків | Аудіофайл зник | `test_pipeline.py::test_audio_file_disappeared` | passed (1) |
| 48 | script-narration | Перегенерація лише змінених блоків | Інший профіль голосу | `test_pipeline.py::test_other_voice_profile` | passed (1) |
| 49 | script-narration | Захист вихідної папки іншого сценарію | Папка належить іншому сценарію | `test_safety.py::test_folder_belongs_to_another_script`<br>`test_safety.py::test_folder_of_another_script_given_with_out` | passed (2) |
| 50 | script-narration | Захист вихідної папки іншого сценарію | Блоки без маніфесту | `test_safety.py::test_block_files_without_manifest` | passed (1) |
| 51 | script-narration | Захист вихідної папки іншого сценарію | Свідоме продовження після перейменування сценарію | `test_safety.py::test_adopt_after_renaming_the_script` | passed (1) |
| 52 | script-narration | Захист вихідної папки іншого сценарію | Сухий прогін попереджає про чужу папку | `test_safety.py::test_dry_run_warns_about_foreign_folder`<br>`test_safety.py::test_dry_run_warns_about_blocks_without_manifest` | passed (2) |
| 53 | script-narration | Примусова перегенерація вибраних блоків | Перегенерація одного блока | `test_pipeline.py::test_redo_one_block` | passed (1) |
| 54 | script-narration | Примусова перегенерація вибраних блоків | Список і діапазон | `test_pipeline.py::test_redo_list_and_range` | passed (1) |
| 55 | script-narration | Примусова перегенерація вибраних блоків | Номер поза межами | `test_pipeline.py::test_redo_out_of_range`<br>`test_pipeline.py::test_redo_out_of_range_on_fresh_folder_writes_nothing` | passed (2) |
| 56 | script-narration | Примусова перегенерація вибраних блоків | Невдала перегенерація зберігає попередній дубль | `test_safety.py::test_failed_redo_keeps_previous_take`<br>`test_safety.py::test_interrupted_redo_keeps_previous_take` | passed (2) |
| 57 | script-narration | Пробний режим | Перші N блоків | `test_pipeline.py::test_first_n_blocks` | passed (1) |
| 58 | script-narration | Пробний режим | Один вибраний блок | `test_pipeline.py::test_only_one_block` | passed (1) |
| 59 | script-narration | Пробний режим | Повний прогін після пробного | `test_pipeline.py::test_full_run_after_trial` | passed (1) |
| 60 | script-narration | Пробний режим | Недопустиме значення | `test_pipeline.py::test_first_zero_is_rejected` | passed (1) |
| 61 | script-narration | Стійкість до збоїв під час синтезу | Збій на одному блоці | `test_pipeline.py::test_failure_on_one_block` | passed (1) |
| 62 | script-narration | Стійкість до збоїв під час синтезу | Повтор після збою | `test_pipeline.py::test_retry_after_failure` | passed (1) |
| 63 | script-narration | Стійкість до збоїв під час синтезу | Переривання користувачем | `test_pipeline.py::test_interrupted_by_user`<br>`test_safety.py::test_interrupt_during_final_renames_after_insert`<br>`test_safety.py::test_io_error_during_final_renames_after_insert`<br>`test_safety.py::test_interrupt_during_final_renames_after_removal`<br>`test_safety.py::test_assembly_after_interrupted_renames_has_every_block_in_place` | passed (5) |
| 64 | script-narration | Складання блоків в один файл | Складання повного сценарію | `test_assemble.py::test_assemble_full_script`<br>`test_assemble.py::test_assembled_audio_is_blocks_in_order_with_silence_between` | passed (2) |
| 65 | script-narration | Складання блоків в один файл | Власні паузи | `test_assemble.py::test_custom_pauses` | passed (1) |
| 66 | script-narration | Складання блоків в один файл | Складання без ffmpeg і без залежностей моделі | `test_assemble.py::test_assemble_without_ffmpeg_and_model_dependencies` | passed (1) |
| 67 | script-narration | Складання блоків в один файл | Є неготові блоки | `test_assemble.py::test_unfinished_blocks_failed`<br>`test_assemble.py::test_unfinished_blocks_pending` | passed (2) |
| 68 | script-narration | Складання блоків в один файл | Часткове складання для прослуховування | `test_assemble.py::test_partial_assembly` | passed (1) |
| 69 | script-narration | Складання блоків в один файл | Аудіо не відповідає маніфесту | `test_assemble.py::test_audio_missing_for_ok_block`<br>`test_assemble.py::test_blocks_with_different_sample_rates`<br>`test_assemble.py::test_mismatch_is_reported_even_with_partial` | passed (3) |
| 70 | script-narration | Складання блоків в один файл | Папка без маніфесту | `test_assemble.py::test_folder_without_manifest`<br>`test_assemble.py::test_missing_target` | passed (2) |
| 71 | script-narration | Складання блоків в один файл | Вихідний файл не може замінити маніфест чи блок | `test_assemble.py::test_output_cannot_replace_manifest_or_block` | passed (1) |
| 72 | script-narration | Складання блоків в один файл | Вихідний файл не WAV | `test_assemble.py::test_output_must_be_wav` | passed (1) |
| 73 | script-narration | Змінний рушій синтезу | Немає залежностей рушія за замовчуванням | `test_engines.py::test_default_engine_without_dependencies`<br>`test_engines.py::test_default_engine_without_dependencies_keeps_existing_narration` | passed (2) |
| 74 | script-narration | Змінний рушій синтезу | Невідомий рушій | `test_engines.py::test_unknown_engine`<br>`test_engines.py::test_unknown_engine_also_fails_in_dry_run` | passed (2) |
| 75 | script-narration | Змінний рушій синтезу | Зміна рушія перегенеровує блоки | `test_engines.py::test_changing_engine_regenerates_blocks` | passed (1) |
| 76 | script-narration | Змінний рушій синтезу | Недоступний рушій не чистить вихідну папку | `test_safety.py::test_unavailable_engine_does_not_clean_the_folder`<br>`test_safety.py::test_default_engine_without_dependencies_does_not_clean_the_folder` | passed (2) |
| 77 | script-narration | Змінний рушій синтезу | Рушій не стартував | `test_safety.py::test_engine_did_not_start` | passed (1) |
| 78 | script-narration | Вбудований рушій-заглушка | Рушій-заглушка без залежностей моделі | `test_engines.py::test_stub_engine_without_model_dependencies` | passed (1) |
| 79 | script-narration | Вбудований рушій-заглушка | Заглушка детермінована | `test_engines.py::test_stub_is_deterministic` | passed (1) |
| 80 | script-narration | Зрозумілі помилки вхідних даних | Немає такого профілю | `test_pipeline.py::test_unknown_profile`<br>`test_pipeline.py::test_unknown_profile_when_there_are_none` | passed (2) |
| 81 | script-narration | Зрозумілі помилки вхідних даних | Профіль не вказано | `test_pipeline.py::test_voice_not_given` | passed (1) |
| 82 | script-narration | Зрозумілі помилки вхідних даних | Профіль без запису про згоду | `test_pipeline.py::test_profile_without_consent_record` | passed (1) |
| 83 | script-narration | Зрозумілі помилки вхідних даних | Файл сценарію відсутній | `test_pipeline.py::test_missing_script_file` | passed (1) |
| 84 | script-narration | Зрозумілі помилки вхідних даних | Порожній сценарій | `test_pipeline.py::test_empty_script`<br>`test_pipeline.py::test_empty_script_does_not_create_default_folder` | passed (2) |
| 85 | script-narration | Зрозумілі помилки вхідних даних | Сценарій не в UTF-8 | `test_pipeline.py::test_script_not_utf8` | passed (1) |
| 86 | script-narration | Зрозумілі помилки вхідних даних | Зразок профілю не відповідає контрольній сумі | `test_safety.py::test_sample_does_not_match_checksum`<br>`test_safety.py::test_sample_mismatch_creates_no_output_folder`<br>`test_safety.py::test_recreating_the_profile_makes_it_usable_again` | passed (3) |
| 87 | script-narration | Самостійність і локальність інструмента | Довідка без залежностей моделі | `test_cli.py::test_help_without_model_dependencies`<br>`test_cli.py::test_subcommand_help_without_model_dependencies` | passed (2) |
| 88 | script-narration | Самостійність і локальність інструмента | Робота без .env і ключів | `test_cli.py::test_works_without_env_file_and_keys` | passed (1) |
| 89 | script-narration | Самостійність і локальність інструмента | Повний конвеєр без мережі | `test_cli.py::test_full_pipeline_without_network`<br>`test_cli.py::test_full_pipeline_without_network_in_a_subprocess` | passed (2) |

## Тести поза сценаріями

Перевіряють текст вимог (межі порогів, додаткові варіанти) і `narrator/audio.py`. Усього 50; сценарних тестів 122.

| Тест | Що перевіряє | Статус |
|---|---|---|
| `test_assemble.py::test_sentence_break_pause` | Requirement text: 0.15 s of silence after a sentence break by default. | passed |
| `test_assemble.py::test_every_pause_can_be_changed` | Requirement text: each pause length can be changed by a parameter. | passed |
| `test_assemble.py::test_assemble_accepts_the_script_path` | Requirement text: a separate command joins the blocks in the same folder. | passed |
| `test_assemble.py::test_partial_with_everything_ready_has_no_warning` | Requirement text: --partial only matters when blocks are missing. | passed |
| `test_assemble.py::test_output_with_wav_extension_is_accepted` | Requirement text: the result is one WAV file; --output names it. | passed |
| `test_audio.py::test_read_write_round_trip_16_bit` | (юніт-тест) | passed |
| `test_audio.py::test_reads_24_and_32_bit_pcm_as_16_bit` | (юніт-тест) | passed |
| `test_audio.py::test_unreadable_files_raise_audio_error` | (юніт-тест) | passed |
| `test_audio.py::test_to_mono_averages_channels` | (юніт-тест) | passed |
| `test_audio.py::test_stereo_file_round_trip` | (юніт-тест) | passed |
| `test_audio.py::test_peak_dbfs_of_known_sine` | (юніт-тест) | passed |
| `test_audio.py::test_clipped_fraction` | (юніт-тест) | passed |
| `test_audio.py::test_silence` | (юніт-тест) | passed |
| `test_audio.py::test_concat_and_written_length` | (юніт-тест) | passed |
| `test_audio.py::test_module_does_not_use_audioop` | audioop is removed in Python 3.13; the helpers must not import it. | passed |
| `test_cli.py::test_source_never_reads_env_file_or_calls_remote_services` | Requirement text: no .env, no API keys, no YouTube API, no cloud speech services. | passed |
| `test_cli.py::test_errors_go_to_stderr_with_nonzero_exit_code` | Requirement «Зрозумілі помилки вхідних даних»: one message on stderr, no traceback. | passed |
| `test_cli.py::test_default_data_folder_is_next_to_the_tool` | Design: without NARRATOR_HOME data lives in data/ next to narrate.py (not written here). | passed |
| `test_cli.py::test_niche_finder_does_not_depend_on_narrator` | Project convention: the existing CLI must not import the new package. | passed |
| `test_engines.py::test_stub_duration_depends_on_text_length` | Requirement text: the test signal's duration depends on the text length. | passed |
| `test_engines.py::test_default_engine_is_the_voice_cloning_model` | Requirement text: the default engine is the local voice-cloning model, not the stub. | passed |
| `test_pipeline.py::test_first_paragraph_removed_shifts_numbers_down` | Requirement text: audio of a block that only changed its number is reused. | passed |
| `test_pipeline.py::test_replaced_sample_of_the_same_profile_regenerates` | Requirement text: the block hash depends on the voice sample. | passed |
| `test_pipeline.py::test_engine_parameters_change_regenerates` | Requirement text: the block hash depends on the engine with its parameters. | passed |
| `test_pipeline.py::test_foreign_files_in_output_folder_are_kept` | Requirement text: only audio of blocks that left the script is removed. | passed |
| `test_pipeline.py::test_identical_paragraphs_each_get_their_own_audio` | Requirement text: every block has its own file, also when texts repeat. | passed |
| `test_pipeline.py::test_only_list_and_range` | Requirement text: --only takes a list of numbers and ranges. | passed |
| `test_pipeline.py::test_trial_after_trial_keeps_earlier_blocks` | Requirement text: blocks narrated in a trial run are reused later. | passed |
| `test_pipeline.py::test_empty_audio_from_engine_counts_as_failure` | Requirement text: an unfinished audio file must not stay under the block name. | passed |
| `test_pipeline.py::test_utf8_script_with_bom_and_non_ascii_text_is_accepted` | Requirement text: UTF-8 scripts are read as such (BOM, non-ASCII letters). | passed |
| `test_profiles.py::test_invalid_profile_names_boundaries` | Requirement text: 1-40 characters from a-z, 0-9, '-' and '_'. | passed |
| `test_profiles.py::test_replace_with_bad_sample_keeps_old_profile` | Requirement text: a rejected sample MUST NOT create or change a profile. | passed |
| `test_profiles.py::test_duration_boundary_ten_seconds` | Requirement text: shorter than 10 s is rejected, exactly 10 s is accepted. | passed |
| `test_profiles.py::test_quiet_boundary_minus_30_dbfs` | Requirement text: peak below -30 dBFS is rejected, above it is accepted. | passed |
| `test_profiles.py::test_silent_sample_is_rejected_as_too_quiet` | Requirement text: digital silence is below -30 dBFS. | passed |
| `test_profiles.py::test_clipping_boundary_half_percent` | Requirement text: more than 0.5 % of samples at full scale is rejected. | passed |
| `test_profiles.py::test_normal_sample_has_no_warning` | Requirement text: the long-sample warning appears only above 60 s. | passed |
| `test_profiles.py::test_interactive_permission_asks_for_owner` | Requirement text: 'permission' given at the prompt still needs the owner's name. | passed |
| `test_profiles.py::test_sample_option_has_no_remote_source` | Requirement text: a sample is only a local file, never a URL or a person's name. | passed |
| `test_safety.py::test_same_script_by_another_spelling_of_its_path_is_not_foreign` | Requirement text: only a manifest of ANOTHER script file blocks the run. | passed |
| `test_safety.py::test_empty_or_unrelated_folder_is_fine` | Requirement text: only block files without a manifest block the run. | passed |
| `test_safety.py::test_engine_that_starts_proceeds_normally` | Requirement text: warm-up happens before changes, then the stale blocks are redone. | passed |
| `test_safety.py::test_up_to_date_narration_does_not_need_the_model` | Design: warm-up is skipped when nothing has to be synthesized. | passed |
| `test_safety.py::test_swapped_audio_is_not_trusted` | Tasks 9.1: a file whose real duration differs from duration_sec is not reused. | passed |
| `test_script.py::test_multiline_paragraph_is_one_block` | Requirement text: a paragraph is the text between blank lines. | passed |
| `test_script.py::test_plain_txt_script_without_headings` | Requirement text: .txt scripts are split into numbered blocks too. | passed |
| `test_script.py::test_list_quote_image_and_emphasis_markers_are_removed` | Requirement text: list, quote, emphasis markers and images are not spoken. | passed |
| `test_script_edge_cases.py::test_link_url_with_parentheses_is_removed_completely` | Requirement «Вилучення невимовного вмісту»: URL посилань прибираються, текст лишається. | passed |
| `test_script_edge_cases.py::test_reference_link_definition_url_is_not_spoken` | Requirement «Вилучення невимовного вмісту»: URL посилань не озвучуються. | passed |
| `test_script_edge_cases.py::test_stage_direction_with_nested_brackets_is_removed_completely` | Requirement «Вилучення невимовного вмісту»: режисерські позначки у квадратних дужках прибираються. | passed |
