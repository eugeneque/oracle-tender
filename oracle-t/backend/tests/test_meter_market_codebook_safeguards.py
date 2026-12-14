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
