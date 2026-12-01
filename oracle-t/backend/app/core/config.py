from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "local"
    log_level: str = "INFO"
    log_dir: str = "logs"

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "oraclet"
    postgres_user: str = "oraclet"
    postgres_password: str = "oraclet"

    jwt_secret_key: str = "insecure-dev-secret-change-me"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 480

    bootstrap_admin_username: str = "admin"
    bootstrap_admin_password: str = "admin"
    bootstrap_admin_full_name: str = "Администратор системы"

    # --- Сбор тендеров: планировщик и повторные попытки (раздел 5.1, 6.2, 9 Этап 2 ТЗ) ---
    scheduler_enabled: bool = True
    # Продолжать ли после перезапуска сервера фоновые задачи, оборванные им (разбор
    # закупки, пересчёт оценки). В тестах выключено: иначе каждый подъём приложения
    # доигрывал бы задачи, оставленные другими тестами, настоящими обращениями к модели.
    jobs_resume_interrupted: bool = True
    # Сколько разборов ИИ идёт одновременно на весь сервер (29.09.2026). У каждого
    # пользователя — не больше одного, остальные его разборы ждут своей очереди.
    jobs_max_parallel: int = 2
    # Время двух плановых опросов площадок, формат "HH:MM", по Москве (`app/core/scheduler.py`
    # ставит все cron-триггеры в Europe/Moscow). 06:00 и 20:00 — решение заказчика
    # 13.10.2026: к началу рабочего дня и после его конца собраны закупки, опубликованные
    # за ночь и за день. Имена настроек («утро»/«обед», раздел 4.1 ТЗ) оставлены прежними —
    # они уже записаны в .env на серверах.
    scheduler_morning_time: str = "06:00"
    scheduler_afternoon_time: str = "20:00"
    http_retry_attempts: int = 3
    http_retry_backoff_base: float = 2.0
    # Резервные адреса хостов с ненадёжным DNS, `host=ip1,ip2;host2=ip3` — применяются,
    # только когда обычное разрешение имени упало (см. `app/core/dns_fallback.py`).
    # gost.ru 28.09.2026 отвечал SERVFAIL и публичным резолверам, ФГИС по адресу работал.
    dns_fallback_hosts: str = "fgis.gost.ru=212.164.138.14,212.164.138.19"

    # --- Пополнение справочника продукции из внешних источников (раздел 5.3 ТЗ) ---
    # ФГИС опрашивается не как тендерная площадка «всё подряд», а двумя триггерами:
    # ревалидация сохранённых карточек по расписанию (эти настройки) и запрос по событию из
    # модуля сопоставления, который идёт вне расписания — см.
    # `app/services/catalog_queue_service.py`.
    fgis_revalidation_enabled: bool = True
    # Раз в сутки: «Описание типа» переиздаётся приказами Росстандарта, это событие месяцев,
    # а не часов, и чаще ходить в нестабильный сервис ФГИС незачем.
    fgis_revalidation_time: str = "04:00"
    # Сколько карточек ставить в очередь за один плановый прогон. Каждый запрос к ФГИС —
    # до 45 секунд (см. таймауты в адаптере), и весь справочник за одну ночь не обойти.
    fgis_revalidation_batch: int = 100

    # Каталоги на сайтах производителей (свой и конкурентов) меняются редко —
    # еженедельного обхода достаточно. `weekday` в формате cron: 0 — понедельник.
    catalog_sites_sync_enabled: bool = True
    catalog_sites_sync_weekday: int = 0
    catalog_sites_sync_time: str = "05:00"

    # Еженедельная сверка документов по СИ и руководств с источниками (правка по итогам
    # показа 15.09.2026): актуальные даты документов и отчёт на почту об изменениях.
    # На следующий день после обхода каталогов — к этому моменту свежие ссылки уже в
    # справочнике, а сам обход (с паузами robots.txt) точно закончился.
    document_registry_check_enabled: bool = True
    document_registry_check_weekday: int = 1
    document_registry_check_time: str = "06:00"

    # Еженедельное обучение справочника по Аршину и документации (замечание заказчика
    # 15.09.2026): исполнения из карточек типов, разбор «Описаний типа», поиск руководств
    # на официальных сайтах через Яндекс, разбор найденного. Через несколько часов после
    # обхода каталогов: тогда исполнения, которых на сайте нет, видны на фоне уже
    # обновлённого каталога, а не заводятся впустую.
    catalog_learning_enabled: bool = True
    catalog_learning_weekday: int = 0
    catalog_learning_time: str = "08:00"

    # Еженедельное чтение списков поддерживаемого оборудования ПО верхнего уровня
    # (Пирамида, Энергосфера и др., замечание тестировщика 16.09.2026). После обхода
    # каталогов и обучения справочника: связь записей списков с моделями строится по
    # уже обновлённому каталогу.
    # Дозаполнение ОКПД2, региона и типа конкурса после каждого опроса (замечание
    # тестировщика 16.09.2026): карточки открытых релевантных закупок с сайта ЕИС —
    # порцией, с паузой между запросами.
    tender_gaps_fill_enabled: bool = True
    tender_gaps_fetch_limit: int = 100
    # ИНН заказчика с rusprofile.ru, если ни площадка, ни карточка ЕИС его не дали (44-ФЗ, раздел
    # 143): после дозаполнения карточек — не больше стольких запросов к сайту за проход.
    customer_inn_lookup_enabled: bool = True
    customer_inn_lookup_limit: int = 40
    # Раздел «Завершённые» (раздел 148): победители завершённых закупок из реестра договоров
    # ЕИС — раз в полчаса, не больше стольких закупок за проход (2–3 страницы ЕИС на закупку).
    tender_winners_enabled: bool = True
    tender_winners_limit: int = 60

    # Новая документация у закупки под наблюдением (раздел 118): повторный полный разбор и полная
    # выгрузка в Bitrix24. Расходует токены ИИ, поэтому отключается `MONITOR_AUTO_REANALYZE=false`.
    monitor_auto_reanalyze: bool = True

    upper_software_sync_enabled: bool = True
    upper_software_sync_weekday: int = 0
    upper_software_sync_time: str = "10:00"

    # Сверка каталога с реестрами допуска — ГИСП (ПП 719) и перечнем ПАО «Россети»
    # (замечание 13.10.2026): раз в неделю. Ночью (замечание 28.10.2026): днём ГИСП
    # отвечает минутами, вечером и ночью — нормально.
    registry_poll_enabled: bool = True
    registry_poll_weekday: int = 0
    registry_poll_time: str = "02:30"

    # Поверки ФГИС «Аршин» для отчёта «Рынок ПУ» (раздел 79 ARCHITECTURE.md): изменения
    # публикуются около 01:00 МСК (поле `nextUpdate` манифеста), догружаем в 01:15.
    meter_market_enabled: bool = True
    meter_market_time: str = "01:15"

    # Ежесуточное автозаполнение каталога (замечание заказчика 28.09.2026): сквозной опрос
    # всех источников по каждому производителю — ФГИС, сайт, Аршин, руководства — и списки
    # ПО верхнего уровня в конце, см. `app/services/catalog_autofill.py`. Ночью: проход по
    # всем производителям занимает часы. Включённое автозаполнение заменяет еженедельные
    # обход сайтов, обучение и чтение списков ПО — те же шаги шли бы дважды.
    # Несколько запусков — через запятую. С 13.10.2026 — вместе с опросом площадок, в 06:00 и
    # 20:00 (решение заказчика: сайты производителей опрашиваются тем же расписанием).
    # Второй запуск, пока идёт первый, к нему присоединяется, а не ставит дубли
    # (`catalog_autofill.enqueue_all`).
    catalog_autofill_enabled: bool = True
    catalog_autofill_time: str = "06:00,20:00"

    # Актуализация сразу после запуска (28.09.2026): опрос каталога и «Моя компания» из
    # rusprofile в фоне, см. `app/services/startup_refresh.py`. Не чаще, чем раз в столько
    # часов — `--reload` и обновления перезапускают backend куда чаще.
    startup_refresh_enabled: bool = True
    startup_refresh_min_interval_hours: int = 12

    # --- Документы тендеров (раздел 5.2, 6.2 ТЗ) ---
    storage_dir: str = "storage"
    # OCR-fallback для сканов PDF без текстового слоя (раздел 5.2 ТЗ). Языки — коды tesseract,
    # через "+"; тендерная документация встречается и на русском, и изредка с англ. вставками.
    ocr_enabled: bool = True
    ocr_languages: str = "rus+eng"
    ocr_resolution: int = 300

    # --- Почтовые уведомления (раздел 5.8 ТЗ) ---
    # Это только первичная настройка ящика: значения переносятся в БД при первом запуске
    # (`notification_service.bootstrap_from_env`), дальше единственный источник правды —
    # таблица `notification_settings` и раздел «Уведомления» в `/settings`. Иначе правка
    # адресатов из интерфейса откатывалась бы при каждом перезапуске.
    # Ящик-отправитель, в отличие от ключа Yandex AI Studio, задаётся здесь: он один на
    # установку, заводится админом почтового домена вместе с сервером и не должен теряться
    # при пересоздании базы.
    notify_enabled: bool = True
    notify_smtp_host: str = ""
    notify_smtp_port: int = 465
    # "ssl" (465), "starttls" (587) или "none" — см. модель NotificationSettings.
    notify_smtp_security: str = "ssl"
    notify_smtp_username: str = ""
    notify_smtp_password: str = ""
    notify_from_address: str = ""
    notify_recipients: str = ""
    notify_admin_recipients: str = ""

    # --- Обновление из интерфейса (09.11.2026, раздел 91 ARCHITECTURE.md) ---
    # Корень установки (где лежат update.sh и .git). Пусто — вычисляется от расположения
    # кода (oracle-t/backend/app/... → четыре уровня вверх); задавать нужно, только если
    # backend запущен из другого каталога. Ветка — та же, что у update.sh (UPDATE_BRANCH).
    update_root_dir: str = ""
    update_branch: str = "main"

    # --- Стоимость YandexGPT (12.11.2026, раздел 104 ARCHITECTURE.md) ---
    # SDK Yandex AI Studio, в отличие от шлюза RouterAI, цену в ответе не возвращает, и в
    # «Детализации ИИ» колонка «Стоимость» у Yandex была пустой — а это 87% всех токенов.
    # Тариф сверен со счётом Yandex Cloud 12.11.2026: 30.10 — 75,5 млн токенов на ~90 тыс. ₽,
    # 06.11 — 10,9 млн на ~13 тыс. ₽, то есть 1,20 ₽ за 1000 токенов (YandexGPT Pro, синхронный
    # режим, запрос + ответ). По 30.10 включительно расход покрыт скидкой (на графике счёта
    # штриховка), платные дни — с 31.10. Меняется в .env (YANDEX_PRICE_RUB_PER_1K).
    yandex_price_rub_per_1k: float = 1.20
    yandex_paid_since: str = "2026-10-31"


    @property
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg2://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
