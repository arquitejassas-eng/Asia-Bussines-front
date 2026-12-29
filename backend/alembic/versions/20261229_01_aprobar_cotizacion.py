"""Aprobación antes de producción: apartados.aprobada_por y aprobada_en."""

import sqlalchemy as sa
from alembic import op


revision = "20261229_01"
down_revision = "20261223_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("apartados", sa.Column("aprobada_por", sa.String(150), nullable=False, server_default=""))
    op.add_column("apartados", sa.Column("aprobada_en", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("apartados", "aprobada_en")
    op.drop_column("apartados", "aprobada_por")
