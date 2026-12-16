"""Segunda hoja de la lista de precios: canales, flanches, fibra, perfiles, tornillos, otros y rollos por kilo (sin precios)."""

import sqlalchemy as sa
from alembic import op


revision = "20261216_01"
down_revision = "20261211_01"
branch_labels = None
depends_on = None

# (categoría, calibre o detalle, espesor; 0 = no aplica)
FILAS = [
    ("CANAL DESARROLLO 40", "26", 0.38), ("CANAL DESARROLLO 40", "24", 0.43),
    ("CANAL DESARROLLO 60", "26", 0.38), ("CANAL DESARROLLO 60", "24", 0.43),
    ("FLANCHE DESARROLLO 24", "30", 0.27), ("FLANCHE DESARROLLO 24", "30", 0.29),
    ("FLANCHE DESARROLLO 24", "28", 0.33), ("FLANCHE DESARROLLO 24", "28", 0.34),
    ("FLANCHE DESARROLLO 24", "26", 0.38),
    ("FIBRA DE VIDRIO", "", 0),
    ("PERFIL", "4X8 CAL 18", 0), ("PERFIL", "4X8 CAL 16", 0), ("PERFIL", "2X1 CAL 18", 0),
    ("PERFIL", "10X10 CAL 14", 0), ("PERFIL", "10X10 CAL 16", 0), ("PERFIL", "120X60 CAL 16", 0),
    ("TORNILLO", "1", 0), ("TORNILLO", "1 1/2", 0), ("TORNILLO", "2", 0), ("TORNILLO", "2 1/2", 0),
    ("OTROS", "AMARRE", 0), ("OTROS", "COPA IMANTADA", 0), ("OTROS", "SOSCO", 0), ("OTROS", "TAPA", 0),
    ("ROLLO AZUL-ROJO", "31", 0.24), ("ROLLO AZUL-ROJO", "31", 0.25), ("ROLLO AZUL-ROJO", "30", 0.27),
    ("ROLLO", "28", 0.33), ("ROLLO TERRACOTA TEXTURIZADO", "28", 0.33),
]


def upgrade() -> None:
    tabla = sa.table("lista_precios", sa.column("categoria", sa.String), sa.column("calibre", sa.String),
                     sa.column("espesor", sa.Float), sa.column("orden", sa.Integer), sa.column("actualizado_por", sa.String))
    op.bulk_insert(tabla, [{"categoria": c, "calibre": cal, "espesor": e, "orden": 0, "actualizado_por": ""} for c, cal, e in FILAS])


def downgrade() -> None:
    nombres = sorted({c for c, _, _ in FILAS})
    op.execute(sa.text("DELETE FROM lista_precios WHERE categoria IN :c").bindparams(sa.bindparam("c", expanding=True, value=nombres)))
