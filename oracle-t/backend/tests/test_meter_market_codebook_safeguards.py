"""Общие защиты разбора «Расшифровки кодов» для всех производителей (14.12.2026, раздел 191).

Замечания по НАРТИС-Р1 (лишние интерфейсы, раздел 189) и Энергомере (запись аналитика не доходит до «Приборов»,
раздел 190) проверкой базы нашлись и у других: Матрица, Меркурий, CE307, РОТЕК. Здесь — те же классы ошибок на
их реальных записях справочника."""

from __future__ import annotations

from app.services import meter_market_code_decoder as decoder
from app.services import meter_market_interface as iface

MATRICA = [
    ("1", "Версия системы — 1-я; количество фаз — однофазный"),
    ("2", "Метрологическая часть: базовый ток 5 А, максимальный 100 А"),
    ("A", "Тип корпуса — «классический основной», IP51; в типе ЖКИ — ЖК-дисплей с русским обозначением единиц величин"),
    ("F", "Радиоканал / радиомодем (ZigBee, LoRa, NB-IoT, WiFi, 433 МГц, 868 МГц и др.) — встроенный или дополнительный модуль"),
    ("G", "Встроенный GSM/GPRS-модем; в дополнительных коммуникационных модулях — GSM/GPRS-модем"),
    ("L", "Наличие PLC-модема"),
    ("M", "Встроенный интерфейс проводной M-Bus"),
    ("R", "Наличие реле — основное реле"),
    ("Rs", "Встроенный интерфейс RS485"),
]
MERCURY = [
    ("150", "Серия счётчика (однофазный)"),
    ("-02", "Код тока/напряжения/класса: 5/100 А; 230 В; постоянная 250/16000; класс 1/2"),
    ("2", "Двунаправленный учёт (при отсутствии цифры — однонаправленный)"),
    ("D", "Функциональные возможности — протокол СПОДЭС/DLMS"),
    ("O", "Функциональные возможности — встроенное силовое реле отключения нагрузки"),
    ("H", "Наличие измерительного элемента в цепи нейтрали"),
    ("Gn", "Интерфейс — радиоинтерфейс мобильной связи; n — стандарт/технология (1–9)"),
    ("Fn", "Радиоинтерфейс RF; n — стандарт/технология беспроводной связи (01–99)"),
    ("Ln", "Интерфейс — PLC-модем; n — стандарт/технология PLC-связи (1–9)"),
    ("R", "Интерфейс RS485 (встроенный или сменный модуль)"),
]


def _decide(raw, entries, notation, mod=None, *, own=frozenset(), confirmed=False):
    book = decoder.codebook(entries, notation)
    return iface.decide(raw, book, iface.CodeTable(), mod, confirmed=confirmed, own_codes=own)


def test_examples_in_brackets_are_not_device_channels():
    book = decoder.codebook(MATRICA, "AD11A")
    f = next(c for c in book.codes if c.code == "F")
    assert f.channels == ("RF",)  # было NB-IoT, LoRaWAN, ZigBee, Wi-Fi
    cellular = decoder.codebook([("G", "Радиоканал сотовой связи (GSM, GPRS, UMTS, CDMA, LTE и т. д.)")]).codes[0]
    assert cellular.channels == ("GSM",)
    # перечень без «и др.» — каналы прибора, как раньше
    both = decoder.codebook([("253RAE", "Трансформаторное включение: оптопорт, RS-485, Ethernet, RF, внешняя антенна")]).codes[0]
    assert set(both.channels) == {"RS", "Ethernet", "RF"}


def test_interface_codes_after_first_series_are_not_dropped_silently():
    # «M1» (версия) читается как M-Bus, «FLRs» — настоящий интерфейс: раньше молча «M-Bus»
    verdict = _decide("AD11A.M1.1-FLRs-R", MATRICA, "AD11A", confirmed=True)
    assert verdict.label is None and "Rs (RS)" in verdict.review and verdict.decision.suggested == "RS, M-Bus, RF, PLC"
    # аналитик поправила справочник: «M1» — версия, а не M-Bus → решает «FLRs», без согласования
    fixed = _decide("AD11A.M1.1-FLRs-R", [*MATRICA, ("M1", "Версия исполнения")], "AD11A", confirmed=True)
    assert (fixed.label, fixed.review) == ("RS, RF, PLC", None)
    # или подтвердила сами коды (свои записи учитываются и вне первой серии)
    own = _decide("AD11A.M1.1-FLRs-R", MATRICA, "AD11A", own=frozenset({"F", "L", "RS"}), confirmed=True)
    assert (own.label, own.review) == ("RS, M-Bus, RF, PLC", None)


def test_digit_codes_and_table_codes_are_not_strays():
    # «17» у СЭБ — номер исполнения в хвосте, не буквы интерфейса
    book = decoder.codebook([("04Т", "Интерфейс — RS-485"), ("17", "Встраиваемый модуль: модем PLC")], "СЭБ-1ТМ.04Т")
    assert not any(h.stray for h in decoder.interface_hits("СЭБ-1ТМ.04Т.00.00.17", book))
    # код, который знает таблица кодов типа, решает таблица (как раньше)
    mirtek = decoder.codebook([("RS485", "Интерфейс RS-485"), ("MOD/n", "mod"), ("Pn", "Протокол"), ("G/5", "NB-IoT")])
    table = iface.parse_table("G/n = GSM")
    d = iface.decode_with_codebook("X-RS485-MOD-P2-BZ + МС-G/5", mirtek, table)
    assert d.review is None


def test_number_meaning_technology_goes_to_review_and_exact_code_wins():
    verdict = _decide("Меркурий 150 2-02 DOHG4", MERCURY, "Меркурий 150", "GSM")
    assert verdict.label is None and "зависит от номера" in verdict.review
    # аналитик вносит точный код — он главнее «Gn» и в склеенной группе
    exact = _decide("Меркурий 150 2-02 DOHG4", [*MERCURY, ("G4", "GSM")], "Меркурий 150", "GSM", own=frozenset({"G4"}))
    assert (exact.label, exact.review) == ("GSM", None)
    nb = _decide("Меркурий 150 2-02 DOHG7", [*MERCURY, ("G7", "NB-IoT")], "Меркурий 150", "NB-IoT", own=frozenset({"G7"}))
    assert (nb.label, nb.review) == ("NB-IoT", None)
    # PLC-стандарт не меняет канал — PLC
    plc = decoder.codebook(MERCURY).codes
    assert next(c for c in plc if c.code == "Ln").channels == ("PLC",)


def test_exact_code_beats_family_inside_glued_group():
    book = decoder.codebook([("B1", "Вид крепления — для установки на щиток и на DIN-рейку"), ("Bn", "Модуль связи — Bluetooth"),
                             ("D", "Класс точности"), ("4", "Источник питания"), ("N", "Измерение тока нейтрали — нет")])
    assert [c.code for c in decoder.groups("B1D4N", book)[0].codes] == ["B1", "D", "4", "N"]


def test_whole_model_word_is_a_name():
    entries = [("C", "Интерфейс — картоприёмник"), ("E", "Интерфейс — RS-232"), ("A", "Интерфейс — RS-485"),
               ("R2", "Интерфейс — радиоинтерфейс с внешней антенной"), ("O", "Интерфейс — оптический порт"),
               ("R34", "Корпус для установки на рейку"), ("3", "Ток"), ("0", "Класс"), ("7", "Класс")]
    book = decoder.codebook(entries, "СЕ307")
    for raw in ("CE307 R34.543.OAR2", "СЕ 307 R34.543.OAR2", "CE307R34 OAR2"):
        hits = decoder.interface_hits(raw, book)
        assert [h.token for h in hits] == ["A", "R2"], raw  # было «E» (RS-232) из названия
    assert decoder.model_names("AD13S, AD13A") == frozenset()


# ── 15.12.2026, раздел 192: CE210 «+см.м2GS04», коды с «x», «SPDS», «0PR1» ──────────────────────────────────────

CE210 = [
    ("10", "Номер модели (СЕ210, СЕ310)"),
    ("2", "Количество фаз (после «СЕ») — однофазный счётчик"),
    ("4", "Класс точности — 0,2S/0,5"),
    ("6", "Класс точности — 0,5S/1,0; код тока — 5(100) А"),
    ("7", "Класс точности 1,0/1,0"),
    ("A", "Интерфейс — RS485"),
    ("Bx", "Интерфейс — Bluetooth (BLE); x — антенна: нет символа — встроенная, 1 — внешняя, 2 — встроенная и внешняя"),
    ("C", "Интерфейс — картоприёмник"),
    ("C10", "Корпус однофазного счётчика для сплит-счётчиков"),
    ("D", "Дополнительная функция — отсутствие в комплекте выносного дисплея для СПЛИТ-исполнений"),
    ("E", "Интерфейс — Ethernet"),
    ("Lx", "Интерфейс — LoRa; x — антенна: нет символа — встроенная, 1 — внешняя, 2 — встроенная и внешняя"),
    ("M", "Интерфейс — MBUS"),
    ("P", "Интерфейс — PLC"),
    ("S", "Дополнительная функция — дискретные выходы (реле сигнализации)"),
    ("XXX (последняя группа)", "Дополнительные особенности, не относящиеся к метрологии (по руководству по эксплуатации), например SPDS"),
]


def test_swappable_module_after_cm_marker():
    raw = "CE210 C10.746.B SPDS+см.м2GS04"
    # код модуля не заведён — не молча: на согласование с подсказкой, что внести
    verdict = _decide(raw, CE210, "СЕ", "Bluetooth")
    assert verdict.label is None and "GS04" in verdict.review and verdict.decision.suggested == "Bluetooth + mod"
    # аналитик заводит «GS04 — GSM» — сразу «Bluetooth + mod (GSM)»; встроенные каналы совпали с модификацией
    done = _decide(raw, [*CE210, ("GS04", "GSM")], "СЕ", "Bluetooth")
    assert (done.label, done.review) == ("Bluetooth + mod (GSM)", None)
    # или записью вида «mod (GSM)»
    mod_only = _decide(raw, [*CE210, ("GS04", "mod (GSM)")], "СЕ", "Bluetooth")
    assert (mod_only.label, mod_only.review) == ("Bluetooth + mod (GSM)", None)
    # «+» без «см» — сменный модуль, только если код модуля есть в справочнике
    book = decoder.codebook(CE210, "СЕ")
    assert not any(g.swappable for g in decoder.groups("CE210 C10.746.B + XY12", book))


def test_model_word_protocol_and_x_placeholders():
    book = decoder.codebook(CE210, "СЕ")
    found = {g.text: [c.code for c in g.codes] for g in decoder.groups("CE210 C10.746.BL SPDS", book)}
    assert found["CE210"] == [] and found["SPDS"] == []  # было C + E (Ethernet) и S + P (PLC) + D + S
    assert found["BL"] == ["Bx", "Lx"]  # «Bx»: x — необязательная цифра антенны
    assert [c.code for c in decoder.groups("CE210 C10.746.B1L2", book)[-1].codes] == ["Bx", "Lx"]
    milur = decoder.codebook([("Gxxy", "Дополнительный интерфейс GSM; xx — вариант модуля связи, y — конструктивная особенность"),
                              ("Rxxy", "Наличие интерфейса связи RS-485; xx — вариант модуля, y — конструктивная особенность"),
                              ("Zxxy", "Наличие радиоинтерфейса связи; xx — вариант модуля, y — конструктивная особенность"),
                              ("Hxxy", "Дополнительный интерфейс GSM LTE; xx — вариант модуля связи, y — конструктивная особенность")])
    def codes_of(raw, text):
        return [c.code for c in next(g for g in decoder.groups(raw, milur) if g.text == text).codes]

    # до 15.12 «Gxxy» искался буквально и не находился ни в одном обозначении
    assert codes_of("Милур 107S.22-GRZ-1L-DT", "GRZ") == ["Gxxy", "Rxxy", "Zxxy"]
    assert codes_of("Милур 107S.32-H11Z-3-DT", "H11Z") == ["Hxxy", "Zxxy"]  # «y» не съедает «Z»


def test_zero_instead_of_letter_o():
    entries = [("O", "Интерфейс — оптический порт"), ("P", "Интерфейс — PLC"), ("R1", "Интерфейс — радиоинтерфейс")]
    book = decoder.codebook(entries, "СЕ208")
    group = next(g for g in decoder.groups("мод. СЕ208 C4.846.2.0PR1.QUDVFZ", book) if g.text == "0PR1")
    assert [c.code for c in group.codes] == ["O", "P", "R1"] and "ноль" in group.fixed
    assert decoder.groups("CE208", book)[0].codes == ()  # название не трогается


def test_mercury_r_by_position():
    """«R — В начале кода — учёт реактивной энергии; в интерфейсах — RS485» (Меркурий 75755-19, аналитик 17.12.2026,
    раздел 211): вторая R («PBR» рядом с функциями P, B) — RS485, первая («ARTM2») — реактивная энергия; точка из
    справочника («до точки — встроенные интерфейсы, после — сменный модуль») серию интерфейсов не обрывает."""

    book = decoder.codebook([
        ("A", "Учёт активной электрической энергии"),
        ("R", "В начале кода — учёт реактивной электрической энергии; в интерфейсах — RS485 (встроенный или сменный модуль)"),
        ("T", "Встроенный тарификатор"), ("M", "Наличие отсека для сменных модулей"), ("X", "Улучшенный корпус"),
        ("2", "Двунаправленный учёт (после ARTMX)"), ("-03", "Ток 5(10) А; трансформаторное включение"),
        ("234", "Трёхфазный счётчик"), ("P", "Функциональные возможности — расширенные программные функции"),
        ("B", "Подсветка ЖКИ"), ("D", "Функциональные возможности — протокол СПОДЭС/DLMS"),
        ("O", "Функциональные возможности — встроенное силовое реле отключения"),
        ("H", "Наличие измерительного элемента в цепи нейтрали"),
        ("Ln", "Интерфейс — PLC-модем; n — стандарт/технология PLC-связи (1–9)"),
        (".", "Разделитель кода: до точки — встроенные интерфейсы, после — тип сменного модуля"),
    ], "Меркурий 234, Mercury 234")

    def channels(raw: str) -> tuple[set[str], set[str]]:
        hits = decoder.interface_hits(raw, book)
        return {c for h in hits if not h.stray for c in h.channels}, {h.token for h in hits if h.stray}

    assert channels("Меркурий 234 ARTM2-03 PBR.L2") == ({"RS", "PLC"}, set())
    assert channels("Mercury 234 ARTMX2-03 PBR.L2") == ({"RS", "PLC"}, set())
    assert channels("Меркурий 234 ART-03 PR") == ({"RS"}, set())
    assert channels("Меркурий 234 ART-01 ORL1") == ({"RS", "PLC"}, set())
    # R в «ARTM2» — реактивная энергия, не интерфейс: без второй R интерфейса нет
    assert channels("Меркурий 234 ARTM2-03 PB") == (set(), set())
    # короткое написание без учёта энергии: первая группа — уже интерфейсы
    assert channels("Меркурий 234 R.L2") == ({"RS", "PLC"}, set())
    assert channels("Меркурий 234 r") == ({"RS"}, set())
