"""Posición de cada línea de la cotización (insertar un producto en la mitad)."""

import sqlalchemy as sa
from alembic import op


revision = "20261202_03"
down_revision = "20261202_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("apartado_items", sa.Column("orden", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("apartado_items", "orden")
