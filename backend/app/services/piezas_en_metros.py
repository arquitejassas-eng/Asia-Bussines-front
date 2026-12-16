"""Caballetes y flanches de lámina de stock se cuentan en METROS (desde el
16-12-2026; antes por pieza): 70 caballetes de 3 m = 210 en el stock, en la
cotización, en Siigo (centímetros) y en la impresión. Lo que Planta produce
o convierte entra en piezas y aquí se pasa a metros. Los de UPVC siguen por
unidad (su familia es otra)."""

FAMILIAS_EN_METROS = ("CABALLETES", "FLANCHES")
LARGO_PIEZA = 3.0


def familia_en_metros(familia: str | None) -> bool:
    return (familia or "").strip().upper() in FAMILIAS_EN_METROS


def en_metros(producto) -> bool:
    return producto is not None and familia_en_metros(getattr(producto, "familia", ""))


def metros_de_piezas(piezas: float, largo: float | None) -> float:
    """Piezas de `largo` m (3 m si no se sabe) en metros."""
    return round(float(piezas) * float(largo or LARGO_PIEZA), 2)
