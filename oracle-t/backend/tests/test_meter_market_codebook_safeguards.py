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


def _hit_channels(raw: str, book: decoder.Codebook) -> set[str]:
    return {c for h in decoder.interface_hits(raw, book) if not h.stray for c in h.channels}


def test_placeholders_capital_x_and_cyrillic_x():
    """Заполнители номера (раздел 213): «GX — GSM-модем (X — исполнение модема)» у НЕВА, «GSх — GSM-модем; х — номер
    модели» у Ленэлектро, «X1X2X3X4X5 — пять цифр» у РОКИП. Раньше коды искались буквально и группа не читалась."""

    neva_mt = decoder.codebook([
        ("2AR", "Вид измеряемой энергии — активная в прямом и обратном направлениях и реактивная"),
        ("2S", "Тип датчика тока — два шунта"), ("P", "Дополнительная опция — с профилем нагрузки"),
        ("С", "Дополнительная опция — с расцепителем"), ("E4", "Тип интерфейса — EIA 485"),
        ("RFХ", "Тип интерфейса — радиомодем (Х — исполнение модема)"),
        ("GSMХ", "Тип интерфейса — GSM-модем (Х — исполнение модема)"),
    ], "НЕВА МТ 1")
    assert _hit_channels("НЕВА МТ 115 2AR2S RF5PC 5(100)A", neva_mt) == {"RF"}
    assert _hit_channels("НЕВА МТ 115 2AR2S GSM31PC 5(80)А", neva_mt) == {"GSM"}
    assert _hit_channels("НЕВА МТ 115 2AR2S E4PC 5(80)А", neva_mt) == {"RS"}  # «EIA 485» — RS-485

    lenelectro = decoder.codebook([
        ("O", "Интерфейс — оптический порт по ГОСТ IEC 61107-2011"), ("R4", "Интерфейс EIA 485"),
        ("GSх", "GSM-модем; х — номер модели (1, 2 или 3)"), ("NBх", "NB-IoT-модем; х — номер модели (1, 2 или 3)"),
        ("RFх", "Радиомодем; х — номер модели (1, 2 или 3)"),
        ("Dх", "Тип корпуса — для крепления на DIN-рейку; х — номер модели (0–8)"),
    ], "ЛЕ-2")
    raw = "ЛЕ-2 4.12.ОR4GS1NB1.D6.A2R2.SLRMUsA.Sp5(80)"
    assert _hit_channels(raw, lenelectro) == {"RS", "GSM", "NB-IoT"}
    assert decoder.attributes(raw, lenelectro)[0].value == "din"
    assert _hit_channels("ЛЕ-2 4.1/2.ORF3.D5.A2R2", lenelectro) == {"RF"}

    rokip = decoder.codebook([
        ("4G", "Интерфейс — сотовый 4G (LTE) модем"), ("2G", "Интерфейс — сотовый 2G (GPRS) модем"),
        ("R1", "Интерфейс — один порт RS-485"), ("O", "Оптический порт"), ("S", "Коммутационный аппарат (реле)"),
        ("X1X2X3X4X5", "Пять цифр после интерфейсов: количество тарифных входов, дискретных выходов, …"),
    ], "ST40")
    assert [c.code for g in decoder.groups("ST402DS-4GR1OS00200", rokip) if g.text == "4GR1OS00200" for c in g.codes] == \
        ["4G", "R1", "O", "S", "X1X2X3X4X5"]
    assert _hit_channels("ST401-2GR1OS00010", rokip) == {"GSM", "RS"}  # «сотовый 2G (GPRS)» — GSM
    # заглавная X без пояснения в значении — буква кода, а не заполнитель (Меркурий «X — улучшенный корпус»)
    plain = decoder.codebook([("AX", "Корпус AX")])
    assert decoder.groups("Z-AX", plain)[-1].codes and not decoder.groups("Z-A5", plain)[-1].codes


def test_neva_module_letter_only_after_dash():
    """НЕВА СТ4 «… XXX – XX»: коммуникационный модуль — после тире. «B» в опциях — базовое исполнение (оптопорт, RS-485),
    «BX» после тире — Bluetooth: «B1SPIO22-G3E» — RS и GSM, как у модификации (раздел 213)."""

    book = decoder.codebook([
        ("1", "Тип корпуса — крепление на три винта"), ("5", "Класс точности"), ("4", "Номинальное напряжение"),
        ("B", "Базовое исполнение: оптопорт, RS-485 с питанием от встроенного БП"),
        ("BX", "Коммуникационный модуль Bluetooth (X — исполнение модема)"),
        ("CX", "Комбинированный модем PLRF (X — исполнение модема)"), ("С", "Встроенные реле-расцепители нагрузки"),
        ("GX", "GSM-модем (X — исполнение модема), например G3"), ("S", "Протокол СПОДЭС"),
        ("P", "Вход подключения резервного питания"),
        ("IOXX", "Дискретные входы и выходы: первая цифра — количество входов, вторая — выходов"),
        ("E", "Буква E после цифры исполнения модема — возможность установки выносной антенны (например, G3E)"),
    ], "НЕВА СТ4")
    assert _hit_channels("НЕВА СТ413 545 B1SPIO22-G3E", book) == {"RS", "GSM"}
    assert _hit_channels("НЕВА СТ414 139 BCSPIO22-C2E", book) == {"RS", "PLC", "RF"}  # «модем PLRF» — PLC и радио
    assert _hit_channels("НЕВА СТ413 545 BSPIO22-B1", book) == {"RS", "Bluetooth"}


def test_loose_reading_brackets_pairs_quotes_and_missing_number():
    """Запасные чтения (раздел 213): буквы в скобках внутри группы (Ротек «OR(GN)S»), пара модулей «XX/XX» (НЕВА СП
    «G3/R4»), кавычки вокруг кода (ЭМИС «"ХК"»), номер модуля не указан (Каскад «F2400» при коде «F2400/n»)."""

    rotek = decoder.codebook([
        ("O", "Локальный интерфейс — оптический"), ("R", "Локальный интерфейс — RS-485"),
        ("GN", "Модуль связи — GPRS и NB-IoT"), ("GR", "Модуль связи — GSM/GPRS"), ("4G", "Модуль связи — 4G/LTE"),
        ("S", "Протокол обмена — SPODES"), ("(X)", "В скобках — сочетание модулей связи, например (GN)"),
    ], "РОТЕК РТМ-01")
    assert _hit_channels("РОТЕК РТМ-01 B1-1-5(80)AYK1-OR(GN)S", rotek) == {"RS", "GSM", "NB-IoT"}
    assert _hit_channels("РОТЕК РТМ-01 B1-1-5(80)AYK1-OR(GR4G)S", rotek) == {"RS", "GSM", "LTE"}

    neva_sp = decoder.codebook([
        ("GX", "Интерфейс / коммуникационный модуль — GSM/GPRS-модем (X — исполнение модема), например G3, G4"),
        ("RX", "Интерфейс / коммуникационный модуль — RF-модем (X — исполнение модема), например R4"),
        ("XX/XX", "Два модуля через «/»: первый — для АИИС КУЭ, второй — для устройства визуализации"),
    ], "НЕВА СП1")
    assert _hit_channels("НЕВА СП111 2AR2S 29 BCS G3/R4", neva_sp) == {"GSM", "RF"}

    emis = decoder.codebook([("ХК", "Исполнение корпуса «ХК» — для размещения в шкафу")], "ЭМИС-ЭЛЕКТРА 971")
    assert decoder.attributes('ЭМИС-ЭЛЕКТРА 971 исполнение "ХК"', emis)[0].value == "cabinet"

    kaskad = decoder.codebook([
        ("S485", "Первый / второй интерфейс: интерфейс RS-485"),
        ("F868/n", "Первый / второй интерфейс: радиоинтерфейс 868 МГц, n — номер модификации модуля (1–9)"),
        ("F2400/n", "Первый / второй интерфейс: радиоинтерфейс 2400 МГц, n — номер модификации модуля (1–9)"),
    ], "КАСКАД-11")
    assert _hit_channels("КАСКАД-11-C1-AR2-230-5-60A-ST-S485-F868-HKMOQ1V3", kaskad) == {"RS", "RF"}
    hits = decoder.interface_hits("КАСКАД-11-C1-AR2-230-5-60A-ST-S485-F2400-HKMOQ1V3", kaskad)
    assert any(h.ambiguous for h in hits)  # 2400 МГц без названия канала — решает аналитик, а не молча «RS»


def test_service_words_are_not_codes():
    """«Нет модификации» — слово, а не коды H + E + T (у Матрицы выходил интерфейс LTE, раздел 213)."""

    book = decoder.codebook([("H", "Интерфейс — LTE"), ("E", "Интерфейс Ethernet"), ("T", "Тарификатор")])
    assert decoder.interface_hits("Нет модификации", book) == []
    assert decoder.interface_hits("X-TH", book)  # те же буквы в обозначении — коды


def test_channels_named_by_standard_or_frequency():
    """Каналы под другими названиями (раздел 213): EIA 485/232, сотовый 2G/3G/UMTS, ISM 430/860 МГц, «радио», PLRF."""

    cases = {
        "Интерфейс EIA 485": ("RS",), "Тип интерфейса — EIA 232": ("RS-232",),
        "Интерфейс — сотовый 2G (GPRS) модем": ("GSM",), "Интерфейс — сотовый 3G (UMTS) модем": ("GSM",),
        "Интерфейс — сотовый 4G (LTE) модем": ("LTE",), "Модем ISM М-4.01.ZZ (430 МГц)": ("RF",),
        "модем ism м-4.02(т).zz (860 мгц)": ("RF",), "Интерфейс — радио": ("RF",),
        "Комбинированный модем PLRF (X — исполнение модема)": ("PLC", "RF"),
        "Дополнительный радиоинтерфейс LoRa 868 МГц": ("LoRaWAN",), "Оптический модем М-5.01.ZZ": (),
        "GSM (4G)": ("GSM",),
    }
    for meaning, expected in cases.items():
        assert decoder._channels(meaning)[0] == expected, meaning


def test_features_stated_yes_or_no_decide_channels():
    """«Признак: Есть/Нет» в значении — по ответу (17.12.2026): у СЭБ-1ТМ.04.44 «внешнее питание RS-485: Нет;
    радиомодем: Нет» давало «интерфейс: RS, RF». «RS-485: 2» — число портов, канал есть."""

    def channels(code: str, meaning: str) -> tuple[str, ...]:
        return decoder._parse_meaning(code, meaning)[0]

    split = "наружная установка (Split); оптический интерфейс; реле: Есть; второй датчик тока: Есть"
    assert channels("СЭБ-1ТМ.04.40", f"{split}; внешнее питание RS-485: Есть; радиомодем: Нет") == ("RS",)
    assert channels("СЭБ-1ТМ.04.44", f"{split}; внешнее питание RS-485: Нет; радиомодем: Нет") == ()
    assert channels("СЭБ-1ТМ.04.04", "внутренняя установка; оптический интерфейс; реле: Нет; внешнее питание RS-485: Нет; "
                    "радиомодем: Есть") == ("RF",)
    assert channels("ПСЧ-4ТМ.06.01", "Счётчик внутренней установки; ток 5(10) А; реле: нет; радиомодем: нет; RS-485: 2") == ("RS",)
    assert channels("ТЕ3000.02", "Ток 5(10) А; класс 0,2S/0,5; интерфейс Ethernet: нет") == ()
    # Исполнение по-прежнему читается из той же строки.
    book = decoder.codebook([("СЭБ-1ТМ.04.44", f"{split}; внешнее питание RS-485: Нет; радиомодем: Нет")], "СЭБ-1ТМ.04")
    assert book.codes[0].design == "split"


def test_numbered_interface_code_without_number():
    """«Меркурий 234 ARTM2-03 PBR.G» (75755-19, раздел 216): «Gn — радиоинтерфейс мобильной связи; n — стандарт» без
    номера — тот же код «Gn», а не нерасшифрованная буква. Стандарт не известен — канал не решается кодом (как у «G7»):
    без этого «Станет: RS» в окне подтверждения заменило бы «GSM» модификации. Отдельная запись «G» — главнее."""

    entries = [
        ("A", "Учёт активной электрической энергии"),
        ("R", "В начале кода — учёт реактивной электрической энергии; в интерфейсах — RS485 (встроенный или сменный модуль)"),
        ("T", "Встроенный тарификатор"), ("M", "Наличие отсека для сменных модулей"), ("2", "Двунаправленный учёт"),
        ("-03", "Ток 5(10) А; трансформаторное включение"), ("234", "Трёхфазный счётчик"),
        ("P", "Функциональные возможности — расширенные программные функции"), ("B", "Подсветка ЖКИ"),
        ("Gn", "Интерфейс — радиоинтерфейс мобильной связи; n — стандарт/технология (1–9)"),
        (".", "Разделитель кода: до точки — встроенные интерфейсы, после — тип сменного модуля"),
    ]
    book = decoder.codebook(entries, "Меркурий 234")
    for raw in ("Меркурий 234 ARTM2-03 PBR.G", "Меркурий 234 ARTM2-03 PBR.G1"):
        module = [g for g in decoder.groups(raw, book) if g.text.startswith("G")]
        assert module and all(g.codes for g in module), raw
        decision = iface.decode_with_codebook(raw, book, None)
        assert decision.label is None and decision.review, raw  # на согласование, интерфейс — из модификации

    exact = decoder.codebook(entries + [("G", "Интерфейс GSM")], "Меркурий 234")
    assert iface.decode_with_codebook("Меркурий 234 ARTM2-03 PBR.G", exact, None).label == "RS, GSM"
    # буква, у которой нет кода-заполнителя, по-прежнему не читается
    assert not [g for g in decoder.groups("Меркурий 234 ARTM2-03 PBR.Z", book) if g.text == "Z" and g.codes]


def test_seb_feature_table_matches_manual():
    """СЭБ-1ТМ.04/.04Т — таблица 1 РЭ «Варианты исполнения» (аналитик 17.12.2026, раздел 217): у .04/.05 есть внешнее
    питание RS-485 и нет радиомодема, у .40–.43 — наоборот. В начальном справочнике столбцы были перепутаны."""

    import json
    import pathlib

    seed = json.loads((pathlib.Path(__file__).parents[1] / "alembic/versions/data/0124_code_dictionary.json").read_text("utf-8"))
    expected = {"04": "RS", "05": "RS", "40": "RF", "41": "RF", "42": "RF", "43": "RF"}
    for mit in ("84811-22", "82236-21"):
        book = decoder.codebook([tuple(row) for row in seed[mit]])
        for code in book.codes:
            suffix = code.code.rsplit(".", 1)[-1]
            if code.code.startswith("СЭБ") and suffix.isdigit():
                assert code.channels == ((expected[suffix],) if suffix in expected else ()), (mit, code.code)


def test_interface_code_inside_model_name():
    """«СЭБ-1ТМ.04» (84811-22, аналитик 17.12.2026, раздел 218): «04» — часть названия модели, а не код модуля
    «04 — Коммуникатор 3G». На позиции модуля («….61.00.04») код читается; не-интерфейсные коды в названии («234» у
    Меркурия) и запись о модели целиком («СЭТ-4ТМ.03М — …; RS-485: 2») — как раньше."""

    seb = decoder.codebook([
        ("04", "Встраиваемый модуль: Коммуникатор 3G ТЕ101.03.01А, (сеть 2G+3G)"),
        ("00", "Встраиваемый модуль: Отсутствие интерфейсного модуля"),
        ("СЭБ-1ТМ.04.61", "установка на DIN-рейку; оптический интерфейс; реле: Нет; внешнее питание RS-485: Нет; радиомодем: Нет"),
    ], "СЭБ-1ТМ.04")
    bare = iface.decode_with_codebook("СЭБ-1ТМ.04", seb, None)
    assert bare is None or bare.label is None
    assert iface.decode_with_codebook("СЭБ-1ТМ.04.61.00.04", seb, None).label == "GSM"

    mercury = decoder.codebook([("234", "Трёхфазный счётчик, корпус для установки в помещении"), ("R", "Интерфейс RS485")],
                               "Меркурий 234")
    assert [c.code for g in decoder.groups("Меркурий 234 R", mercury) for c in g.codes] == ["234", "R"]

    set_book = decoder.codebook([("СЭТ-4ТМ.03М", "класс точности 0,2S/0,5; RS-485: 2; оптопорт")], "СЭТ-4ТМ.03М, СЭТ-4ТМ.02М")
    assert iface.decode_with_codebook("СЭТ-4ТМ.03М", set_book, None).label == "RS"
