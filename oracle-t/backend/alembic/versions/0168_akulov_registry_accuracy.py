"""Замечания Акулова 17.12.2026: тип СИ по виду букв, класс точности кодом (раздел 227).

* M2M-1S был привязан к типу 95882-25 «M2M-1С» (кириллическая «С» транслитерацией дала «s»), хотя
  есть тип 79474-20 «М2М-1 и М2М-1S», — и через тип получал запись ГИСП «M2M-1С». Привязка теперь
  при равной длине совпадения выбирает тип, дольше совпавший по виду букв
  (`si_type_linking._prefer_visual`); миграция перепривязывает такие модели
  (`si_type_linking.repair_transliterated_links`).
* «Класс точности: 8» у CE207 R7.849…, «7» у CE207 R10.749…, «Номинальное напряжение: 4» — модель
  записала код из обозначения. Код переводится по описанию типа («8 — 1/2», «4 — 230 В»), без
  перевода значение снимается (`fgis_description_ingest.repair_accuracy_codes`); подтверждённые
  человеком не трогаются.

Записи ПП 719 пересопоставит запуск после обновления: `registry_polling.MATCH_RULES_VERSION = 8`
(корпус Энергомеры, своя организация раньше контрактной, точное обозначение раньше похожего).

Revision ID: 0168_akulov_registry_accuracy
Revises: 0167_drop_platform_test_notices
Create Date: 2026-12-17
"""

from typing import Sequence, Union

from alembic import op
from sqlalchemy.orm import Session

revision: str = "0168_akulov_registry_accuracy"
down_revision: Union[str, None] = "0167_drop_platform_test_notices"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    from app.services import fgis_description_ingest, si_type_linking

    session = Session(bind=op.get_bind())
    si_type_linking.repair_transliterated_links(session)
    fgis_description_ingest.repair_accuracy_codes(session)
    session.flush()


def downgrade() -> None:
    # Данные: прежние ошибочные привязки и коды не восстанавливаются.
    pass
