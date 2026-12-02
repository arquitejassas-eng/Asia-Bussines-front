"""Nota de Admin Inventario en cada rollo (ej. "espichado")."""

import sqlalchemy as sa
from alembic import op


revision = "20261202_02"
down_revision = "20261202_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("rollos", sa.Column("nota", sa.String(255), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("rollos", "nota")
