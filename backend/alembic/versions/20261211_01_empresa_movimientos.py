"""Empresa de cada movimiento (para separar por empresa el inventario a una fecha).

Los movimientos viejos se llenan con lo que se puede saber: la del rollo, la
del producto de la cotización, o la única empresa que tiene ese código.
"""

import sqlalchemy as sa
from alembic import op


revision = "20261211_01"
down_revision = "20261204_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("movimientos", sa.Column("empresa", sa.String(10), nullable=False, server_default=""))
    # 1. Movimientos de un rollo: la empresa del rollo.
    op.execute("""
        UPDATE movimientos SET empresa = COALESCE((SELECT r.empresa FROM rollos r WHERE r.id = movimientos.rollo_id), '')
        WHERE rollo_id IS NOT NULL
    """)
    # 2. Con número de cotización: la empresa del producto de ese código en la cotización (si es una sola).
    op.execute("""
        UPDATE movimientos SET empresa = (
            SELECT MIN(p.empresa) FROM apartado_items i
            JOIN apartados a ON a.id = i.apartado_id JOIN productos p ON p.id = i.producto_id
            WHERE a.numero_cotizacion = movimientos.cotizacion AND p.codigo = movimientos.producto_codigo)
        WHERE empresa = '' AND rollo_id IS NULL AND cotizacion <> '' AND (
            SELECT COUNT(DISTINCT p.empresa) FROM apartado_items i
            JOIN apartados a ON a.id = i.apartado_id JOIN productos p ON p.id = i.producto_id
            WHERE a.numero_cotizacion = movimientos.cotizacion AND p.codigo = movimientos.producto_codigo) = 1
    """)
    # 3. El código es de una sola empresa en todas las bodegas: esa.
    op.execute("""
        UPDATE movimientos SET empresa = (SELECT MIN(p.empresa) FROM productos p WHERE p.codigo = movimientos.producto_codigo)
        WHERE empresa = '' AND rollo_id IS NULL
          AND (SELECT COUNT(DISTINCT p.empresa) FROM productos p WHERE p.codigo = movimientos.producto_codigo) = 1
    """)


def downgrade() -> None:
    op.drop_column("movimientos", "empresa")
