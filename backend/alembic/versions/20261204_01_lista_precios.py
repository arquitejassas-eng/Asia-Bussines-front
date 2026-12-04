"""Lista de precios, permisos por cuenta y tipo de cliente de la cotización."""

import sqlalchemy as sa
from alembic import op


revision = "20261204_01"
down_revision = "20261202_03"
branch_labels = None
depends_on = None

# Categorías y espesores de la lista impresa, SIN precios: esa lista ya
# cambió; los precios los pone quien tenga el permiso. Sin precio no se revisa.
FILAS = [
    ("TEJA ARQUI-SUPER-MASTER", "32", 0.20), ("TEJA ARQUI-SUPER-MASTER", "31", 0.24),
    ("TEJA ARQUI-SUPER-MASTER", "31", 0.25), ("TEJA ARQUI-SUPER-MASTER", "30", 0.26),
    ("TEJA ARQUI-SUPER-MASTER", "30", 0.27), ("TEJA ARQUI-SUPER-MASTER", "30", 0.29),
    ("TEJA ARQUI-SUPER-MASTER", "28", 0.33), ("TEJA ARQUI-SUPER-MASTER", "28", 0.34),
    ("TEJA ARQUI-SUPER-MASTER", "26", 0.38), ("TEJA ARQUI-SUPER-MASTER", "26", 0.39),
    ("TEJA ARQUI-SUPER-MASTER", "24", 0.43), ("TEJA ARQUI-SUPER-MASTER", "24", 0.50),
    ("COLONIAL", "28", 0.33), ("COLONIAL", "28", 0.34), ("COLONIAL", "26", 0.38), ("COLONIAL", "26", 0.39),
    ("COLONIAL TERRACOTA TEXTURIZADO", "28", 0.33), ("COLONIAL TERRACOTA TEXTURIZADO", "26", 0.38),
    ("METALDECK NORMAL", "22", 0.68), ("METALDECK MANCHADA", "22", 0.68), ("METALDECK AZUL Y NEGRO", "22", 0.68),
    # UPVC: espesor en mm; en "calibre" va el detalle (colores, cresta).
    ("UPVC TEJA SUPERMIL", "Azul, roja", 2.3), ("UPVC TEJA SUPERMIL", "Blanca cresta alta", 2.0),
    ("UPVC TEJA SUPERMIL", "Blanca cresta alta", 2.5), ("UPVC TEJA ARQUITECTONICA", "Roja, blanca, verde", 1.5),
    ("UPVC TEJA COLONIAL", "Terracota", 1.8), ("UPVC CABALLETE COLONIAL", "Terracota", 1.8),
    ("UPVC CABALLETE LIMATESA", "Terracota", 1.8), ("UPVC CABALLETE SUPERMIL", "Blanco cresta alta", 2.0),
    ("UPVC CABALLETE SUPERMIL", "Blanco cresta alta", 2.5),
]


def upgrade() -> None:
    op.add_column("usuarios", sa.Column("permisos", sa.String(255), nullable=False, server_default=""))
    op.add_column("apartados", sa.Column("tipo_cliente", sa.String(20), nullable=False, server_default=""))
    tabla = op.create_table(
        "lista_precios",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("categoria", sa.String(60), nullable=False, index=True),
        sa.Column("calibre", sa.String(40), nullable=False, server_default=""),
        sa.Column("espesor", sa.Float(), nullable=False),
        sa.Column("precio_cliente_final", sa.Float(), nullable=True),
        sa.Column("precio_mayorista", sa.Float(), nullable=True),
        sa.Column("precio_exento", sa.Float(), nullable=True),
        sa.Column("actualizado_por", sa.String(150), nullable=False, server_default=""),
        sa.Column("fecha_actualizado", sa.DateTime(timezone=True), nullable=True),
        sa.Column("orden", sa.Integer(), nullable=False, server_default="0"),
    )
    op.bulk_insert(tabla, [{"categoria": c, "calibre": cal, "espesor": e, "orden": 0} for c, cal, e in FILAS])


def downgrade() -> None:
    op.drop_table("lista_precios")
    op.drop_column("apartados", "tipo_cliente")
    op.drop_column("usuarios", "permisos")
