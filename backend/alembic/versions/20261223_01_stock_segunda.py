"""Unidades de segunda en el mismo código: productos.stock_segunda,
apartado_items.de_segunda y movimientos.de_segunda."""

import sqlalchemy as sa
from alembic import op


revision = "20261223_01"
down_revision = "20261218_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("productos", sa.Column("stock_segunda", sa.Numeric(12, 2), nullable=False, server_default="0"))
    op.add_column("apartado_items", sa.Column("de_segunda", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("movimientos", sa.Column("de_segunda", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("movimientos", "de_segunda")
    op.drop_column("apartado_items", "de_segunda")
    op.drop_column("productos", "stock_segunda")
