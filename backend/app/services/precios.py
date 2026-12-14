"""Lista de precios y revisión de la cotización contra ella.

La lista dice cuánto paga el cliente por METRO de teja según la categoría,
el espesor y el tipo de cliente (cliente final, mayorista, exento). Al
guardar una cotización con tipo de cliente, cada línea de lámina por
producir que cae en una categoría de la lista no puede quedar por debajo.
Misma regla en src/Utils/precios.ts (el formulario avisa antes de guardar).

Qué categoría es una línea (solo POR_ROLLO, tipo teja, no rollo completo):
- código MD... -> METALDECK (MANCHADA / AZUL Y NEGRO si la descripción lo dice);
- modelo COLONIAL -> COLONIAL, o COLONIAL TERRACOTA TEXTURIZADO si el
  código es de color T o la descripción dice terracota/texturizado;
- lo demás (ARQUITECTONICA, SUPERMIL, MASTERMIL o sin modelo escrito) -> TEJA ARQUI-SUPER-MASTER.
UPVC (producto de stock): por el código, UT = teja / UC = caballete y la
letra que sigue es el modelo (A arquitectónica, S supermil, C colonial, L
limatesa); el espesor en mm sale del calibre del producto ("1,8mm"). Los
metros: cantidad × largo (el corte, el del producto o el del código
"-11,80"); un caballete sin largo se vende por metro (cantidad = metros).
Lo demás (caballetes y flanches de lámina, lámina lisa, capuchones, otros
productos de stock) no se revisa.

Lo que paga el cliente por metro = precio sin IVA por unidad de Siigo ×
cantidad de Siigo (+ IVA si la cotización lo lleva) ÷ (cantidad × medida).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.apartado import ModalidadApartado
from app.models.precio import PrecioLista
from app.models.producto import Producto
from app.services.clasificacion import normalizar_texto
from app.services.modelos_teja import modelo_en_descripcion

CATEGORIAS = (
    "TEJA ARQUI-SUPER-MASTER",
    "COLONIAL",
    "COLONIAL TERRACOTA TEXTURIZADO",
    "METALDECK NORMAL",
    "METALDECK MANCHADA",
    "METALDECK AZUL Y NEGRO",
    "UPVC TEJA SUPERMIL",
    "UPVC TEJA ARQUITECTONICA",
    "UPVC TEJA COLONIAL",
    "UPVC CABALLETE COLONIAL",
    "UPVC CABALLETE LIMATESA",
    "UPVC CABALLETE SUPERMIL",
)
TIPOS_CLIENTE = {"cliente_final": "cliente final", "mayorista": "mayorista", "exento": "exento"}
CAMPO_POR_TIPO = {"cliente_final": "precio_cliente_final", "mayorista": "precio_mayorista", "exento": "precio_exento"}
IVA = 0.19
# Por redondeo del precio por kilo/centímetro: menos de un peso por metro no cuenta.
TOLERANCIA = 1.0

_ESPESOR = re.compile(r",(\d+)$")


def espesor_de_codigo(codigo: str | None) -> float | None:
    """LR30020,27 -> 0.27; MD0,68 -> 0.68."""
    m = _ESPESOR.search((codigo or "").strip())
    return float(f"0.{m.group(1)}") if m else None


def categoria_de_linea(modalidad: str, codigo: str | None, descripcion: str | None,
                       tipo_producto: str | None, rollo_id: int | None) -> str:
    if modalidad != ModalidadApartado.POR_ROLLO or rollo_id or (tipo_producto or ""):
        return ""
    codigo = (codigo or "").strip().upper()
    texto = normalizar_texto(descripcion).upper()
    if codigo.startswith("MD"):
        if "MANCHAD" in texto:
            return "METALDECK MANCHADA"
        if "AZUL" in texto and "NEGRO" in texto:
            return "METALDECK AZUL Y NEGRO"
        return "METALDECK NORMAL"
    modelo = modelo_en_descripcion(descripcion)
    if modelo == "COLONIAL":
        terracota = (len(codigo) > 1 and codigo[0] == "L" and codigo[1] == "T") or "TERRACOTA" in texto or "TEXTURIZ" in texto
        return "COLONIAL TERRACOTA TEXTURIZADO" if terracota else "COLONIAL"
    # Sin modelo escrito (o con otro): se revisa como Arqui-Super-Master, para que no se escape sin revisar.
    return "TEJA ARQUI-SUPER-MASTER"


_UPVC_CODIGO = re.compile(r"^U([TC])([ASCL])")
_MODELO_UPVC = {"A": "ARQUITECTONICA", "S": "SUPERMIL", "C": "COLONIAL", "L": "LIMATESA"}
_MM = re.compile(r"(\d+(?:[.,]\d+)?)")
_LARGO_CODIGO = re.compile(r"-(\d+(?:,\d+)?)")


def categoria_upvc(codigo: str | None, descripcion: str | None) -> str:
    """UTCT-6,13 -> UPVC TEJA COLONIAL; UCLT -> UPVC CABALLETE LIMATESA. "" si no es UPVC de la lista."""
    codigo = (codigo or "").strip().upper()
    texto = normalizar_texto(descripcion).upper()
    m = _UPVC_CODIGO.match(codigo)
    if m:
        tipo, modelo = ("TEJA" if m.group(1) == "T" else "CABALLETE"), _MODELO_UPVC[m.group(2)]
    elif "UPVC" in texto and ("TEJA" in texto or "CABALLETE" in texto):
        tipo = "TEJA" if "TEJA" in texto else "CABALLETE"
        modelo = "LIMATESA" if "LIMAT" in texto else (modelo_en_descripcion(descripcion) or "")
    else:
        return ""
    categoria = f"UPVC {tipo} {modelo}"
    return categoria if categoria in CATEGORIAS else ""


def espesor_mm(calibre: str | None, codigo: str | None) -> float | None:
    """"1,8mm" -> 1.8; sin número en el calibre, el del código "(2,0)"."""
    for texto in (calibre or "", (re.search(r"\(([\d,]+)\)", codigo or "") or [None, ""])[1]):
        m = _MM.search(texto or "")
        if m:
            return float(m.group(1).replace(",", "."))
    return None


def _largo_que_se_cobra(largo: float) -> float:
    """Un largo que termina en ,05 es una teja de metro entero con 5 cm de
    fábrica que no se cobran (3,05 es de 3; 4,05 es de 4). Los demás tal cual (3,72)."""
    largo = float(largo)  # metros_por_unidad llega como Decimal de la base
    centimetros = round(largo * 100)
    return (centimetros - 5) / 100 if centimetros % 100 == 5 else largo



def largo_upvc(medida: float | None, metros_por_unidad: float | None, codigo: str | None, categoria: str) -> float | None:
    if medida:
        return medida  # corte que pidió el cliente: se cobra tal cual
    if metros_por_unidad:
        return _largo_que_se_cobra(metros_por_unidad)
    m = _LARGO_CODIGO.search(codigo or "")
    if m:
        return _largo_que_se_cobra(float(m.group(1).replace(",", ".")))
    return 1.0 if "CABALLETE" in categoria else None


def listar(db: Session) -> list[PrecioLista]:
    orden = {c: i for i, c in enumerate(CATEGORIAS)}
    return sorted(db.query(PrecioLista).all(), key=lambda p: (orden.get(p.categoria, 99), p.espesor, p.id))


def _validar_fila(categoria: str, espesor: float) -> None:
    if categoria not in CATEGORIAS:
        raise HTTPException(status_code=400, detail="Esa categoría no está en la lista.")
    if not 0 < espesor < 10:
        raise HTTPException(status_code=400, detail="El espesor va en milímetros, ej. 0,27 o 1,8.")


def guardar(db: Session, datos, usuario_correo: str, precio_id: int | None = None) -> PrecioLista:
    """Crea (precio_id None) o cambia una fila. No hace commit."""
    categoria = (datos.categoria or "").strip().upper()
    espesor = round(float(datos.espesor), 2)
    _validar_fila(categoria, espesor)
    repetida = db.query(PrecioLista).filter(PrecioLista.categoria == categoria, PrecioLista.espesor == espesor)
    if precio_id is not None:
        repetida = repetida.filter(PrecioLista.id != precio_id)
    if repetida.first() is not None:
        raise HTTPException(status_code=400, detail=f"Ya hay un precio de {categoria} en {espesor:.2f}.".replace(".", ",", 1))
    if precio_id is None:
        fila = PrecioLista(categoria=categoria, espesor=espesor)
        db.add(fila)
    else:
        fila = db.get(PrecioLista, precio_id)
        if fila is None:
            raise HTTPException(status_code=404, detail="Ese precio ya no existe.")
    fila.categoria, fila.espesor = categoria, espesor
    fila.calibre = (datos.calibre or "").strip()
    fila.precio_cliente_final, fila.precio_mayorista, fila.precio_exento = (
        datos.precio_cliente_final, datos.precio_mayorista, datos.precio_exento)
    fila.actualizado_por, fila.fecha_actualizado = usuario_correo, datetime.now(timezone.utc)
    return fila


def borrar(db: Session, precio_id: int) -> None:
    fila = db.get(PrecioLista, precio_id)
    if fila is None:
        raise HTTPException(status_code=404, detail="Ese precio ya no existe.")
    db.delete(fila)


def _pesos(valor: float) -> str:
    return "$ " + f"{round(valor):,}".replace(",", ".")


def revisar_cotizacion(db: Session, datos, usuario=None) -> None:
    """400 si alguna línea queda por debajo de la lista para el tipo de cliente.
    No revisa órdenes internas, traslados, maquila ni cotizaciones sin tipo de cliente.
    Las cuentas con permiso de precios (los dueños) sí pueden dejar precios
    por debajo de la lista (ej. a un amigo)."""
    tipo = (getattr(datos, "tipo_cliente", "") or "").strip()
    if not tipo or datos.orden_interna or datos.traslado_a or datos.maquila:
        return
    if tipo not in TIPOS_CLIENTE:
        raise HTTPException(status_code=400, detail="El tipo de cliente debe ser cliente final, mayorista o exento.")
    sin_descripcion = next((n for n, l in enumerate(datos.items, start=1)
                            if l.modalidad == ModalidadApartado.POR_ROLLO and not l.rollo_id and not (l.descripcion or "").strip()), None)
    if sin_descripcion:
        raise HTTPException(status_code=400, detail=f"Producto {sin_descripcion}: escribe la descripción (ej. 10 TEJAS DE 5 MTS ARQUITECTONICA CAL 30 (0,27) AZUL).")
    if usuario is not None and usuario.tiene_permiso("precios"):
        return
    campo = CAMPO_POR_TIPO[tipo]
    lista = {(p.categoria, round(p.espesor, 2)): getattr(p, campo) for p in db.query(PrecioLista).all()}
    if not lista:
        return
    ids = {l.producto_id for l in datos.items if l.modalidad == ModalidadApartado.POR_STOCK and l.producto_id}
    productos = {p.id: p for p in db.query(Producto).filter(Producto.id.in_(ids))} if ids else {}
    bajos = []
    for linea in datos.items:
        if linea.precio is None or not linea.siigo_cantidad or linea.siigo_incluido:
            continue
        producto = productos.get(linea.producto_id) if linea.modalidad == ModalidadApartado.POR_STOCK else None
        if producto is not None:
            categoria = categoria_upvc(producto.codigo, producto.descripcion)
            espesor = espesor_mm(producto.calibre, producto.codigo)
            largo = largo_upvc(linea.medida, producto.metros_por_unidad, producto.codigo, categoria) if categoria else None
        else:
            categoria = categoria_de_linea(linea.modalidad, linea.codigo_interno, linea.descripcion,
                                           linea.tipo_producto, linea.rollo_id)
            espesor = espesor_de_codigo(linea.codigo_interno)
            largo = linea.medida
        minimo = lista.get((categoria, round(espesor, 2))) if categoria and espesor else None
        metros = (linea.cantidad or 0) * (largo or 0)
        if minimo is None or metros <= 0:
            continue
        por_metro = linea.precio * linea.siigo_cantidad * (1 + IVA if datos.siigo_iva else 1) / metros
        if por_metro + TOLERANCIA < minimo:
            bajos.append(f"«{(linea.descripcion or linea.codigo_interno or '').strip()[:60]}»: va en {_pesos(por_metro)} el metro "
                         f"y la lista para {TIPOS_CLIENTE[tipo]} es {_pesos(minimo)}")
    if bajos:
        raise HTTPException(status_code=400, detail="Precio por debajo de la lista de precios. " + "; ".join(bajos) + ".")
