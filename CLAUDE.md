# CLAUDE.md — Sova Scanner / ORACLE-T

Платформа тендерной аналитики для МИРТЕК (счётчики электроэнергии, АСКУЭ): собирает закупки с
площадок, отбирает релевантные профилями и ИИ, разбирает документацию, сопоставляет требования
с каталогом продукции (МИРТЕК и конкуренты) и считает шансы на победу. Интерфейс и все тексты —
на русском. Этот файл — карта проекта, чтобы не перечитывать код в каждой сессии; подробности
по разделам — в `oracle-t/ARCHITECTURE.md` (3000+ строк, оглавление: `grep -n "^## "`).

## Раскладка

```
oracle-tender-main/            ← не git-репозиторий (git status/diff не работают)
├── CLAUDE.md
├── README.md, DEPLOY.md       ← установка (install.sh: server|docker|local), обновление (update.sh)
├── oracle-t-tender-scoring.md ← описание механизма оценки тендеров (профиль компании, продукция, профили)
├── ORACLE-T.html              ← статический прототип интерфейса
└── oracle-t/
    ├── ARCHITECTURE.md        ← главный документ: по разделам, что и почему сделано (с датами)
    ├── README.md              ← запуск, тесты, источники тендеров
    ├── CRITERIA.md            ← критерии соответствия и реестры допуска
    ├── AI_SCORE_PROMPTS.md    ← промпты AI-оценки
    ├── AI_REVIEW_QUALITY.md   ← качество разбора ИИ: классы ошибок, варианты (RAG и др.), план (14.12.2026)
    ├── ARSHIN_ANALYTICS.md    ← ТЗ на новый блок «Аналитика»: рынок ПУ по поверкам ФГИС «Аршин» (29.10.2026)
    ├── run.sh                 ← локальный стенд: Postgres (Homebrew) + uvicorn :8000 + vite :5173
    ├── docker-compose.yml
    ├── backend/               ← FastAPI + SQLAlchemy 2 (sync) + Alembic, Python 3.11
    └── frontend/              ← React 18 + Vite + TypeScript + Tailwind
```

### Backend (`oracle-t/backend/app`)
- `api/endpoints/*.py` — роутеры (tenders, relevance, analytics, export, sources, company_profile,
  manufacturers, integrations, upper_software, users, logs, notifications, tags, …);
  `api/deps.py` — `get_current_user`, `require_role`, `parse_okpd2`, `resolve_relevance_profiles`.
- `services/*.py` — вся бизнес-логика (эндпоинты тонкие). Ключевые:
  - `tender_service.py` — `TenderFilters`, `_build_conditions`, список/доска/воронка (`count_tenders`,
    funnel). Список, Kanban, аналитика и Excel-выгрузка обязаны фильтровать одинаково — через
    общие `TenderFilters`/`apply_tender_filters`; эндпоинты — одной зависимостью `tender_filters`
    (`api/endpoints/tenders.py`), Excel — тоже через неё и `list_tenders` (раздел 171).
    Скорость на сотни тысяч закупок (раздел 175): склейка «Все» — окно только по записям, отвечающим фильтру,
    и отмеченным; ключ перепубликации и строка поиска хранятся (`tenders.twin_key`/`search_text`, триггер
    `tenders_derived_keys`, поиск — триграммный индекс), воронка — один запрос с `FILTER` на профили.
  - `relevance_service.py` — движок отбора `match_profile` (исключения → слова → ОКПД2),
    `tokenize`/`tender_text` (title + customer_name + procurement_method), отметка
    `tenders.passed_relevance_filter` общими профилями, `backfill`.
  - `relevance_profile_service.py` — совпадения профилей в `relevance_profile_matches`
    (`refresh_matches`: полный пересчёт при смене `rules_version`, иначе инкремент по
    `tenders.updated_at`), `preview`, `prepare_for_filter` (с `FOR UPDATE`), `can_edit`.
  - `ai_*`, `analysis_service`, `compliance_service`, `tender_analysis` — ИИ-разбор, матрица
    соответствия, AI-оценка; провайдеры YandexGPT, DeepSeek и Qwen (оба через RouterAI) — `ai_provider_service`; Claude и GigaChat убраны 20.10.2026 (раздел 66 ARCHITECTURE.md).
  - `product_catalog_service`, `fgis_*`, `catalog_*`, `manufacturer_*` — справочник продукции.
- `adapters/` — площадки (`eis*`, `roseltorg`, `sberbank_ast`, `fabrikant`, `tektorg`, `etpgpb`,
  `etprf`, `zakazrf`, `lot_online`, внешние каналы `gosplan`, `seldon`, `tenderplan` — у него
  `list_history`: опрос сам покрывает период с 1 января позапрошлого года (`history_target`, раздел 176) поиском по условиям ключей (выдача по ключам — только с 10.03.2026), `sources.history_from`, раздел 171; у `gosplan` — тоже, по месяцам `published_after/before`) и каталоги
  (`fgis`, `mirtek_catalog`, `manufacturer_site`, `rusprofile`). Интерфейс — `adapters/base.py`,
  реестр — `adapters/registry.py`.
- `core/scheduler.py` (APScheduler: опрос площадок, сроки, уборка), `core/jobs.py` (фоновые задачи).
- `models/` — одна сущность на файл; `alembic/versions/NNNN_name.py` — миграции с нумерацией
  (последняя — `0171_or_analog_explanation`), докстринг миграции объясняет «зачем».
- Замечания тендерного специалиста (10.12.2026): записи реестров допуска пересопоставляются по строкам прошлого опроса сразу после обновления (`registry_polling.MATCH_RULES_VERSION`, `rematch_after_update`), СПОДЭС Энергомеры по «SPDs» (`designation_facts`), габариты по способу установки (`product_form_factor.resolve_by_mounting`), правка серии (`/characteristics/similar`); раздел 183.
- Замечания Холодова (10.12.2026): форма собственности в ключе перепубликации (`tender_service.fold_org_name`, SQL-функция
  `fold_org_name`), номер ЕИС записи площадки без номера (`eis_number_for_platform_record`/`adopt_platform_twins`),
  «только поверка» — не наше (`ai_relevance_service.rule_answer`), «Условия договора» без сроков закупки; раздел 184.
- Качество разбора ИИ — план и классы ошибок в `oracle-t/AI_REVIEW_QUALITY.md`; ответ заключения проверяется кодом (`ai_conclusion_service.answer_violations`/`enforce_rules`: «проверил на сайте», реестр как причина «не подходим» в работах), записи ГИСП — корпус словом и уровень локализации «D17-2» (`registry_polling`, правила v5); раздел 188.
- Интерфейс НАРТИС-Р1/Р3 — только по коду в написании («(все модификации)» не добавляется, «BT», «ZB2»), решение
  у обозначения достаётся его двойникам (`dictionary.variant_twins`, `twins.twin_key`); раздел 189.
- Интерфейс по коду — одно правило `meter_market_interface.decide` (справочник → таблица → запасное правило
  Энергомеры); код модуля связи в конце обозначения (`code_decoder.module_hits`), свои записи аналитика без отметки
  «проверено» (`ownership.own_code_entries`); раздел 190.
- Общие защиты «Расшифровки кодов» у всех производителей: перечень «(…и др.)» — примеры, не каналы (`_without_examples`),
  коды интерфейса вне первой серии не теряются (`InterfaceHit.stray` → согласование, свои записи учитываются), «n —
  стандарт/технология» — `Code.vague`, точный код главнее семейства и в склеенной группе, «CE307» — название; ответ правки
  справочника — `effect` (`dictionary.code_effect`, `EffectBanner` в `CodeEntries.tsx`); раздел 191.
- Сменный модуль в обозначении («+см.м2GS04», «GB04смPLCRF») — `code_decoder._swappable` → «Bluetooth + mod (GSM)»;
  строчные x/y в коде — заполнители цифр («Bx», «Gxxy»); «СЕ» + цифры — название, «SPDS» — протокол, «0PR1» — опечатка;
  раздел 192.
- Код модуля связи с подписью без канала («BPL03 — замена брака») — интерфейс как записано (`Code.verbatim`, только в
  `module_hits`); правка справочника, значение которой ничего не задаёт, — предупреждение в `effect`; раздел 193.
- Документы закупок (15.12.2026): ЕИС по номеру без поиска для 223-ФЗ и только карточка с тем же номером (`EisAdapter._open_notice`, `parse_document_links`), общий запасной путь через ЕИС (`document_service.list_document_refs`), 502 с причиной вместо пустого списка, сверка комплекта раз в 6 ч (`refresh_tender_documents`, таблица `tender_document_checks`), RAR через bsdtar/7z/unrar, ODT/ODS, OCR картинок; проверка одной закупки по шагам — `python -m app.services.document_doctor <номер>`, слепок HTTP-ответов выборки закупок для разбора на стенде — `python -m app.services.document_capture`; раздел 194.
- Страницы zakupki.gov.ru с 11.12.2026 закрыты «Проверкой браузера» (Anubis, не обходим; `http_utils.BrowserCheckError`),
  хранилище файлов — нет: перечень файлов ЕИС — Госплан → сайт ЕИС → Тендерплан (`eis_file_list`,
  `EisAdapter.download_documents`), файлы площадки, закрытые входом, — из ЕИС (`document_service._eis_instead_of_gated`),
  промежуточный сертификат zakazrf/Газпромбанка — по AIA, формат файла — по содержимому (`real_extension`); раздел 195.
- «Карточка ЕИС», этап и статус закупок ЕИС с 15.12.2026 — из открытых данных ЕИС через Госплан (`eis_open_data`,
  `GosplanAdapter.eis_card`/`purchase_details`, ответы помнятся 5 мин): подписи полей как на сайте, источник в
  `payload["source"]`; отслеживание при смене источника карточки снимает слепок заново без событий
  (`tender_monitor_service._rebase_card`, срок подачи — при сдвиге ≥ 12 ч); раздел 196.
- Протоколы и победители из открытых данных ЕИС (16.12.2026): печатные формы протоколов 44-ФЗ — в документах
  (`eis_file_list.gosplan_44_protocols`), класс документа от источника (`DocumentRef.document_class`, файлы протоколов
  223-ФЗ — «Протокол» при любом имени), файл известного протокола не даёт второго события (`payload["files"]`, ключ
  слепка `protocol_files`); победитель по контракту — `GosplanAdapter.winner_contract` (у 223-ФЗ поставщика в
  открытых данных нет — только итоговый протокол); раздел 199.
- Документы закупки — сеть и разбор вне транзакции (`_release`): строки «скачивается» (`pending`) коммитятся до
  скачивания, карточка получает их сразу, файлы — после ответа (`defer`), перечень у площадки запрашивает один
  запрос (`listing_since`), разбор ждёт файлы (`wait_for_downloads`), сверка занимается одна (`_claim_refresh`); раздел 198.
- Задачи справочника не держат транзакцию, пока ждут сеть: `db/network_gate.released_during_network` (очередь каталога,
  обходы сайтов, сверка документов, реестры допуска, кнопки каталога) + `before_network()` в `fetch_with_retry`, клиентах
  моделей и прямых запросах — отпускает транзакцию с одними чтениями; циклы фиксируют позицию до запроса; ФГИС без
  ответа 2 раза подряд — 10 мин не спрашивается (`fgis.outage_reason`); раздел 200.
- Роль «Менеджер» (15.12.2026): права — список разрешённых изменений `role_access.MANAGER_WRITES`, проверка в
  `deps.get_current_user`; его ответы на заключение ждут проверки администратора (`awaiting_review`, модель видит
  только `MODEL_VISIBLE`), страница «Тендеры → Ответы» (`pages/Answers.tsx`, `ai_feedback_service.accept/reject/replace`),
  каталог/компания — под замочком (`board/ManagerLock.tsx`), вкладка «Информация» и просмотры
  (`tender_info_service`, таблица `tender_views`), аватары BoardUI (`board/Avatar.tsx`); раздел 197.
- Роль «Тендерный специалист» (16.12.2026, `tender_specialist`): в работе как администратор — проверка «как админ»
  `models/user.is_tender_admin` / `deps.require_tender_admin`, на фронте `access.isTenderAdmin`; системные блоки
  (Аналитика, Пользователи, Обновление, Модели ИИ) — `require_admin`/`require_analytics`; раздел 203.
- «Логирование» открыто всем ролям (16.12.2026, раздел 205); ошибки Bitrix24 там — компоненты `integrations`
  (`push_bitrix24_*`, `test_bitrix24_connection`) и `monitoring` (`push_bitrix24_events:*`), уровень WARNING.
- Ответ менеджера на валидации в карточке — проверяющему с текстом и кнопкой «Проверить в «Ответах»», остальным размыт
  (`answers/ReviewLock.LockedAnswer`); «Ответы» во всю ширину; карточка закупки на BoardUI (`Tabs`, `Chip`, `Counter`,
  `Tooltip` → `board/Tip.tsx`, `Dropdown`, `LinkButton`, `Textarea`); `ghost` у BoardUI — тон акцента, обычная кнопка —
  `secondary`; раздел 207.
- Подтверждение «Расшифровки кодов» по позициям (16.12.2026): галочки у обозначений, у снятых — интерфейс модификации
  решением аналитика, причина только для снятых (`POST /meter-market/types/{id}/confirm-codes`, `ConfirmCodesDialog.tsx`);
  позиция буквы в обозначении по ролям кодов группы (`code_decoder.group_role`: S в «S2T2HQ» у МИР — реле, не DIN),
  цифра-количество у функций и номер модуля у интерфейса при «цифра — исполнение модуля» в справочнике
  (`_read_counted`, `Codebook.module_digits`); раздел 201.
- Ссылка на закупку (16.12.2026): кнопка в шапке карточки `tender-detail/ShareTenderButton.tsx` + «с названием» в «⋯»,
  копирование с запасным путём для http (`utils/share.copyText`); ведёт на `/tenders/<id>` — `GET /tenders/{id}` без
  фильтров и профилей; вход возвращает по `/login?next=…` (`ProtectedRoute`, `safeNextPath`); раздел 202.
- Замечания тендерного специалиста по каталогу и закупкам (16.12.2026): руководство прибора — по рангу
  (`manual_documents.manual_rank`, «Руководство оператора»/конфигуратор/описание типа — не руководство, разовая уборка
  `product_manual_ingest.repair_wrong_manual_links`), класс точности и габариты — обычными значениями
  (`characteristic_values.shown_value`), включение по обозначению исполнения (`meter_kind.connection_from_designation`),
  автозапись реестра после формы без правок — `registry_polling.is_auto_record`, матрица каталога — группы корпусов и
  строка ВПУ (`ProductMatrix.tsx`), `?m=&p=` в адресе каталога; отбор «ё» = «е», исключения тепловых узлов/ИТП/посетителей
  (миграция 0156), точные копии одной площадки в «Всех», эталон ТЗ с противоречием каталога — «частично»; карточка Сбербанк-АСТ нового
  вида (без `xmlData`) — `formData` браузером (`sberbank_ast.fetch_form_data` → `form_data_xml`, теги строчными); раздел 204.
- Единый формат показа характеристик каталога (16.12.2026): `value_format.display_value` — только при выдаче (карточка
  `meter_parameter_card._unified`, `CharacteristicOut.shown_value`/`no_data`), хранимое значение и матрица не меняются;
  «не указано»/«нет информации» — «—» с подсказкой и не пишется (`characteristic_values.is_no_data`); логика работы для
  пользователей — Wiki-раздел «Как это устроено» (`content/wiki/logic.ts`), правило и статья меняются вместе; раздел 206.
- Запись в реестре допуска — требование к производителю (16.12.2026, 32616712092): факты реестра начинаются итогом
  по моделям типа закупки (`registry_records_service.model_records`/`suitable`, годная — действует и ≥ 113 баллов),
  «не соответствует» модели при годной записи у подходящей модели правит `compliance_service.apply_registry_records`,
  эталон ТЗ запись в реестре не подтверждает; раздел 209.
- Отбор (17.12.2026): окно «(слова)~N» — наименьшее со всеми терминами (`relevance_service._fits_window`), повтор
  ответа ИИ-отбора — по названию и коду ОКПД2 (`ai_relevance_service.cache_key`), общие профили по умолчанию —
  всегда «любой» (`tender_filters`), «срок подачи с/по» — московские сутки; 232-РУ ↔ записи 32-РУ — так задумано,
  псевдоним по номеру ГРСИ (`registry_polling._REGISTRY_TYPE_ALIASES`, правила v7: на боевом `model_code` пуст); раздел 210.
- Роль кода по позиции (17.12.2026): «R — в начале кода — реактивная; в интерфейсах — RS485» у Меркурия — `Code.leading`,
  начало кода — `code_decoder.lead_group`; «.» из справочника серию интерфейсов не обрывает; раздел 211.
- «Поверено счётчиков» на дату пакета (17.12.2026): отчёт поквартальный, число «всего на …» — `meter_market_report._to_date`
  (`overview.to_date`, только у года/«Все годы» — `Period.cut_at_edge`); раздел 212.
- Проверка разбора по всем производителям (17.12.2026): заполнители «GX (X — …)»/«х»/«X1X2X3X4X5» (`_PLACEHOLDER_MEANING`),
  модуль с буквой отдельного кода — только после «-» (`Code.shadowed`), запасные чтения `_read_loose` (скобки, «XX/XX»),
  каналы «EIA 485»/«2G/3G»/«ISM»/«PLRF», `_SERVICE_WORDS`; миграция 0158 пересчитывает; раздел 213.
- «Признак: Есть/Нет» в значении «Расшифровки кодов» (17.12.2026, СЭБ-1ТМ.04 и ещё 8 типов НЗиФ/ТЕ): «Нет» — каналов нет,
  «Есть» — название признака (`code_decoder._stated_parts`), миграция 0159 пересчитывает; раздел 214.
- Код интерфейса «Gn» без номера («PBR.G» у Меркурия) — тот же «Gn», канал не решается кодом (`_read_loose`,
  `Code.vague`), остаётся интерфейс модификации; миграция 0160 пересчитывает; раздел 216.
- СЭБ-1ТМ.04/.04Т: столбцы «радиомодем»/«RS-485» в начальном справочнике 0124 были перепутаны — исправлены данные и
  записи (миграция 0161 меняет только дословно ошибочный текст); раздел 217.
- Код интерфейса внутри названия модели («04» в «СЭБ-1ТМ.04») не читается: `code_decoder._inside_model_name`,
  `Codebook.models`; не-интерфейсные коды («234» у Меркурия) и запись о модели целиком — как раньше; раздел 218.
- ПП 890 Инкотекса — по модели Меркурия в обозначении (150/204/208/234/238/350 — «да», другие — «нет»):
  `rules.apply_incotex_smart`; «ПП 890 всех модификаций» не задевает чужие модели под этим ГРСИ
  (`rules.modification_outside_type`); миграция 0163; раздел 220.
- Новая версия при открытой вкладке (17.12.2026): номер сборки `__BUILD_ID__` + `version.json`, сверка в
  `nav/updatePulse.ts` → «Вышла новая версия · Обновить»; `index.html` с `no-cache` (`install.sh nginx_index_no_cache`
  правит действующий сайт при обновлении); раздел 215.
- Замечания Акулова 17.12.2026: запись ГИСП — своего корпуса Энергомеры и своей организации (`registry_polling` v8:
  `_corpus_ok`, `_match_specificity`), тип СИ по виду букв (`si_type_linking._prefer_visual`), коды класса точности/
  напряжения из описания типа (`characteristic_values.designation_code_table`), титул руководства
  (`manual_documents.title_page_problem`), запись «серия + корпус» (`product_family`, `FamilyDrawer.tsx`), фильтр и
  конкуренты по ПП 719 (`registry_records_service.pp719_ok`, `product_relevance.pp719_competitors`); миграция 0168; раздел 227.
- Вкладка «Требования» (17.12.2026) — очередь нераспознанного: у всех «нет данных» или без параметра и без ответа у
  большинства (`tender-detail/unresolved.ts` = `requirement_triage_service.unresolved_count`); решения «параметр» /
  «соответствуют все» / «не о приборе» (`requirement_triage_service.decide`, таблица `requirement_triage`, миграция 0169)
  применяются к похожим требованиям при извлечении (`Learned`); полный перечень — «Ещё → Все требования»; раздел 228.
- ПП 719 по выписке ГИСП (18.12.2026): годная запись производителя на прибор типа закупки даёт «соответствует» и без
  модели в каталоге (`gisp_extract`: чья строка — марка в наименовании, иначе организация; тип — по наименованию или
  моделям каталога через `registry_polling.row_matches`), «✓в» в сводке допусков; параметр 35 — только при реестре,
  названном по `detect_registries`; раздел 229.
- Каталог из выписки ГИСП (18.12.2026): годная запись производителя справочника без модели — база «требует проверки»
  (`gisp_catalog.sync` при опросе ГИСП до раскладки, `data_source = "gisp"`, свёртка «-2»/«(5-100)»/полного обозначения),
  обход сайта забирает базу (`adopt_for_site`), новых производителей не заводит; «Нет в ПП 719» в каталоге; раздел 230.
- Вопросы Bitrix24 по сделке 2092 (19.12.2026): наблюдение ждёт итогов после «завершена» у закупок ЕИС
  (`tender_monitor_service.awaiting_results`, до 60 дней), договор без поставщика хранится (`tender_winners.contract_*`,
  победитель — из протокола, `winner_source`) и уходит событием `CONTRACT_CONCLUDED`; `source_updated_at` строк
  согласован с принятыми пакетами (`bitrix_ai_service.stamp_rows`), частичный приём разбирается (`partial_acceptance`,
  повтор при `ITEM_SOURCE_CONFLICT`), `full_snapshot` — только при полном комплекте (`snapshot_blockers`),
  `lot_number_source`; история заказчика и жалобы 44-ФЗ — из открытых данных (`GosplanAdapter.customer_history`/
  `complaints`, ответ с `complete`/`incomplete_reasons`); раздел 231.
- Лоты одной процедуры (Тендерплан: свой `_id`, общий номер) — `tenders.lot_no` (`_renumber_lots`), номер «RAD… (N)» — `Tender.display_number`, «Все» не склеивает лоты; раздел 186.
- Отчёт по пользователю в PDF — `GET /users/{id}/report.pdf?date_from=&date_to=` (без дат — все действия за всё время), `user_report_pdf` (reportlab, шрифт Inter в `app/assets/fonts`), окно периода `components/users/UserReportDialog.tsx`; разделы 185, 187.
- Заглушки загрузки — Skeleton BoardUI (`components/board/Skeleton.tsx`), страницы — `lazy` в `App.tsx`; ночная уборка
  `background_jobs` и `user_actions` — `log_service.purge_old_entries`; раздел 182.
- Активность пользователей (лента действий, сетка за год, ИИ по областям, тепловая карта, «Последний заход») —
  таблица `user_actions` (пишет `AuditLogMiddleware` по `user_activity_rules`), `user_activity_service`,
  фронт `pages/UserDetail.tsx`, `components/users/`, `board/ContributionsCard`/`HeatmapCard`; раздел 181.
- Ответ модели в массиве из одного объекта (`[{…}]`, Qwen 3.8) разворачивается `routerai_client._coerce_shape`; закупка,
  по которой ИИ-отбор не получил ответа, уходит в конец очереди (`tenders.ai_relevance_failed_at`, `RETRY_AFTER`) —
  иначе пачка останавливалась на ней же (затор с 12.12.2026); раздел 221.
- Расход ИИ (17.12.2026, раздел 225): память ответов матрицы по отпечатку входа (`compliance_verdict_cache`, таблица
  `compliance_verdict_cache`, 30 дней), позиции в слепке отслеживания — по составу без номера/лота, событие позиций
  не ставит повторный разбор; пауза разбора протоколов после неудачи (`payload["failed"]`); расход вне задач — к
  закупке через `ai_context.about_tender`. Анализ и предложения (RAG и др.) — `oracle-t/AI_OPTIMIZATION.md`.
- Учёт токенов ИИ — `ai_usage_service` (пишут клиенты моделей), окно контекста моделей —
  `ai_provider_service.get_model_limits`/`input_budget_chars`; см. раздел 52 ARCHITECTURE.md.
- Центр уведомлений в шапке — `GET /activity` (`activity_service`, задания планировщика —
  `core/activity.py`), фронт `components/nav/NotificationCenter.tsx`; раздел 58 ARCHITECTURE.md.
- Оценка вердиктов матрицы специалистом — `compliance_review_service` (исправление перекрывает
  вердикт и уходит прецедентом в запросы по похожим требованиям); раздел 70 ARCHITECTURE.md.
  Несогласия с заключением ИИ — прецеденты для похожих закупок
  (`ai_conclusion_service.precedents_block`); раздел 71.
- Интеграции МИРТЕК в ПО верхнего уровня (данные специалиста, черновик/«Сохранить», сканы) —
  `software_integration_service`/`software_integration_scan`, фронт
  `components/catalog/SoftwareIntegrationsSection.tsx`; раздел 82 ARCHITECTURE.md.
- Отслеживание изменений по закупкам и «Журнал событий» Bitrix24 — `tender_monitor_service`
  (слепок/сравнение, задание планировщика раз в 30 минут) и `tender_event_service` (пакет `events`);
  раздел 84 ARCHITECTURE.md; выгруженные в Bitrix24 закупки встают под наблюдение сами, пометка «Информация неактуальная» у разбора, зелёные точки, письмо — раздел 100; условия поставки и документы процедуры для Bitrix24 —
  `delivery_terms_service`, раздел 85; условия договора и обеспечения (оплата, санкции, гарантия,
  обеспечение, комиссия) — `contract_conditions_service`, раздел 95; итоги из протоколов (участники,
  цены, победитель, наш результат по ИНН, `RESULT_CHANGED`) — `protocol_results_service`, раздел 96; сопоставление перечня Bitrix с кодом — `oracle-t/BITRIX_AI_GAP.md`.
  Виды требований к участнику в пакете (`qualification`/`evaluation_criterion`/`participation_condition`/
  `participation_info`, обязательность/критичность/этап) — `qualification_service.classify_term`; «или аналог» =
  эквивалент допущен (`tz_reference.EQUIVALENT_ALLOWED_RE`); раздел 152.
- Ошибки обращений к ИИ — `ai_log_service.log_ai_event` (компонент журнала `ai_models`, файл
  `logs/ai.log`, вкладка «Логирование → Ошибки ИИ»); см. раздел 56 ARCHITECTURE.md.
- Рынок ПУ по поверкам ФГИС «Аршин» («Аналитика → Рынок ПУ», ТЗ `ARSHIN_ANALYTICS.md`) —
  `meter_market_loader` (слепок/изменения, CLI `catchup`), `meter_market_import` (справочник
  из Excel), `meter_market_report`, `meter_market_dictionary`; фронт `components/meter-market/`;
  раздел 79 ARCHITECTURE.md. Детализация любого числа отчёта (учтено/исключено с причинами,
  Excel, сравнение, допуск 2 %) — `meter_market_explain` + `ExplainPanel.tsx`; статусы ПП 890 —
  yes/no/nodata с причиной (`smart_verdict`); раздел 92. Неразмеченные написания типа, у которого все исполнения в РПП с одинаковыми баллами,
  идут в локализацию по общей записи (`_inherited_type_records`); раздел 97. Написания, не подошедшие под шаблоны, размечает ИИ по структуре условного обозначения
  из описания типа (`meter_market_markup`, `mapped_by = 'ai'`, после ночной загрузки); раздел 103. Расшифровка кодов аналитика по РЭ (`meter_market_types.code_notes`) главнее описания; `--recheck`/«Расшифровать заново» переносит написания из сведённых строк («G4/G3»); раздел 108. Правила аналитика по ПРОМЭНЕРГО/МИРТЕК/«Умному учёту» (i-prom, газ, буква U, ПП 890) — `meter_market_rules`, раздел 114; ПП 890 у МИРТЕК — только три базовые строки, привязка с карточкой модификации и «Переразметить» — раздел 119; у МИРТЕК ПП 890 решает протокол Pn в написании (`variants.smart_890`) — раздел 120; ответы аналитика по МИРТЕК (чужие приборы, опечатки, правило P/D) — раздел 121; P и D нужны оба, детализация «Локализации» по написаниям (`localization_ledger(by_variant=True)`) — раздел 123. Интерфейс — по коду в написании по таблице кодов типа (`meter_market_types.interface_codes`, `meter_market_interface`, `report.INTERFACE_SQL`), без кода — «н/д», спорные — вкладка «На согласование»; раздел 122. ПП 890 у МИРТЕК — нужны и Pn, и D, отклоняем только явные (полное обозначение), пропуск D у локализованного с большим числом поверок — ошибка поверителя; без корпуса — тоже неполное, «соответствует»; поверки под чужим ГРСИ (любой производитель) переносятся под тип из обозначения (`rules.apply_foreign_types`: МИРТЕК — `code_decoder.named_type`, остальные — `model_target` по «Обозначению» типов); раздел 155. Замечания 07.12 (своя запись ГИСП главнее общей, оборванное обозначение — «да», ФОБОС «mod», единый вид интерфейса `canonical_interface`, окно правки ПП 890/интерфейса `ValueEditDialog` с выбором «обозначение/модификация», проверка «Расшифровки кодов» `code_preview`) — раздел 157. Проверка данных производителя до аналитика
  (только чтение, находки с весом в поверках и «что делать») — `meter_market_audit` (CLI, `--dump`/`--json`); раздел 158. Интерфейс по коду главнее модификации только у
  проверенного справочника (`codes_confirmed` или таблица `interface_codes`), иначе расхождение — на согласование
  (`interface.guard_against_modification`); буквенные слова обозначения типа — название модели, не коды (`model_names`). ПП 890 МИРТЕК: в РПП без P/D — «да»,
  P без D и >100 поверок с 2023 — «да» (`protocol_verdict(recent=…)`); раздел 159. Журнал правок аналитика с причинами
  (`meter_market_edits`, таблица `meter_market_edits`): эндпоинт снимает слепок до/после, правка заполненного значения без
  причины — 422, фронт `withReason` (`reasonPrompt.ts`) спрашивает и повторяет; `lessons_block` — в запросы ИИ-разметки; раздел 160. Предпросмотр исправлений автозаполнения (ИИ-разметка, «Расшифровать заново», «Пересвести»: песочница →
  предложения `meter_market_proposals`, данные пользователя — истина: совпало → `agreed`, расходится → `superseded` молча;
  ночью пустое заполняется сразу) — `meter_market_proposals`, фронт `ProposalPreview.tsx`/`previewStore.ts`; раздел 161. Автоматика трогает только данные, которых пользователь не касался
  (Excel без происхождения, принятое/подтверждённое по журналу правок) — `meter_market_ownership`, раздел 165; опечатки
  поверителя в кодах («LM1», «G1», «SPDS'») — запасное чтение `code_decoder._read_typo`, раздел 164; очередь «Расхождения»
  (одно обозначение — разные значения в отчёте) — `meter_market_twins`, фронт `TwinsQueue.tsx`, раздел 166. Полные обозначения
  вместо модификаций («…-230-5-100A-…»: ФГИС, ранний ИИ) — `meter_market_naming` (одно правило имени, не образец/цель/шаблон,
  уборка через предпросмотр); полный опрос не раскалывает модификации — интерфейс у написания, другое исполнение —
  «<модификация> (шкафное)»; ночью модификации сами не заводятся; раздел 172. Записи ИИ «ради канала связи» («SP31 RF ZigBee») — мусор (`naming.interface_split_ids`,
  `junk_ids`), промпт: интерфейс — у написания; раздел 173. Окно предпросмотра — таблица BoardUI, красное/зелёное, тип + (i), меню «⋯»
  (`board/Menu.tsx` `RowMenu`); раздел 174.
- Справочник «Расшифровка кодов» (`meter_market_code_entries`) — источник интерфейса, исполнения и типа ПУ написаний в отчёте и
  колонки «Расшифровка обозначения» детализации/Excel: разбор написания — `meter_market_code_decoder`,
  сведение с таблицей аналитика — `meter_market_interface.decode_with_codebook`; разделы 144–145.
- Раздел «Завершённые» (`marked=finished`): победители закончившихся закупок — `tender_winner_service`
  (договор в реестре ЕИС, иначе итоговый протокол; таблица `tender_winners`, задание планировщика раз в
  час), поле `winner` в списке, `WinnerMark`, блок «Итог закупки» в «Основном»; раздел 148.
- ИНН заказчика: площадка/карточка ЕИС (`customer_identity_service`), у 44-ФЗ — rusprofile по
  наименованию + индекс/регион (`customer_inn_lookup_service`, таблица `customer_inn_lookups`);
  ручное наблюдение проверяется раз в 6 часов, закрытие закупки его останавливает; раздел 143.
- НМЦК с НДС и без НДС из документации — `price_vat_service` (кодом, без ИИ; `tenders.price_vat`,
  блок в «Обзоре», колонки Excel; заполнение старых — `python -m app.services.price_vat_service`);
  раздел 106 ARCHITECTURE.md.
- Обновление из интерфейса («Система → Обновление», только админ) — `system_update_service`
  (проверка через `update.sh --check` + git; установка — файл-запрос `.update-request` →
  юнит `oracle-t-update-web.path` → `update.sh --web` от root), фронт `pages/SystemUpdate.tsx`;
  раздел 91 ARCHITECTURE.md.
- `seed/snapshot.py` — наполнение базы «из коробки» (`python -m app.seed.snapshot prepare`).
- `tests/` — pytest, ~77 файлов, против реальной БД `oraclet_test`.

### Frontend (`oracle-t/frontend/src`)
- `pages/` — `Tenders.tsx` (главная: заголовок в шапке, поиск, воронка, виды списка; фильтры — боковая панель
  `components/tenders/TenderFiltersDrawer.tsx` + модель `filtersModel.ts`, раздел 178),
  `TenderFull`, `Analytics`, `Catalog`, `Company`, `Apps` («Приложения»: внешние сервисы, новая
  интеграция — запись в `components/apps/appsCatalog.tsx`), `AiSettings` («Модели ИИ»), `Settings`, `Users`, `Logs`,
  `Home` («Что нового?»), `Changelog`.
- `components/` — `ProfilePicker`, `RelevanceProfilesModal` (+ `ProfilesManager`, редактор
  профиля с предпросмотром), `SelectionFunnelBar`, `SelectionGuide`, `TenderDetailPanel`, …
- `api/` — клиент (`api.get/post/put/delete`, `ApiError`) и `types.ts`.
- `content/changelog.ts` — **журнал изменений: при каждой правке, видимой пользователю, добавлять
  запись сверху** (`new` / `improved` / `fixed`, дата ISO). `content/homeSlides.ts` — плитки
  «Что нового?» для крупных нововведений.
- Дизайн-система — скилл `oracle-t-design` (стиль Apple, Inter, монохром + один акцент).
- `components/board/` — компоненты BoardUI (MIT), перенесённые под React 18/TW3: Button, Modal, Drawer, Tabs,
  Segmented, Chip, Card/StatCard/Banner, SearchField, Field (Input/Select/Checkbox/InfoTip), Table (+Pagination,
  SelectionBar), Feedback (`toast`, `confirmAction`); на них — весь раздел «Аналитика» (разделы 162–163):
  таблица для выбора, правка — в боковой панели. Окно поверх `Drawer` — только `board/Modal` (react-aria держит фокус).
  Checkbox, Select, Segmented, SearchField, Breadcrumbs, Pagination, toast, DateRangePicker — тонкие обёртки над
  исходниками BoardUI в `src/boardui/` (дословно, импорты `@/…`; правки — `src/boardui/PORTING.md`); их тема
  Tailwind 4 переводится в Tailwind 3 в `frontend/boardui.tailwind.js`, русский текст — `board/BoardCopy.tsx`; раздел 179.

## Отбор тендеров (частый источник багов)

Слои: **Собрано → Профили → Модель (ИИ) → Фильтры = в списке** (воронка над списком).

- **Профили отбора** (`relevance_profiles`): общие (`is_default`, правит админ, 9 штук — бывшие
  группы `search_keyword_groups`) и личные (`owner_id`). Поля: `keywords`, `exclusion_keywords`,
  `okpd2_codes`, `match_mode` (any/all по словам), `okpd2_mode` (`narrow` — нужны и слова, и код;
  `either` — достаточно одного), `source_keys` (пусто = все площадки), `is_active`.
- `okpd2_mode='narrow'` (по умолчанию у новых профилей): известный код ОКПД2 обязан совпасть, а у закупки
  **без кода решают слова** (с 08.12.2026, раздел 167; раньше такие отбрасывались — код есть почти только у ЕИС
  и Госплана). Профиль из одних кодов без слов закупку без кода не берёт. Тест
  `test_keywords_and_okpd2_narrow_each_other`.
- Профиль сужает только закупки своих площадок; несколько профилей на площадке — «любой»
  (объединение) или «все» (`_profiles_condition`).
- Фронт: `filters.relevanceProfileIds === null` → «общие по умолчанию»
  (`relevance_profile_default=true`); массив → явный выбор (`relevance_profile=<id>`…).
  Выбор личного профиля поверх умолчания **заменяет** общие (`applyProfileSelection` в
  `Tenders.tsx`, фикс 08.10.2026) — раньше дописывался к ним и в режиме «любой» ничего не сужал.
- Фразы сбора («что спрашиваем у площадок») — отдельная таблица `collection_terms`, к отбору
  отношения не имеют.
- «Релевантен» как решение человека — `tenders.relevance_status`; не путать с
  `passed_relevance_filter` (профили) и `ai_relevant` (модель).

## Запуск и проверки

```bash
cd oracle-t && ./run.sh                 # http://localhost:5173, API http://localhost:8000/health
```
- БД: Postgres 15 из Homebrew (`/opt/homebrew/opt/postgresql@15/bin/psql`), база/пользователь/
  пароль `oraclet`. Быстрая проверка данных: `PGPASSWORD=oraclet psql -h localhost -U oraclet oraclet`.
- Тесты бэкенда: `cd oracle-t/backend && POSTGRES_HOST=localhost .venv/bin/pytest -q`
  (нужна база `oraclet_test`).
- Фронт: `cd oracle-t/frontend && npm run build` (tsc + vite), `npm run lint`.
- На этой машине `backend/.venv` и `frontend/node_modules` могут отсутствовать — тогда их
  создаёт `run.sh` (venv на python3.11, `npm install`). Без них ни pytest, ни tsc не запустить.
- Docker в системе не установлен; стенд — только через `run.sh`.
- Админ: логин/пароль в `oracle-t/.env` (`BOOTSTRAP_ADMIN_*`), сброс — `backend/reset_admin.py`.

## Соглашения

- Комментарии и докстринги — по-русски, объясняют «почему» (часто с датой и ссылкой на раздел ТЗ
  или замечание тестировщика). Сохранять этот стиль и плотность.
- Новая колонка/таблица — только через новую миграцию Alembic со следующим номером.
- Важные решения дописываются новым разделом в `oracle-t/ARCHITECTURE.md`.
- Ошибки пользователю — понятным текстом (`HTTPException(detail="…")`), не пустой выдачей.
