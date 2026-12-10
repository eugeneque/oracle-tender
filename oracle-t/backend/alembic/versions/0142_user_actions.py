"""Действия пользователей и последний заход (10.12.2026, раздел 181).

- `user_actions` — лента «Последние действия», сетка активности за год и тепловая карта на
  «Пользователях». Журнал `logs` для этого не годится: он чистится через 180 дней и пишет каждое
  обращение к API, а здесь — только то, что человек сделал руками (`user_activity_rules`).
- `users.last_seen_at` — «Последний заход» в списке пользователей и на странице пользователя.

История переносится из журнала теми же правилами, что пишут новые записи: изменения (`http`,
успешные), входы (`auth/login:*`) и выгрузку тендеров в Excel (`export`) — GET-запросы журнал не
писал, выгрузка писалась отдельно. Последний заход — самая поздняя запись пользователя в журнале.

Revision ID: 0142_user_actions
Revises: 0141_tenders_search_keys
Create Date: 2026-12-10
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0142_user_actions"
down_revision: Union[str, None] = "0141_tenders_search_keys"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "user_actions",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("action", sa.String(60), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("tender_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("details", sa.Text(), nullable=True),
    )
    op.create_index("ix_user_actions_user_created", "user_actions", ["user_id", "created_at"])
    op.create_index("ix_user_actions_created_at", "user_actions", ["created_at"])
    op.add_column("users", sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True))

    bind = op.get_bind()
    bind.execute(
        sa.text(
            "UPDATE users u SET last_seen_at = l.last FROM ("
            " SELECT user_id, max(timestamp) AS last FROM logs WHERE user_id IS NOT NULL GROUP BY user_id"
            ") l WHERE l.user_id = u.id"
        )
    )

    from app.services.user_activity_rules import classify

    rows = bind.execute(
        sa.text(
            "SELECT l.user_id, l.timestamp, l.component, l.action, l.result FROM logs l"
            " JOIN users u ON u.id = l.user_id"
            " WHERE (l.component = 'http' AND l.result ~ '^[123]')"
            "    OR (l.component = 'auth' AND l.action LIKE 'login:%' AND l.result = 'success')"
            "    OR (l.component = 'export' AND l.action LIKE 'export_tenders_xlsx%')"
            " ORDER BY l.timestamp"
        )
    ).all()
    batch: list[dict] = []
    for row in rows:
        if row.component == "auth":
            item = {"action": "auth.login", "kind": "login", "tender_id": None, "details": None}
        elif row.component == "export":
            item = {"action": "export.tenders", "kind": "export", "tender_id": None, "details": None}
        else:
            method, _, path = row.action.partition(" ")
            found = classify(method, path)
            if found is None:
                continue
            item = {"action": found.key, "kind": found.kind, "tender_id": found.tender_id, "details": found.details}
        batch.append({"user_id": row.user_id, "created_at": row.timestamp, **item})
    if batch:
        bind.execute(
            sa.text(
                "INSERT INTO user_actions (user_id, created_at, action, kind, tender_id, details)"
                " VALUES (:user_id, :created_at, :action, :kind, CAST(:tender_id AS uuid), :details)"
            ),
            batch,
        )


def downgrade() -> None:
    op.drop_column("users", "last_seen_at")
    op.drop_index("ix_user_actions_created_at", table_name="user_actions")
    op.drop_index("ix_user_actions_user_created", table_name="user_actions")
    op.drop_table("user_actions")
