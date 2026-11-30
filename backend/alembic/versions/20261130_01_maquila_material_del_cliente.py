"""Fabricación con material del cliente (maquila): la cotización lo dice y
cada rollo que trae el cliente queda amarrado a ella."""

import sqlalchemy as sa
from alembic import op


revision = "20261130_01"
down_revision = "20261127_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("apartados", sa.Column("maquila", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("rollos", sa.Column("maquila_apartado_id", sa.Integer(), sa.ForeignKey("apartados.id"), nullable=True))
    op.create_index("ix_rollos_maquila_apartado_id", "rollos", ["maquila_apartado_id"])


def downgrade() -> None:
    op.drop_index("ix_rollos_maquila_apartado_id", table_name="rollos")
    op.drop_column("rollos", "maquila_apartado_id")
    op.drop_column("apartados", "maquila")
