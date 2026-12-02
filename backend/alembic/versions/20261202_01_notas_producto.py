"""Nota de Admin Inventario por código y bodega (ej. "2 dañadas")."""

import sqlalchemy as sa
from alembic import op


revision = "20261202_01"
down_revision = "20261130_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "notas_producto",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("bodega_id", sa.Integer(), sa.ForeignKey("bodegas.id"), nullable=False),
        sa.Column("codigo", sa.String(50), nullable=False),
        sa.Column("nota", sa.String(255), nullable=False),
        sa.Column("actualizado_por", sa.String(255), nullable=False, server_default=""),
        sa.Column("actualizado_en", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("bodega_id", "codigo", name="uq_notas_producto_bodega_codigo"),
    )


def downgrade() -> None:
    op.drop_table("notas_producto")
