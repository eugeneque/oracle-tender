"""Фоновые задачи справочника не держат транзакцию, пока ждут сеть (16.12.2026, раздел 200
ARCHITECTURE.md).

Задача «Справочник продукции» (очередь каталога, обходы сайтов, сверка документов, реестры
допуска) ходит в ФГИС «Аршин», на сайты производителей и к моделям ИИ из той же сессии, что
читает и пишет каталог. Сессия SQLAlchemy открывает транзакцию первым же запросом, и до
`commit()` она так и висела «idle in transaction» — на стенде 36 минут подряд, пока ФГИС
отвечал таймаутами (`refresh_cards`, по 4,5 мин на карточку). Такая транзакция держит
соединение и блокировки таблиц, которые читала: миграция при обновлении (`ALTER TABLE`)
ждала бы её конца, а с записями внутри встали бы и правки этих строк из интерфейса — так
весь API и зависал на документах закупки (раздел 198).

Правило: внутри `released_during_network(db)` каждый выход в сеть (`before_network()` —
в `http_utils.fetch_with_retry`, клиентах моделей, прямых запросах шагов справочника)
сначала отпускает транзакцию сессии, **если в ней были только чтения**. Тогда `commit()`
данных не меняет, а загруженные объекты остаются как есть (`expire_on_commit` на это время
выключен), и код после запроса продолжает работать с ними без перечитывания.

Транзакцию с записями (сброшенными или ещё в сессии), с `FOR UPDATE` или во вложенной точке
сохранения гейт не трогает: фиксировать за вызывающий код его половину работы нельзя — он
мог рассчитывать откатить её целиком. Такие места в шагах справочника фиксируют каждую
позицию сами до обращения к сети; если где-то запись всё же доживает до запроса, в журнал
уходит предупреждение с местом вызова — по нему видно, что ещё нужно поправить.

Вне `released_during_network` гейт ничего не делает: запросы API и остальные задания
живут по своим правилам (документы закупки — раздел 198)."""

from __future__ import annotations

import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from loguru import logger
from sqlalchemy import event
from sqlalchemy.orm import ORMExecuteState, Session

_ACTIVE: ContextVar[Session | None] = ContextVar("network_gate_session", default=None)

# Отметка в `Session.info`: в текущей транзакции сессия уже писала (или брала блокировку
# строк). Снимается, когда корневая транзакция заканчивается (commit или rollback).
_WROTE_KEY = "network_gate_wrote"

# Места вызова, о которых уже предупредили: одно предупреждение на место за процесс.
_warned: set[str] = set()


def _mark_wrote(session: Session) -> None:
    session.info[_WROTE_KEY] = True


@event.listens_for(Session, "after_flush")
def _after_flush(session: Session, _flush_context) -> None:
    _mark_wrote(session)


@event.listens_for(Session, "do_orm_execute")
def _on_execute(state: ORMExecuteState) -> None:
    # INSERT/UPDATE/DELETE, текстовый SQL (неизвестно, что в нём) и SELECT … FOR UPDATE:
    # после любого из них отпускать транзакцию нельзя.
    if not state.is_select or getattr(state.statement, "_for_update_arg", None) is not None:
        _mark_wrote(state.session)


@event.listens_for(Session, "after_transaction_end")
def _after_transaction_end(session: Session, transaction) -> None:
    if transaction.parent is None:
        session.info.pop(_WROTE_KEY, None)


@contextmanager
def released_during_network(db: Session) -> Iterator[Session]:
    """Включить для сессии `db` отпускание транзакции перед запросами в сеть (в этом потоке
    и в вызванных из него функциях)."""

    token = _ACTIVE.set(db)
    try:
        yield db
    finally:
        _ACTIVE.reset(token)


def active_session() -> Session | None:
    return _ACTIVE.get()


def commit_keeping_objects(db: Session) -> None:
    """`commit()`, после которого загруженные объекты не устаревают: соединение уходит в пул,
    а код продолжает работать с теми же значениями без новых запросов к базе."""

    previous = db.expire_on_commit
    db.expire_on_commit = False
    try:
        db.commit()
    finally:
        db.expire_on_commit = previous


def _holds_writes(db: Session) -> bool:
    if db.new or db.dirty or db.deleted:
        return True
    return bool(db.info.get(_WROTE_KEY))


def before_network() -> None:
    """Вызывается перед каждым обращением к сети. Отпускает транзакцию сессии задачи, если
    это ничего не меняет в данных (см. докстринг модуля)."""

    db = _ACTIVE.get()
    if db is None or not db.in_transaction():
        return
    if db.in_nested_transaction() or _holds_writes(db):
        _warn_held(db)
        return
    commit_keeping_objects(db)


def _warn_held(db: Session) -> None:
    caller = _caller()
    if caller in _warned:
        return
    _warned.add(caller)
    reason = "точка сохранения" if db.in_nested_transaction() else "несохранённые записи"
    logger.warning(
        f"Запрос в сеть при открытой транзакции ({reason}): {caller}. Транзакция не отпущена — "
        "зафиксируйте позицию до обращения к сети (раздел 200 ARCHITECTURE.md)"
    )


def _caller() -> str:
    for frame in reversed(traceback.extract_stack()[:-3]):
        path = frame.filename.replace("\\", "/")
        if "/app/" not in path or path.endswith(("network_gate.py", "http_utils.py")):
            continue
        return f"{path.split('/app/', 1)[1]}:{frame.lineno} {frame.name}"
    return "?"
