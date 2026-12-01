"""ИНН заказчика с rusprofile.ru по наименованию и месту (01.12.2026, раздел 143).

Сеть не используется: поиск подменяется функцией с выдачей в формате `ajax.php?action=search`
(ИНН и наименование — с маркерами подсветки `!~~…~~!`, как отдаёт сайт).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.adapters.rusprofile import SearchHit
from app.models.customer_inn_lookup import CustomerInnLookup
from app.models.region import Region
from app.models.source import Source
from app.models.tender import Tender
from app.models.tender_card import TenderCard
from app.models.tender_history import TenderHistoryEntry
from app.services import customer_inn_lookup_service as lookup

LIBRARY = 'ФЕДЕРАЛЬНОЕ ГОСУДАРСТВЕННОЕ БЮДЖЕТНОЕ УЧРЕЖДЕНИЕ "РОССИЙСКАЯ НАЦИОНАЛЬНАЯ БИБЛИОТЕКА"'


def _hit(name, inn, *, address="", region="", inactive=False, full_name=None):
    return SearchHit(
        card_id=str(uuid.uuid4().int % 10**7), name=name, inn=inn, ogrn=None, region=region,
        address=address, ceo_name=None, inactive=inactive, full_name=full_name,
    )


def _card(placer="Заказчик", address="Российская Федерация, 191069, Санкт-Петербург, УЛИЦА САДОВАЯ, 18"):
    return {
        "sections": [
            {"title": "Общая информация о закупке", "fields": [["Размещение осуществляет", f"{placer} {LIBRARY}"]]},
            {
                "title": "Контактная информация",
                "fields": [["Организация, осуществляющая размещение", LIBRARY], ["Почтовый адрес", address]],
            },
        ]
    }


def test_short_form_name_with_matching_index_is_found():
    hits = [
        _hit('!~~ФГБУ~~! "РНБ"', "7812000001", address="190000, г. Санкт-Петербург"),
        _hit('ФГБУ "!~~РОССИЙСКАЯ НАЦИОНАЛЬНАЯ БИБЛИОТЕКА~~!"', "7810000002", address="191069, Санкт-Петербург, ул. Садовая, д. 18"),
    ]

    result = lookup.match_hits(LIBRARY, hits, postal_index="191069", region_name=None)

    assert (result.status, result.inn) == (lookup.FOUND, "7810000002")


def test_namesakes_in_other_places_are_not_guessed():
    school = 'МУНИЦИПАЛЬНОЕ БЮДЖЕТНОЕ ОБЩЕОБРАЗОВАТЕЛЬНОЕ УЧРЕЖДЕНИЕ "СРЕДНЯЯ ОБЩЕОБРАЗОВАТЕЛЬНАЯ ШКОЛА № 1"'
    hits = [
        _hit('МБОУ "СРЕДНЯЯ ОБЩЕОБРАЗОВАТЕЛЬНАЯ ШКОЛА № 1"', "5000000001", region="Московская область"),
        _hit('МБОУ "СРЕДНЯЯ ОБЩЕОБРАЗОВАТЕЛЬНАЯ ШКОЛА № 1"', "6600000002", region="Свердловская область"),
        _hit('МБОУ "СРЕДНЯЯ ОБЩЕОБРАЗОВАТЕЛЬНАЯ ШКОЛА № 1"', "6600000003", region="Свердловская область"),
    ]

    in_region = lookup.match_hits(school, hits, postal_index=None, region_name="Московская область")
    two_in_region = lookup.match_hits(school, hits, postal_index=None, region_name="Свердловская область")
    nowhere = lookup.match_hits(school, hits, postal_index=None, region_name=None)

    assert (in_region.status, in_region.inn) == (lookup.FOUND, "5000000001")
    assert two_in_region.status == lookup.AMBIGUOUS and two_in_region.inn is None
    assert nowhere.status == lookup.AMBIGUOUS


def test_inactive_and_differently_named_are_skipped():
    hits = [
        _hit('ФГБУ "РОССИЙСКАЯ НАЦИОНАЛЬНАЯ БИБЛИОТЕКА"', "7810000002", address="191069", inactive=True),
        _hit('ФГБУ "РОССИЙСКАЯ ГОСУДАРСТВЕННАЯ БИБЛИОТЕКА"', "7704000003", address="191069"),
    ]

    assert lookup.match_hits(LIBRARY, hits, postal_index="191069", region_name=None).status == lookup.NOT_FOUND


def test_postal_index_only_when_customer_places_itself():
    assert lookup.customer_postal_index(_card()) == "191069"
    assert lookup.customer_postal_index(_card(placer="Уполномоченный орган")) is None


def _tender(db, **extra) -> Tender:
    source = Source(key=f"inn_{uuid.uuid4().hex[:8]}", name="ЕИС", url="https://example.test", type="eis")
    db.add(source)
    db.flush()
    values = dict(
        source_id=source.id,
        external_id=f"0372{uuid.uuid4().int % 10**15:015d}",
        title="Поставка счётчиков",
        currency="RUB",
        status="collecting_bids",
        customer_name=LIBRARY,
        application_end=datetime.now(timezone.utc) + timedelta(days=5),
    )
    tender = Tender(**{**values, **extra})
    db.add(tender)
    db.flush()
    return tender


def test_found_inn_is_saved_with_history_and_cached_per_customer(db_session):
    first, second = _tender(db_session), _tender(db_session)
    for tender in (first, second):
        db_session.add(TenderCard(tender_id=tender.id, payload=_card()))
    db_session.flush()
    queries = []

    def search(query):
        queries.append(query)
        return [_hit('ФГБУ "РОССИЙСКАЯ НАЦИОНАЛЬНАЯ БИБЛИОТЕКА"', "7810000002", address="191069, Санкт-Петербург")]

    assert lookup.lookup_for_tender(db_session, first, search=search) == "7810000002"
    assert lookup.lookup_for_tender(db_session, second, search=search) == "7810000002"

    assert len(queries) == 1  # второй заказчик — из сохранённого итога, без запроса к сайту
    history = db_session.scalars(
        select(TenderHistoryEntry).where(TenderHistoryEntry.tender_id == first.id, TenderHistoryEntry.field_name == "customer_inn")
    ).one()
    assert "rusprofile" in history.comment


def test_manual_inn_is_never_overwritten_and_failures_are_remembered(db_session):
    manual = _tender(db_session, customer_inn="7800000000")
    region = db_session.scalar(select(Region).limit(1))
    failing = _tender(db_session, region_organizer_code=region.code, customer_name="ООО «Нигде не найдённое»")

    def broken(_query):
        raise RuntimeError("HTTP 403")

    assert lookup.lookup_for_tender(db_session, manual, search=broken) == "7800000000"
    assert lookup.lookup_for_tender(db_session, failing, search=broken) is None
    entry = db_session.scalars(select(CustomerInnLookup).where(CustomerInnLookup.customer_name == failing.customer_name)).one()
    assert entry.status == lookup.ERROR and failing.customer_inn is None


# --- Филиалы и закупки без карточки ЕИС (01.12.2026, раздел 146) ---

BRANCH = 'Филиал ПАО "Россети Центр" - "Костромаэнерго"'


def test_parent_of_branch_in_any_word_order():
    assert lookup.parent_of_branch(BRANCH) == 'ПАО "РОССЕТИ ЦЕНТР"'
    assert lookup.parent_of_branch("Филиал «Костромаэнерго» ПАО «Россети Центр»") == 'ПАО "РОССЕТИ ЦЕНТР"'
    assert lookup.parent_of_branch("ПАО «Россети Центр» - филиал «Костромаэнерго»") == 'ПАО "РОССЕТИ ЦЕНТР"'
    # Длинная форма в родительном падеже — без потерь: аббревиатура из неё та же, ПАО.
    long_form = lookup.parent_of_branch("Костромской филиал ПУБЛИЧНОГО АКЦИОНЕРНОГО ОБЩЕСТВА «РОССЕТИ ЦЕНТР»")
    assert long_form == 'ПУБЛИЧНОГО АКЦИОНЕРНОГО ОБЩЕСТВА "РОССЕТИ ЦЕНТР"'
    assert lookup.parent_of_branch("Филиал № 3 ФГКУ «442 ВКГ»") == 'ФГКУ "442 ВКГ"'
    assert lookup.parent_of_branch("ООО «Ромашка»") is None
    assert lookup.parent_of_branch('Филиал "Костромаэнерго"') is None  # головная не названа


def test_parent_is_found_without_place_only_when_unique():
    rosseti = _hit('ПАО "!~~РОССЕТИ ЦЕНТР~~!"', "6901067107", region="Москва", address="119017, г. Москва")
    parent = lookup.parent_of_branch(BRANCH)

    alone = lookup.match_hits(parent, [rosseti], postal_index=None, region_name="Костромская область", parent=True)
    namesake = _hit('ПАО "РОССЕТИ ЦЕНТР"', "4400000001", region="Костромская область")
    by_region = lookup.match_hits(parent, [rosseti, namesake], postal_index=None, region_name="Костромская область", parent=True)
    unclear = lookup.match_hits(parent, [rosseti, namesake], postal_index=None, region_name=None, parent=True)

    assert (alone.status, alone.inn) == (lookup.FOUND, "6901067107")
    assert (by_region.status, by_region.inn) == (lookup.FOUND, "4400000001")
    assert unclear.status == lookup.AMBIGUOUS and unclear.inn is None


def test_branch_gets_parent_inn_with_history(db_session):
    tender = _tender(db_session, customer_name=BRANCH, external_id=f"RAD{uuid.uuid4().int % 10**9:09d}.lot1")
    queries = []

    def search(query):
        queries.append(query)
        return [_hit('ПАО "РОССЕТИ ЦЕНТР"', "6901067107", region="Москва", full_name='ПУБЛИЧНОЕ АКЦИОНЕРНОЕ ОБЩЕСТВО "РОССЕТИ ЦЕНТР"')]

    assert lookup.lookup_for_tender(db_session, tender, search=search) == "6901067107"
    assert queries == ['ПАО "РОССЕТИ ЦЕНТР"']
    history = db_session.scalars(
        select(TenderHistoryEntry).where(TenderHistoryEntry.tender_id == tender.id, TenderHistoryEntry.field_name == "customer_inn")
    ).one()
    assert "головной организации" in history.comment


def test_tender_without_possible_card_is_a_background_candidate(db_session):
    """Lot-online с номером RAD… — карточки ЕИС нет и не будет: ждать её бессмысленно.
    Закупка ЕИС без карточки по-прежнему ждёт карточку — в ней ИНН есть."""

    platform = _tender(db_session, customer_name=BRANCH, external_id=f"RAD{uuid.uuid4().int % 10**9:09d}.lot1")
    eis_waiting = _tender(db_session, customer_name=BRANCH, external_id=f"326{uuid.uuid4().int % 10**8:08d}")

    ids = {tender.id for tender in lookup._candidates(db_session, 10_000)}

    assert platform.id in ids
    assert eis_waiting.id not in ids


# --- Подсказка у ИНН: источник и филиал (01.12.2026, раздел 147) ---


def test_parent_display_keeps_original_case():
    assert lookup.parent_display(BRANCH) == "ПАО «Россети Центр»"
    assert lookup.parent_display("ООО «Ромашка»") is None


def test_inn_origin_by_history(client, db_session, admin_user):
    from app.models.tender_history import HistoryKind
    from app.services.tender_edit_service import update_tender

    def history(tender, **values):
        db_session.add(TenderHistoryEntry(tender_id=tender.id, kind=HistoryKind.FIELD_CHANGE.value, **values))
        db_session.flush()

    empty_branch = _tender(db_session, customer_name=BRANCH)
    platform = _tender(db_session, customer_inn="7810000002")
    card = _tender(db_session, customer_inn="7810000003")
    history(card, field_name="card_autofill", new_value="ИНН заказчика — 7810000003; регион — 78")
    found = _tender(db_session, customer_name=BRANCH)
    lookup.lookup_for_tender(db_session, found, search=lambda _q: [_hit('ПАО "РОССЕТИ ЦЕНТР"', "6901067107")])
    manual = _tender(db_session)
    update_tender(db_session, manual, {"customer_inn": "7810000004"}, actor=admin_user)

    assert lookup.inn_origin(db_session, empty_branch) == {
        "source": "none", "parent_name": "ПАО «Россети Центр»", "note": None, "by": None, "at": None,
    }
    assert lookup.inn_origin(db_session, platform)["source"] == "platform"
    assert lookup.inn_origin(db_session, card)["source"] == "card"
    by_site = lookup.inn_origin(db_session, found)
    assert (by_site["source"], by_site["parent_name"], by_site["note"]) == ("rusprofile", "ПАО «Россети Центр»", None)
    by_hand = lookup.inn_origin(db_session, manual)
    assert by_hand["source"] == "manual" and by_hand["by"] == (admin_user.full_name or admin_user.username)


def test_inn_origin_endpoint_404(client, admin_token):
    response = client.get(
        f"/tenders/{uuid.uuid4()}/customer-inn-origin", headers={"Authorization": f"Bearer {admin_token}"}
    )
    assert response.status_code == 404
