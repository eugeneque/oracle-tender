"""ИИ-отбор закупок и разбор ОКПД2 (разделы 5.1.1, 5.4 ТЗ).

Сеть не трогаем: вызов модели подменяется. Под наблюдением — решения нашего кода вокруг
ответа модели, где легко начать врать:

* сбой модели не должен превращаться в «закупка нам не подходит»;
* дата в документе не должна становиться кодом ОКПД2;
* подобранное моделью должно оказываться в начале списка.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.source import Source
from app.models.tender import Tender
from app.services import ai_relevance_service
from app.services.ai_relevance_service import RelevanceAnswer
from app.services.tender_analysis import extract_okpd2_from_text


def _tender(db, title: str, **overrides) -> Tender:
    source = Source(
        key=f"airel_{uuid.uuid4().hex[:8]}",
        name="Источник для теста ИИ-отбора",
        url="https://example.test",
        type="etp_federal_commercial",
    )
    db.add(source)
    db.flush()
    # `passed_relevance_filter` — умолчание фабрики, а не жёстко заданное значение: часть
    # тестов проверяет ровно обратный случай.
    fields = {"passed_relevance_filter": True, **overrides}
    tender = Tender(
        source_id=source.id,
        external_id=f"AIR-{uuid.uuid4().hex[:6]}",
        title=title,
        currency="RUB",
        **fields,
    )
    db.add(tender)
    db.flush()
    return tender


# --- ОКПД2: даты больше не становятся кодами ----------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Тот самый случай: у тендера на метрологические услуги «Дата подведения итогов»
        # давала ОКПД2 23.12 — «стекло обработанное».
        ("Дата подведения итогов: 23.12.2026", None),
        ("Срок выполнения работ по 22.12.2026", None),
        ("Договор от 01.09.2026", None),
        # Настоящие коды при этом должны находиться — в том числе рядом с датами.
        ("Классификация по ОКПД2: 71.12.40.120 Услуги в области метрологии", "71.12.40.120"),
        ("Поставка счетчиков 26.51.63.130 в срок до 15.01.2027", "26.51.63.130"),
        # 71 не бывает днём, 51 не бывает месяцем — это коды, а не даты.
        ("Работы по 71.12.40 и 26.51.63", "26.51.63"),
    ],
)
def test_dates_are_not_mistaken_for_okpd2(text, expected):
    assert extract_okpd2_from_text(text) == expected


# --- ИИ-отбор ------------------------------------------------------------------------------


def _answer(monkeypatch, **fields):
    def fake(db, **kwargs):
        return RelevanceAnswer(**fields)

    monkeypatch.setattr(ai_relevance_service, "run_structured", fake)


def test_relevant_answer_is_stored(db_session, monkeypatch):
    tender = _tender(db_session, "Поставка счетчиков электрической энергии")
    _answer(monkeypatch, is_relevant=True, confidence=95, reason="Предмет — приборы учёта.")

    ai_relevance_service.check_tender(db_session, tender)

    assert tender.ai_relevant is True
    assert tender.ai_relevance_confidence == 95
    assert tender.ai_relevance_reason == "Предмет — приборы учёта."
    assert tender.ai_relevance_checked_at is not None


def test_model_failure_leaves_tender_unchecked(db_session, monkeypatch):
    """Сбой модели — это «не проверяли», а не «не подходит».

    Записать `False` значило бы спрятать закупку из списка из-за нашей же аварии — та же
    ошибка, что ноль вместо «нет данных» в History.
    """

    tender = _tender(db_session, "Поставка счетчиков электрической энергии")

    def boom(db, **kwargs):
        raise RuntimeError("сеть недоступна")

    monkeypatch.setattr(ai_relevance_service, "run_structured", boom)

    assert ai_relevance_service.check_tender(db_session, tender) is None
    assert tender.ai_relevant is None
    assert tender.ai_relevance_checked_at is None


def test_confidence_is_clamped(db_session, monkeypatch):
    """Модель изредка отдаёт значения вне диапазона — в интерфейс они попасть не должны."""

    tender = _tender(db_session, "Поставка счетчиков")
    _answer(monkeypatch, is_relevant=True, confidence=140, reason="Причина.")

    ai_relevance_service.check_tender(db_session, tender)
    assert tender.ai_relevance_confidence == 100


def test_batch_skips_tenders_that_failed_profile(db_session, monkeypatch):
    """Модель смотрит только то, что прошло профиль ключевых слов.

    Иначе вызовы уходили бы на весь поток со всех площадок, включая заведомо чужие закупки, —
    ровно то, от чего предостерегает раздел 5.1.1 ТЗ.
    """

    foreign = _tender(db_session, "Поставка канцтоваров", passed_relevance_filter=False)
    _answer(monkeypatch, is_relevant=True, confidence=90, reason="Причина.")

    ai_relevance_service.check_batch(db_session, limit=10)

    # Сравнивать с числом всех проверенных в базе нельзя: там остаются закупки других тестов.
    assert foreign.ai_relevance_checked_at is None
    checked = db_session.scalars(
        select(Tender).where(Tender.ai_relevance_checked_at.is_not(None))
    ).all()
    assert all(item.passed_relevance_filter is True for item in checked)


def test_batch_stops_when_model_is_down(db_session, monkeypatch):
    """Подряд идущие сбои останавливают пачку: это недоступная интеграция, а не данные."""

    for index in range(6):
        # Названия неоднозначные: однозначные решаются правилом и до модели не доходят.
        _tender(db_session, f"Строительство ВЛИ-0,4 кВ с установкой прибора учета, объект {index}")
    db_session.commit()

    def boom(db, **kwargs):
        raise RuntimeError("модель недоступна")

    monkeypatch.setattr(ai_relevance_service, "run_structured", boom)

    result = ai_relevance_service.check_batch(db_session, limit=6)

    assert result.checked == 0
    assert result.failed == 3
    assert any("Модель недоступна" in message for message in result.messages)


def test_failed_tenders_do_not_block_the_queue(db_session, monkeypatch):
    """17.12.2026, боевой: модель на трёх самых свежих закупках отвечала негодной формой, пачка
    останавливалась после трёх сбоев, и в следующий раз начинала с них же. С 12.12 проверялось
    4–46 закупок в день вместо 600–1200. Не ответившие уходят в конец очереди, остальные проверяются."""

    from datetime import timedelta

    from app.models.tender import Tender as TenderModel

    stuck = [_tender(db_session, f"Строительство ВЛИ-0,4 кВ с установкой прибора учета, лот {i}") for i in range(3)]
    db_session.flush()
    rest = [_tender(db_session, f"Монтаж ВЛИ-0,4 кВ с установкой прибора учета, участок {i}") for i in range(3)]
    # Застрявшие — самые свежие, как на боевом.
    for index, tender in enumerate(stuck):
        tender.created_at = rest[0].created_at + timedelta(minutes=10 + index)
    db_session.commit()
    stuck_ids = {tender.id for tender in stuck}

    def model(db, **kwargs):
        if "лот" in kwargs["user_text"]:
            raise ValueError("1 validation error for RelevanceAnswer")
        return RelevanceAnswer(is_relevant=True, confidence=80, reason="Учёт электроэнергии.")

    monkeypatch.setattr(ai_relevance_service, "run_structured", model)
    ids = [tender.id for tender in [*stuck, *rest]]

    first = ai_relevance_service.check_batch(db_session, limit=6)
    assert first.failed == 3 and first.checked == 0  # три сбоя подряд — пачка остановлена
    assert all(db_session.get(TenderModel, i).ai_relevance_failed_at is not None for i in stuck_ids)

    # Следующая пачка: не ответившие больше не открывают очередь, остальные проверяются.
    second = ai_relevance_service.check_batch(db_session, limit=200)
    assert second.failed == 0
    for tender_id in ids:
        tender = db_session.get(TenderModel, tender_id)
        if tender_id in stuck_ids:
            assert tender.ai_relevance_checked_at is None and tender.ai_relevant is None
        else:
            assert tender.ai_relevant is True and tender.ai_relevance_failed_at is None


# --- Решения без модели --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Поставка электросчетчиков \"Миртек\"", True),
        ("Лот №1 Поставка счетчиков электроэнергии", True),
        ("Право заключения договора на поставку приборов учета электрической энергии", True),
        ("Выполнение работ по замене приборов учета электрической энергии", True),
        ("Поставка расходомера - счетчика ультразвукового для учета воды", False),
        ("Техническое обслуживание приборов учета тепловой энергии", False),
        # Только поверка — выездная метрология, не наше (замечание ≈13.11.2026); с поставкой
        # или заменой приборов — наше.
        ("Оказание услуг по поверке приборов учета электрической энергии", False),
        ("Периодическая поверка электросчетчиков", False),
        ("Поставка и поверка счетчиков электроэнергии", True),
        ("Замена и поверка приборов учета электрической энергии", True),
        # Счётчики упомянуты, но предмет другой — решает модель.
        ("Поставка материалов для монтажа электросчетчиков", None),
        ("Поставка серверов для работы АСКУЭ", None),
        ("ПИР и СМР. Строительство ВЛИ-0,4 кВ с установкой выносных приборов учета электроэнергии", None),
        ("Аренда помещения с приборами учета электрической энергии", None),
    ],
)
def test_rule_answer(db_session, title, expected):
    answer = ai_relevance_service.rule_answer(_tender(db_session, title))
    assert (None if answer is None else answer.is_relevant) is expected


@pytest.mark.parametrize(
    ("title", "okpd2", "expected"),
    [
        # Безликое название, но код счётчиков электроэнергии — наше (замер 12.11.2026).
        ("Поставка оборудования", "26.51.63.130", True),
        # Соседние коды той же группы — газ и жидкость: решает модель.
        ("Поставка оборудования", "26.51.63.110", None),
        # Стройка с тем же кодом — по-прежнему решает модель.
        ("Строительство КРУН 10 кВ", "26.51.63.130", None),
        ("Право заключения договора на выполнение строительно-монтажных и пусконаладочных работ", "26.51.63.130", None),
        ("Поставка МТР для реализации объекта «Техническое перевооружение ПС 35 кВ»", "26.51.63.130", None),
        ("Поставка оборудования", None, None),
    ],
)
def test_rule_answer_by_meter_okpd2(db_session, title, okpd2, expected):
    tender = _tender(db_session, title)
    tender.okpd2_code = okpd2
    answer = ai_relevance_service.rule_answer(tender)
    assert (None if answer is None else answer.is_relevant) is expected


def test_batch_uses_rules_and_same_title_without_model(db_session, monkeypatch):
    """Однозначное название решает правило, повтор названия — прошлый ответ модели."""

    obvious = _tender(db_session, "Поставка электросчетчиков")
    first = _tender(db_session, "Выполнение работ по объекту «Энергосбережение»")
    calls: list[str] = []

    def fake(db, **kwargs):
        calls.append(kwargs["user_text"])
        return RelevanceAnswer(is_relevant=False, confidence=80, reason="Не наш предмет.")

    monkeypatch.setattr(ai_relevance_service, "run_structured", fake)
    ai_relevance_service.check_batch(db_session, tender_ids=[obvious.id, first.id])
    assert len(calls) == 2  # явный перезапуск — только модель

    calls.clear()
    repeat = _tender(db_session, "Выполнение  работ по объекту «Энергосбережение» ")
    other = _tender(db_session, "Поставка электросчетчиков однофазных")
    db_session.commit()
    result = ai_relevance_service.check_batch(db_session, limit=50)

    # В тестовой базе есть закупки других тестов — смотрим только на свои.
    assert not [text for text in calls if "Энергосбережение" in text or "однофазных" in text]
    assert repeat.ai_relevant is False and repeat.ai_relevance_reason == "Не наш предмет."
    assert other.ai_relevant is True
    assert result.by_rule >= 1 and result.from_cache >= 1


def test_ai_selected_tenders_come_first_by_default(db_session, monkeypatch):
    """Подобранное моделью показывается выше остального при сортировке по умолчанию."""

    from app.services.tender_service import DEFAULT_SORT, TenderFilters, list_tenders

    marker = uuid.uuid4().hex[:8]
    plain = _tender(db_session, f"Поставка счетчиков {marker} без отметки")
    picked = _tender(db_session, f"Поставка счетчиков {marker} подобрана")
    picked.ai_relevant = True
    db_session.commit()

    found = list_tenders(
        db_session,
        limit=10,
        offset=0,
        sort_by=DEFAULT_SORT,
        filters=TenderFilters(search=marker),
    )

    assert [item.id for item in found][:2] == [picked.id, plain.id]


def test_cache_respects_okpd2_and_yo(db_session, monkeypatch):
    """Повтор названия берёт прошлый ответ только при том же коде ОКПД2 (17.12.2026): модель и
    правило решают безликое название по коду. «Ё» в названии повтору не мешает."""

    marker = uuid.uuid4().hex[:8]
    calls: list[str] = []

    def fake(db, **kwargs):
        calls.append(kwargs["user_text"])
        return RelevanceAnswer(is_relevant=False, confidence=80, reason=f"Ответ {len(calls)}.")

    monkeypatch.setattr(ai_relevance_service, "run_structured", fake)
    first = _tender(db_session, f"Объект {marker}: работы по учёту")
    first.okpd2_code = "43.21.10.110"
    ai_relevance_service.check_batch(db_session, tender_ids=[first.id])
    assert len(calls) == 1

    same = _tender(db_session, f"Объект {marker}: работы по учёту")
    same.okpd2_code = "43.21.10.110"
    other_code = _tender(db_session, f"Объект {marker}: работы по учёту")
    other_code.okpd2_code = "71.12.19.100"
    db_session.commit()
    ai_relevance_service.check_batch(db_session, limit=500)

    mine = [text for text in calls[1:] if marker in text]
    assert len(mine) == 1 and "71.12.19.100" in mine[0]  # другой код — снова модель
    assert same.ai_relevance_reason == "Ответ 1."  # тот же код и «ё» — повтор
