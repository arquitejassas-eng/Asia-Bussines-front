"""Revisar código: «¿Fuiste tú?» en los ajustes de stock (respuesta de Admin Inventario)."""

import sqlalchemy as sa
from alembic import op


revision = "20261218_01"
down_revision = "20261217_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("movimientos", sa.Column("confirmacion", sa.String(10), nullable=False, server_default=""))
    op.add_column("movimientos", sa.Column("confirmado_por", sa.String(150), nullable=False, server_default=""))
    op.add_column("movimientos", sa.Column("fecha_confirmado", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("movimientos", "fecha_confirmado")
    op.drop_column("movimientos", "confirmado_por")
    op.drop_column("movimientos", "confirmacion")
