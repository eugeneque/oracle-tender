"""Проверка данных «Рынка ПУ» по производителям (раздел 158): находит корни замечаний 07.12.2026 заранее."""

from __future__ import annotations

from app.services import meter_market_audit as audit

FOBOS = [
    ("G(4)", "Дополнительный интерфейс GSM (4G)"),
    ("M(n)", "Счётчик исполнения Дин-рейка с возможностью установки сменного модуля связи; n — номер модели корпуса"),
    ("W", "Модификация без радиомодема (нет символа W — счётчик с радиомодемом NB-Fi)"),
    ("L", "Наличие реле нагрузки"),
    ("I", "Наличие контроля силы переменного тока в нулевом проводе"),
    ("Q", "Показатели качества электроэнергии"),
    ("O", "Наличие оптического порта"),
    ("C", "Класс точности 1"),
    ("Модуль связи", "радиомодем LoRa"),  # код словами — не найти в обозначении
    ("R", "Дополнительный интерфейс"),  # о связи, но канал не назван
    ("M", "+mod"),  # перекрыт M(n)
]


def _data():
    def v(i, raw, cnt, **kw):
        return {"id": i, "type_id": 1, "raw": raw, "cnt": cnt, "mod_id": kw.pop("mod_id", 10), "mod": "ФОБОС 1",
                "interface_src": "rule", **kw}

    return {
        "types": [{"id": 1, "mit": "66753-17", "notation": "ФОБОС 1", "maker": "Телематические решения", "interface_codes": None},
                  {"id": 2, "mit": "1-00", "notation": "X", "maker": "Другой", "interface_codes": None}],
        "entries": [{"type_id": 1, "code": c, "meaning": m} for c, m in FOBOS],
        "variants": [
            v(1, "ФОБОС 1 230В 5(80)А IQOG(4)LM(1)-C", 500, interface="GSM, NB-Fi, mod", mod_interface="GSM и NB-Fi",
              mod_smart=True, mod_smart_src="manual", smart=False, smart_src="rule"),
            v(2, "ФОБОС 1 230В 5(80)А IQOG(4)LM1-C", 300, interface=None),  # «M1» без скобок
            v(3, "ФОБОС 1 230В 5(80)А IQOL-C", 200, interface="NB-Fi", mod_id=None),
        ],
    }


def test_audit_finds_roots_of_07_12_remarks():
    report = audit.audit(_data())
    by_kind = {}
    for f in report.findings:
        by_kind.setdefault(f.kind, []).append(f)
    assert [f.what for f in by_kind["manual_overrides_rule"]] == ["ФОБОС 1"]
    assert by_kind["manual_overrides_rule"][0].weight == 500
    assert [f.what for f in by_kind["code_ignored"]] == ["Модуль связи"]
    assert [f.what for f in by_kind["code_silent"]] == ["R"]
    assert "M(n)" in next(f.detail for f in by_kind["code_unused"] if f.what == "M")
    # «IQOG(4)LM1» — номер без скобок: с 08.12.2026 разбирается как M(n) (раздел 164), не «нерасшифрованная группа»
    assert not any(f.what == "IQOG(4)LM1" for f in by_kind.get("token_undecoded", []))
    assert [f.detail for f in by_kind["interface_nonstandard"]] == ["модификация: «GSM и NB-Fi»"]
    assert [f.what for f in by_kind["unmapped"]] == ["ФОБОС 1 230В 5(80)А IQOL-C"]
    # оптический порт — не канал отчёта, «нет символа W» — не молчащий код
    assert not any(f.what in {"O", "W"} for f in by_kind.get("code_silent", []))
    # значение, совпадающее с расшифровкой, не «изменится»
    assert not any(f.what.endswith("LM(1)-C") for f in by_kind.get("interface_will_change", []))


def test_audit_filters_maker_and_renders():
    report = audit.audit(_data(), maker="другой")
    assert report.findings == [] and list(report.makers) == ["Другой"]
    text = audit.render(audit.audit(_data()))
    assert "Телематические решения" in text and "Что делать:" in text


def test_audit_reads_live_database(db_session):
    data = audit.load_db(db_session.connection())
    assert set(data) == {"types", "entries", "variants"}
    audit.render(audit.audit(data))


def test_model_name_is_not_codes():
    """«АТОМ» в обозначении — название модели, а не A + T + O + M (проверка данных 07.12.2026, 337 тыс. поверок)."""

    from app.services import meter_market_code_decoder as decoder
    from app.services import meter_market_interface as iface

    entries = [("A", "Интерфейс RS-485"), ("T", "Интерфейс Bluetooth"), ("O", "Оптический порт"),
               ("M", "Интерфейс M-Bus"), ("P", "Интерфейс PLC"), ("G", "Интерфейс GSM")]
    raw = "АТОМ 1 R7.849.2.OP.QUVLF PL03"
    assert iface.decode_with_codebook(raw, decoder.codebook(entries), iface.CodeTable()).label == "RS, M-Bus, Bluetooth"
    book = decoder.codebook(entries, "АТОМ 1")
    assert iface.decode_with_codebook(raw, book, iface.CodeTable()).label == "PLC"
    assert decoder.model_names("AD13S, AD13A") == frozenset()  # с цифрами — не название, буквы бывают кодами


def test_unconfirmed_codebook_does_not_override_modification():
    from app.services import meter_market_interface as iface

    d = iface.Decision("RS, M-Bus, GSM, NB-IoT, LTE", "RS, M-Bus, GSM, NB-IoT, LTE", None, "по справочнику")
    label, review = iface.guard_against_modification(d, "RS, GSM", confirmed=False)
    assert label is None and "не проверена аналитиком" in review and "RS, GSM" in review
    assert iface.guard_against_modification(d, "RS, GSM", confirmed=True) == (d.label, None)
    # совпадение (в любом написании) и модификация без интерфейса — код применяется сразу
    same = iface.Decision("RS, GSM", "RS, GSM", None, "")
    assert iface.guard_against_modification(same, "GSM и RS", confirmed=False) == ("RS, GSM", None)
    assert iface.guard_against_modification(same, None, confirmed=False) == ("RS, GSM", None)
    assert iface.guard_against_modification(same, "н/д", confirmed=False) == ("RS, GSM", None)


def test_audit_models_confirmation_and_energomera():
    data = _data()
    data["types"][0]["confirmed"] = False
    data["variants"][0].update(interface=None, interface_src=None, mod_interface="NB-Fi")
    found = [f for f in audit.audit(data).findings if f.kind == "interface_review"]
    assert any("не проверена" in f.detail for f in found)
    data["types"][0]["confirmed"] = True
    assert not [f for f in audit.audit(data).findings if f.kind == "interface_review" and "не проверена" in f.detail]
