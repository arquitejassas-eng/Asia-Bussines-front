"""Autorizar despacho: apartados.despacho_autorizado_por y despacho_autorizado_en."""

import sqlalchemy as sa
from alembic import op


revision = "20261229_02"
down_revision = "20261229_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("apartados", sa.Column("despacho_autorizado_por", sa.String(150), nullable=False, server_default=""))
    op.add_column("apartados", sa.Column("despacho_autorizado_en", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("apartados", "despacho_autorizado_en")
    op.drop_column("apartados", "despacho_autorizado_por")
