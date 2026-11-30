"""ИНН заказчика из структурированных данных площадки и карточки ЕИС."""

from __future__ import annotations

import re
from typing import Any


def normalize_customer_inn(value: Any) -> str | None:
    """ИНН — только 10 или 12 цифр; реквизит другого формата не исправляем и не угадываем."""

    if value is None:
        return None
    digits = re.sub(r"\D", "", str(value))
    return digits if len(digits) in (10, 12) else None


def customer_inn_from_card(payload: dict | None) -> str | None:
    """Сначала ИНН из раздела заказчика, затем из остальных разделов карточки.

    Подпись «ИНН:» встречается у реквизитов, свёрстанных не как обычное поле. Поиск по
    названию организации здесь намеренно отсутствует: филиалы могут иметь одинаковые имена,
    а в Bitrix24 реквизит является ключом компании.
    """

    candidates: list[tuple[int, str]] = []
    for section in (payload or {}).get("sections", []) or []:
        title = str(section.get("title") or "").lower()
        for field in section.get("fields", []) or []:
            if not isinstance(field, (list, tuple)) or len(field) < 2:
                continue
            label = re.sub(r"\s+", " ", str(field[0])).strip().rstrip(":").strip().upper()
            if label != "ИНН":
                continue
            inn = normalize_customer_inn(field[1])
            if inn:
                candidates.append((0 if "заказчик" in title else 1, inn))
    return min(candidates)[1] if candidates else None
