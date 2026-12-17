"""Alerta: rollo que termina con mucha merma, por revisar por Admin Inventario."""

import sqlalchemy as sa
from alembic import op


revision = "20261217_01"
down_revision = "20261216_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("rollos", sa.Column("merma_por_revisar", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("rollos", sa.Column("merma_revision", sa.String(500), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("rollos", "merma_revision")
    op.drop_column("rollos", "merma_por_revisar")
