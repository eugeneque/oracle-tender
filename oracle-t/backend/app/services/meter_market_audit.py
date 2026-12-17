"""«Рынок ПУ»: проверка данных производителя до того, как их увидит аналитик (07.12.2026, раздел 158).

Замечания 07.12.2026 по МИРТЕК и ФОБОС (раздел 157) были не про одну строку — у каждого был общий корень:
код в «Расшифровке кодов» заведён, но молча не применяется; ручное решение у модификации перекрывает
правило по коду у всех её обозначений; один и тот же интерфейс записан по-разному. Такие вещи у остальных
производителей всплывут так же, поэтому их надо искать заранее, а не по скриншотам.

Проверка ничего не меняет в базе: читает типы отчёта, «Расшифровку кодов», таблицы кодов интерфейса и
обозначения с числом поверок и пишет перечень находок по производителям — с весом в поверках, чтобы
начинать с того, что заметно в отчёте. Источник — живая база или JSON-выгрузка `DUMP_SQL` (тот же формат):
выгрузку можно разобрать вне сервера.

    python -m app.services.meter_market_audit                       # по живой базе, все производители
    python -m app.services.meter_market_audit --maker "Энергомера"  # один производитель
    python -m app.services.meter_market_audit --json dump.json --out report.txt
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text

from app.services import meter_market_code_decoder as codes
from app.services import meter_market_interface as iface
from app.services.meter_market_normalize import canonical_interface

# Тот же запрос — и в выгрузку `psql -At`, и в проверку по живой базе: формат один.
DUMP_SQL = """
select json_build_object(
 'types', (select json_agg(json_build_object('id', t.id, 'mit', t.mit_number, 'notation', t.notation, 'maker', f.name,
            'interface_codes', t.interface_codes, 'confirmed', t.codes_confirmed))
           from meter_market_types t left join meter_market_manufacturers f on f.id = t.manufacturer_id where t.in_report),
 'entries', (select json_agg(json_build_object('type_id', e.type_id, 'code', e.code, 'meaning', e.meaning))
             from meter_market_code_entries e join meter_market_types t on t.id = e.type_id where t.in_report),
 'variants', (select json_agg(json_build_object('id', v.id, 'type_id', v.type_id, 'raw', v.raw,
            'mod_id', m.id, 'mod', m.name,
            'mod_interface', m.interface, 'mod_design', m.design, 'mod_smart', m.smart_890, 'mod_smart_src', m.smart_890_source,
            'in_rpp', m.in_rpp, 'interface', v.interface, 'interface_src', v.interface_source,
            'interface_review', v.interface_review, 'design', v.design,
            'phase', v.phase, 'smart', v.smart_890, 'smart_src', v.smart_890_source, 'smart_note', v.smart_890_note,
            'cnt', (select coalesce(sum(count), 0) from meter_verification_monthly where variant_id = v.id)))
           from meter_market_variants v join meter_market_types t on t.id = v.type_id and t.in_report
           left join meter_market_modifications m on m.id = v.modification_id where v.excluded_reason is null)
)
"""

# Похоже на код условного обозначения: латиница с цифрами/скобками, не напряжение, не ток, не год.
_CODE_LIKE = re.compile(r"^(?=.*[A-Z])[A-Z0-9()/]{2,12}$")
_NOT_CODE = re.compile(r"^\d+(\(\d+(/\d+)?\))?A?$|^\d+V$|^\d+(\.\d+)?B$|^(19|20)\d\d$|^\d+HZ$|^\(?\d{4}\)?$")
# Значение кода говорит о связи, а каналов из него не вышло — расшифровка не сработает.
_TALKS_INTERFACE = re.compile(r"интерфейс|модем|радио|связ|GSM|GPRS|RS-?\d|PLC|ZigBee|LoRa|NB|Wi-?Fi|Ethernet|Bluetooth", re.I)
_NEGATIVE = re.compile(r"(?<!\w)без\s|нет\s+символа|отсутств", re.I)


@dataclass
class Finding:
    kind: str  # ключ из KINDS
    maker: str
    mit: str
    what: str  # о чём находка (код, обозначение, модификация)
    detail: str
    weight: int = 0  # поверок за всё время, на которые влияет


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    makers: dict[str, dict[str, int]] = field(default_factory=dict)  # производитель → сводные числа

    def add(self, *args, **kwargs) -> None:
        self.findings.append(Finding(*args, **kwargs))


# Порядок разделов отчёта и что с находкой делать. Текст — для аналитика, без внутренних терминов.
KINDS: dict[str, tuple[str, str]] = {
    "manual_overrides_rule": (
        "Ручное ПП 890 модификации перекрывает правило по коду обозначений (как W9)",
        "Открыть обозначение → «ПП 890» → в окне видно, кого заденет. Если решение модификации ошибочно — "
        "«Вернуть автоматическое», при необходимости поставить решение отдельным обозначениям.",
    ),
    "code_ignored": (
        "Код в «Расшифровке кодов» не применяется",
        "Код записан так, что его нельзя найти в обозначении (русские слова в поле «Код», пусто и т. п.). "
        "Переписать код буквами/цифрами как в обозначении; проверить в «Проверка: как читаются обозначения».",
    ),
    "code_silent": (
        "Код говорит о связи, но канал из значения не распознан",
        "Назвать канал словами из списка: RS-485, GSM, NB-IoT, NB-Fi, LTE, LoRaWAN, ZigBee, Bluetooth, Wi-Fi, "
        "Ethernet, PLC, CAN, M-Bus, USB, «радиоинтерфейс 433/868 МГц» или «mod».",
    ),
    "code_unused": (
        "Код заведён, но ни в одном обозначении не встретился",
        "Обычно опечатка или другая запись кода (кириллица/латиница, «G(4)» против «G/4», лишний пробел). "
        "Сверить с обозначениями в «Проверке».",
    ),
    "token_undecoded": (
        "Похожий на код фрагмент обозначения не расшифрован",
        "Фрагмент стоит рядом с расшифрованными кодами, но в справочнике его нет или он не раскладывается "
        "на коды целиком — интерфейс/исполнение по нему не определяются. Добавить код в «Расшифровку кодов».",
    ),
    "interface_review": (
        "Интерфейс обозначения ждёт решения («На согласование»)",
        "Решить на вкладке «На согласование» или уточнить код в справочнике.",
    ),
    "interface_will_change": (
        "Интерфейс изменится при пересчёте по справочнику",
        "Сохранённое значение расходится с тем, что даёт текущий справочник — справочник правили после "
        "последнего пересчёта. Пересчитать («Расшифровать заново») и проверить итог.",
    ),
    "design_conflict": (
        "Коды обозначения противоречат друг другу по исполнению",
        "Два кода дают разное исполнение (DIN/шкаф/сплит). Уточнить значения кодов в справочнике.",
    ),
    "interface_nonstandard": (
        "Интерфейс записан не из единого списка",
        "Срез «Интерфейс» разъедется на разные строки. Переписать значение каналами из единого списка.",
    ),
    "smart_nodata": (
        "ПП 890 не определён («н/д») у заметных обозначений",
        "Решить у модификации или обозначения в окне ПП 890.",
    ),
    "unmapped": (
        "Обозначения без модификации",
        "Поверки не попадают ни в одну модификацию: «Переразметить» или привязать вручную.",
    ),
}


def load_dump(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        content = fh.read().strip()
    return json.loads(content)


def load_db(conn) -> dict[str, Any]:
    return conn.execute(text(DUMP_SQL)).scalar()


def _tokens(raw: str, book: codes.Codebook) -> list[tuple[codes.Group, bool]]:
    """Группы обозначения и признак «похоже на код, но не расшифровано»."""

    groups = codes.groups(raw, book)
    decoded = [bool(g.codes) for g in groups]
    out = []
    for i, g in enumerate(groups):
        # рядом с расшифрованным кодом — или в обозначении не расшифровано вообще ничего (самый тихий случай:
        # «IQOG(4)LM1-C» с «M1» вместо «M(1)» теряет всю группу, а с ней интерфейс и исполнение)
        near = (i > 0 and decoded[i - 1]) or (i + 1 < len(groups) and decoded[i + 1]) or not any(decoded)
        # «Нет» в «Нет модификации» после замены похожих букв — «HET»: кода без единой латинской буквы нет
        latin = re.search(r"[A-Za-z]", (raw or "")[g.start:g.start + len(g.text)]) is not None
        # название модели и отметка протокола («CE207», «107S», «SPDS») — не коды: разбор так и читает их, это не находка
        # (17.12.2026, раздел 213: такие группы занимали верх отчёта миллионами поверок)
        named = g.text in book.names or codes._model_word(g.text, book) or codes._protocol_word(g.text, book)
        suspicious = (
            not g.codes and near and latin and not named
            and _CODE_LIKE.match(g.text) is not None and _NOT_CODE.match(g.text) is None
        )
        out.append((g, suspicious))
    return out


def _nonstandard(value: str | None) -> bool:
    if not value or value == iface.NO_INTERFACE:
        return False
    parts = [p.strip() for p in value.split(",")]
    return canonical_interface(value) != value or any(p not in iface.ORDER and p != "mod" for p in parts)


def audit(data: dict[str, Any], *, maker: str | None = None, min_weight: int = 20) -> Report:
    types = {t["id"]: t for t in data.get("types") or []}
    if maker:
        types = {k: t for k, t in types.items() if (t.get("maker") or "").lower() == maker.lower()}
    entries: dict[int, list[tuple[str, str]]] = defaultdict(list)
    for e in data.get("entries") or []:
        if e["type_id"] in types:
            entries[e["type_id"]].append((e["code"], e["meaning"]))
    variants: dict[int, list[dict]] = defaultdict(list)
    for v in data.get("variants") or []:
        if v["type_id"] in types:
            variants[v["type_id"]].append(v)

    report = Report()
    by_mod: dict[int, list[dict]] = defaultdict(list)
    for type_id, t in sorted(types.items(), key=lambda kv: (kv[1].get("maker") or "", kv[1]["mit"])):
        who, mit = t.get("maker") or "без производителя", t["mit"]
        stats = report.makers.setdefault(who, defaultdict(int))
        stats["types"] += 1
        book = codes.codebook(entries.get(type_id, []), t.get("notation"))
        confirmed = bool(t.get("confirmed")) or bool((t.get("interface_codes") or "").strip())
        table = iface.parse_table(t.get("interface_codes"))
        parsed = {c.code: c for c in book.codes}
        used: set[str] = set()
        undecoded: dict[str, list[int, str]] = {}
        for v in variants.get(type_id, []):
            cnt = int(v.get("cnt") or 0)
            stats["variants"] += 1
            stats["verifications"] += cnt
            if v.get("mod_id"):
                by_mod[v["mod_id"]].append(v | {"_maker": who, "_mit": mit})
            elif cnt >= min_weight:
                report.add("unmapped", who, mit, v["raw"], "обозначение не привязано к модификации", cnt)
            if book:
                for g, suspicious in _tokens(v["raw"], book):
                    used.update(c.code for c in g.codes)
                    if suspicious:
                        slot = undecoded.setdefault(g.text, [0, v["raw"]])
                        slot[0] += cnt
                design, _ = codes.attributes(v["raw"], book)
                if design and design.value is None and cnt >= min_weight:
                    report.add("design_conflict", who, mit, v["raw"], design.note, cnt)
            # интерфейс — тем же порядком, что `apply_interface_codes` (+ правила Энергомеры), только без записи
            if v.get("interface_src") != "manual" and (book or table or who == "Энергомера"):
                # своих записей аналитика в слепке нет — без них проверка строже отчёта, не мягче (раздел 190)
                verdict = iface.decide(v["raw"], book or None, table, v.get("mod_interface"), confirmed=confirmed,
                                       energomera=who == iface.ENERGOMERA)
                new, review = (verdict.label, verdict.review) if verdict else (None, None)
                stored = v.get("interface") if v.get("interface_src") == "rule" else None
                if review and cnt >= min_weight:
                    report.add("interface_review", who, mit, v["raw"], review, cnt)
                elif (stored or None) != (new or None) and not (
                    stored and new and canonical_interface(stored) == new
                ) and cnt >= min_weight:
                    report.add("interface_will_change", who, mit, v["raw"],
                               f"сейчас «{stored or '— (берётся модификация)'}» → станет «{new or '— (модификация)'}»", cnt)
            if v.get("interface_src") == "manual" and _nonstandard(v.get("interface")):
                report.add("interface_nonstandard", who, mit, v["raw"], f"обозначение (ручное): «{v['interface']}»", cnt)
        for code, meaning in entries.get(type_id, []):
            c = parsed.get(code.strip())
            if c is None:
                if not code.strip().startswith("(") and code.strip() not in {"n", "n×", "nx"}:
                    report.add("code_ignored", who, mit, code, meaning)
                continue
            if not c.interface and not c.absence and not c.design and not c.phase \
                    and _TALKS_INTERFACE.search(meaning) and not _NEGATIVE.search(meaning):
                report.add("code_silent", who, mit, code, meaning)
            if book and variants.get(type_id) and code.strip() not in used:
                key = codes.normalize(code.strip())
                cover = next((o.code for o in book.codes if o is not c and o.pattern.fullmatch(key)), None)
                note = f" (в обозначениях его читает код «{cover}»)" if cover else ""
                report.add("code_unused", who, mit, code, meaning + note)
        for token, (cnt, example) in undecoded.items():
            if cnt >= min_weight:
                report.add("token_undecoded", who, mit, token, f"например «{example}»", cnt)

    seen_mods: set[int] = set()
    for mod_id, rows in by_mod.items():
        first = rows[0]
        who, mit = first["_maker"], first["_mit"]
        total = sum(int(r.get("cnt") or 0) for r in rows)
        if mod_id not in seen_mods and _nonstandard(first.get("mod_interface")):
            seen_mods.add(mod_id)
            report.add("interface_nonstandard", who, mit, first["mod"], f"модификация: «{first['mod_interface']}»", total)
        if first.get("mod_smart_src") == "manual":
            hidden = [r for r in rows if r.get("smart_src") == "rule" and r.get("smart") is not None
                      and r["smart"] != first.get("mod_smart")]
            if hidden:
                weight = sum(int(r.get("cnt") or 0) for r in hidden)
                sample = "; ".join(f"«{r['raw']}» по коду {'да' if r['smart'] else 'нет'}" for r in hidden[:3])
                report.add(
                    "manual_overrides_rule", who, mit, first["mod"],
                    f"у модификации вручную «{'да' if first['mod_smart'] else 'нет'}», а правило по коду у "
                    f"{len(hidden)} обозн. говорит другое: {sample}", weight,
                )
        smart_known = [r for r in rows if r.get("smart") is not None or r.get("mod_smart") is not None]
        if not smart_known and total >= min_weight * 5:
            report.add("smart_nodata", who, mit, first["mod"], f"{len(rows)} обозн. без ПП 890", total)
    return report


def render(report: Report) -> str:
    lines = ["Проверка данных «Рынка ПУ» по производителям", ""]
    per_maker: dict[str, list[Finding]] = defaultdict(list)
    for f in report.findings:
        per_maker[f.maker].append(f)
    lines.append("Сводка (находок по видам):")
    for who in sorted(report.makers):
        found = per_maker.get(who, [])
        kinds = defaultdict(int)
        for f in found:
            kinds[f.kind] += 1
        s = report.makers[who]
        summary = ", ".join(f"{KINDS[k][0].split(' (')[0].lower()}: {n}" for k, n in kinds.items()) or "ничего"
        lines.append(f"  {who} — типов {s['types']}, обозначений {s['variants']}, поверок {s['verifications']}: {summary}")
    for who in sorted(per_maker):
        lines += ["", "=" * 100, who, "=" * 100]
        for kind, (title, advice) in KINDS.items():
            found = sorted((f for f in per_maker[who] if f.kind == kind), key=lambda f: -f.weight)
            if not found:
                continue
            lines += ["", f"■ {title} — {len(found)}", f"  Что делать: {advice}"]
            for f in found[:40]:
                weight = f" [{f.weight} пов.]" if f.weight else ""
                lines.append(f"  · {f.mit} | {f.what}{weight} — {f.detail}")
            if len(found) > 40:
                lines.append(f"  … и ещё {len(found) - 40}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Проверка данных «Рынка ПУ» (ничего не меняет в базе)")
    parser.add_argument("--json", help="JSON-выгрузка (DUMP_SQL) вместо живой базы")
    parser.add_argument("--maker", help="только этот производитель (как в справочнике производителей)")
    parser.add_argument("--min", type=int, default=20, help="порог поверок для находок по обозначениям (20)")
    parser.add_argument("--out", help="записать отчёт в файл (иначе — на экран)")
    parser.add_argument("--dump", help="сохранить JSON-выгрузку живой базы в файл (для разбора вне сервера)")
    args = parser.parse_args(argv)
    if args.json:
        data = load_dump(args.json)
    else:
        from app.db.session import engine

        with engine.connect() as conn:
            data = load_db(conn)
        if args.dump:
            with open(args.dump, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False)
    text_report = render(audit(data, maker=args.maker, min_weight=args.min))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text_report)
        print(f"Отчёт: {args.out}")
    else:
        sys.stdout.write(text_report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
