"""Lista de precios y revisión de la cotización contra ella.

Cada fila de la lista es lo mínimo que paga el cliente (IVA incluido para
cliente final y mayorista; exento sin IVA) por METRO o UNIDAD según la
categoría (UNIDAD_POR_CATEGORIA). Al guardar una cotización con tipo de
cliente, una línea que cae en la lista no puede quedar por debajo. La
pantalla pregunta lo mismo a POST /precios/revisar (una sola regla).

Qué es cada línea:
- Lámina por producir (POR_ROLLO, tipo teja): MD... -> METALDECK (manchada /
  azul y negro por la descripción); modelo COLONIAL -> COLONIAL (o COLONIAL
  TERRACOTA TEXTURIZADO: código LT o la descripción); lo demás -> TEJA
  ARQUI-SUPER-MASTER. Metros = cantidad × medida.
- Flanche por producir (tipo flanche) o de stock FC24...: FLANCHE DESARROLLO
  24, por flanche de 3 m (otro largo, proporcional).
- Caballete de lámina desarrollo 40, por producir o de stock: CABALLETE
  DESARROLLO 40 (o TEXTURIZADO: color T o la descripción), por caballete de
  3 m (otro largo, proporcional). Desarrollo 60 y segunda no se revisan.
- Rollo completo: por metro del rollo; ROLLO TERRACOTA TEXTURIZADO (color T),
  ROLLO AZUL-ROJO (A o R) o ROLLO. El 0,29 no se vende en rollo cerrado: solo
  Admin Inventario lo guarda (autoriza).
- Stock: UPVC por el código (UT teja por metro / UC caballete por unidad; A
  arquitectónica, S supermil, C colonial, L limatesa; espesor del calibre
  "1,8mm"); CN40/CN60 canal por metro; FV fibra de vidrio por metro;
  PER6.<medida>-<cal> perfil de 6 m por unidad; T<n>-12 tornillo (precio sin
  capuchón) por unidad; amarre, copa imantada, sosco y tapa por unidad.
- Largo de una pieza: el corte, el del producto o el del código; el que
  termina en ,05 es de metro entero (3,05 se cobra como 3).

Lo que paga el cliente = precio sin IVA por unidad de Siigo × cantidad de
Siigo (+ IVA si la cotización lo lleva).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.apartado import ModalidadApartado
from app.models.precio import PrecioLista
from app.models.producto import Producto
from app.models.rollo import Rollo
from app.services.clasificacion import normalizar_texto
from app.services.modelos_teja import modelo_en_descripcion
from app.services.seccionados import desarrollo_en_texto

# Categoría -> unidad del precio ("m", "und") y con qué se busca la fila:
# "espesor", "detalle" (el texto de la columna calibre) o "unica".
CATEGORIAS_INFO = {
    "TEJA ARQUI-SUPER-MASTER": ("m", "espesor"),
    "COLONIAL": ("m", "espesor"),
    "COLONIAL TERRACOTA TEXTURIZADO": ("m", "espesor"),
    "METALDECK NORMAL": ("m", "espesor"),
    "METALDECK MANCHADA": ("m", "espesor"),
    "METALDECK AZUL Y NEGRO": ("m", "espesor"),
    "UPVC TEJA SUPERMIL": ("m", "espesor"),
    "UPVC TEJA ARQUITECTONICA": ("m", "espesor"),
    "UPVC TEJA COLONIAL": ("m", "espesor"),
    "UPVC CABALLETE COLONIAL": ("und", "espesor"),
    "UPVC CABALLETE LIMATESA": ("und", "espesor"),
    "UPVC CABALLETE SUPERMIL": ("und", "espesor"),
    "CANAL DESARROLLO 40": ("m", "espesor"),
    "CANAL DESARROLLO 60": ("m", "espesor"),
    "FLANCHE DESARROLLO 24": ("und", "espesor"),
    "CABALLETE DESARROLLO 40": ("und", "espesor"),
    "CABALLETE TEXTURIZADO DESARROLLO 40": ("und", "espesor"),
    "FIBRA DE VIDRIO": ("m", "unica"),
    "PERFIL": ("und", "detalle"),
    "TORNILLO": ("und", "detalle"),
    "OTROS": ("und", "detalle"),
    "ROLLO AZUL-ROJO": ("m", "espesor"),
    "ROLLO": ("m", "espesor"),
    "ROLLO TERRACOTA TEXTURIZADO": ("m", "espesor"),
}
CATEGORIAS = tuple(CATEGORIAS_INFO)
NOMBRE_UNIDAD = {"m": "el metro", "und": "la unidad"}
LARGO_FLANCHE = 3.0
LARGO_CABALLETE = 3.0
ESPESOR_SIN_ROLLO_CERRADO = 0.29
TIPOS_CLIENTE = {"cliente_final": "cliente final", "mayorista": "mayorista", "exento": "exento"}
CAMPO_POR_TIPO = {"cliente_final": "precio_cliente_final", "mayorista": "precio_mayorista", "exento": "precio_exento"}
IVA = 0.19
# Por redondeo del precio por kilo/centímetro: menos de un peso por metro no cuenta.
TOLERANCIA = 1.0

# La letra del final (LT80040,33W) no es parte del espesor.
_ESPESOR = re.compile(r",(\d+)[A-Z]?$")


def espesor_de_codigo(codigo: str | None) -> float | None:
    """LR30020,27 -> 0.27; MD0,68 -> 0.68."""
    m = _ESPESOR.search((codigo or "").strip().upper())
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



def largo_pieza(medida: float | None, metros_por_unidad: float | None, codigo: str | None) -> float | None:
    """Largo de una pieza de stock: el corte (tal cual), el del producto o el del código."""
    if medida:
        return medida  # corte que pidió el cliente: se cobra tal cual
    if metros_por_unidad:
        return _largo_que_se_cobra(metros_por_unidad)
    m = _LARGO_CODIGO.search(codigo or "")
    if m:
        return _largo_que_se_cobra(float(m.group(1).replace(",", ".")))
    return None


def _detalle(texto: str) -> str:
    return re.sub(r"\s+", " ", normalizar_texto(texto).upper()).strip()


_CANAL = re.compile(r"^CN(40|60)")
DESARROLLO_EN_TEXTO = re.compile(r"\bDES(?:ARROLLO)?\.?\s*(\d+(?:[.,]\d+)?)", re.IGNORECASE)
_FIBRA = re.compile(r"^FV[A-Z]*?(\d+(?:,\d+)?)")
_PERFIL = re.compile(r"^PER(\d+(?:[.,]\d+)?)\.(\d+X\d+)-(\d+)$")
_TORNILLO = re.compile(r"^T(\d)(?:-(1/2))?-12$")
_OTROS = (("AMARRE", "AMARRE"), ("COPA", "COPA IMANTADA"), ("SOSCO", "SOSCO"), ("TAPA", "TAPA"))


def categoria_caballete(codigo: str | None, descripcion: str | None) -> str:
    """Caballete de lámina (LT80040,33 por producir o CT80040,33 de stock); "" si es desarrollo 60."""
    codigo = (codigo or "").strip().upper()
    if codigo.startswith("C60") or desarrollo_en_texto(descripcion) not in (None, 40):
        return ""
    texturizado = re.match(r"[LC]T\d", codigo) or "TEXTURIZ" in normalizar_texto(descripcion).upper()
    return "CABALLETE TEXTURIZADO DESARROLLO 40" if texturizado else "CABALLETE DESARROLLO 40"


def _es_de_segunda(producto: Producto) -> bool:
    return (producto.calidad or "").lower() == "segunda" or bool(
        re.search(r"\b2DA\b|SEGUNDA", normalizar_texto(producto.descripcion).upper()))


def que_es_producto(producto: Producto, cantidad: float, medida: float | None) -> tuple[str, float | None, str, float] | None:
    """(categoría, espesor, detalle, cantidad en la unidad de la lista) de una
    línea de producto de stock, o None si no está en la lista."""
    codigo = (producto.codigo or "").strip().upper()
    categoria = categoria_upvc(codigo, producto.descripcion)
    if categoria:
        espesor = espesor_mm(producto.calibre, codigo)
        if CATEGORIAS_INFO[categoria][0] == "und":
            return categoria, espesor, "", cantidad
        largo = largo_pieza(medida, producto.metros_por_unidad, codigo)
        return (categoria, espesor, "", cantidad * largo) if largo else None
    if m := _CANAL.match(codigo):
        largo = largo_pieza(medida, producto.metros_por_unidad, None) or 1.0  # sin largo: la cantidad son metros
        return f"CANAL DESARROLLO {m.group(1)}", espesor_de_codigo(codigo), "", cantidad * largo
    if codigo.startswith("FC24"):
        from app.services.piezas_en_metros import en_metros
        if en_metros(producto):  # en metros: la lista cobra el flanche de 3 m
            return "FLANCHE DESARROLLO 24", espesor_de_codigo(codigo), "", cantidad / LARGO_FLANCHE
        largo = largo_pieza(medida, producto.metros_por_unidad, None) or LARGO_FLANCHE
        return "FLANCHE DESARROLLO 24", espesor_de_codigo(codigo), "", cantidad * largo / LARGO_FLANCHE
    if (producto.familia or "").strip().upper() == "CABALLETES":  # de lámina: en metros
        # Sin código todavía (PROD-...): el del rollo de donde salió.
        origen = codigo if espesor_de_codigo(codigo) else (producto.codigo_rollo_origen or "")
        categoria = "" if _es_de_segunda(producto) else categoria_caballete(origen, producto.descripcion)
        return (categoria, espesor_de_codigo(origen), "", cantidad / LARGO_CABALLETE) if categoria else None
    if m := _FIBRA.match(codigo):
        largo = largo_pieza(medida, producto.metros_por_unidad, None) or _largo_que_se_cobra(float(m.group(1).replace(",", ".")))
        return "FIBRA DE VIDRIO", None, "", cantidad * largo
    if m := _PERFIL.match(codigo):
        if abs(float(m.group(1).replace(",", ".")) - 6) > 0.001:
            return None  # la lista es de perfiles de 6 m
        return "PERFIL", None, f"{m.group(2)} CAL {m.group(3)}", cantidad
    if m := _TORNILLO.match(codigo):
        return "TORNILLO", None, f"{m.group(1)} {m.group(2)}" if m.group(2) else m.group(1), cantidad
    texto = _detalle(producto.descripcion or "")
    palabras = texto.split()
    for comienzo, nombre in _OTROS:
        if palabras and palabras[0].startswith(comienzo):
            return "OTROS", None, nombre, cantidad
    return None


def _cobro_fuera_de_lista(producto: Producto, cantidad: float, medida: float | None) -> tuple[float, str, str]:
    """(cantidad, unidad, por) de un producto de stock que no está en las hojas."""
    from app.services.piezas_en_metros import en_metros
    if en_metros(producto):  # caballete/flanche de lámina: la hoja cobra el de 3 m
        return cantidad / LARGO_CABALLETE, "und", "unidad de 3 m"
    largo = medida or float(producto.metros_por_unidad or 0)
    if (producto.familia or "").strip().upper() == "TEJA" and largo:
        return cantidad * largo, "m", "metro"
    return cantidad, "und", "unidad"


def que_es_rollo(rollo: Rollo) -> tuple[list[str], float | None, float] | None:
    """Categorías a probar (de la más específica a la general), espesor y metros del rollo completo."""
    codigo = (rollo.codigo_interno or "").strip().upper()
    metros = float(rollo.metros_disponibles or 0)
    if metros <= 0:
        return None
    color = codigo[1] if len(codigo) > 1 and codigo[0] == "L" else ""
    categorias = (["ROLLO TERRACOTA TEXTURIZADO"] if color == "T"
                  else ["ROLLO AZUL-ROJO"] if color in ("A", "R") else []) + ["ROLLO"]
    return categorias, espesor_de_codigo(codigo), metros


def listar(db: Session) -> list[PrecioLista]:
    orden = {c: i for i, c in enumerate(CATEGORIAS)}
    return sorted(db.query(PrecioLista).all(), key=lambda p: (orden.get(p.categoria, 99), p.espesor, p.calibre, p.id))


def guardar(db: Session, datos, usuario_correo: str, precio_id: int | None = None) -> PrecioLista:
    """Crea (precio_id None) o cambia una fila. No hace commit."""
    categoria = (datos.categoria or "").strip().upper()
    if categoria not in CATEGORIAS_INFO:
        raise HTTPException(status_code=400, detail="Esa categoría no está en la lista.")
    clave = CATEGORIAS_INFO[categoria][1]
    espesor = round(float(datos.espesor or 0), 2) if clave == "espesor" else 0.0
    calibre = (datos.calibre or "").strip()
    if clave == "espesor" and not 0 < espesor < 10:
        raise HTTPException(status_code=400, detail="El espesor va en milímetros, ej. 0,27 o 1,8.")
    if clave == "detalle" and not calibre:
        raise HTTPException(status_code=400, detail="Escribe qué es (ej. 4X8 CAL 18).")
    if clave == "detalle":
        calibre = _detalle(calibre)
    repetida = db.query(PrecioLista).filter(PrecioLista.categoria == categoria)
    repetida = (repetida.filter(PrecioLista.espesor == espesor) if clave == "espesor"
                else repetida.filter(func.upper(PrecioLista.calibre) == calibre) if clave == "detalle" else repetida)
    if precio_id is not None:
        repetida = repetida.filter(PrecioLista.id != precio_id)
    if repetida.first() is not None:
        raise HTTPException(status_code=400, detail=f"Esa fila de {categoria} ya está en la lista.")
    if precio_id is None:
        fila = PrecioLista(categoria=categoria, espesor=espesor)
        db.add(fila)
    else:
        fila = db.get(PrecioLista, precio_id)
        if fila is None:
            raise HTTPException(status_code=404, detail="Ese precio ya no existe.")
    fila.categoria, fila.espesor, fila.calibre = categoria, espesor, calibre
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


def _buscar(filas: list[PrecioLista], campo: str, categorias: list[str], espesor: float | None, detalle: str) -> tuple[str, float] | None:
    for categoria in categorias:
        clave = CATEGORIAS_INFO.get(categoria, ("", ""))[1]
        for f in filas:
            if f.categoria != categoria:
                continue
            if clave == "espesor" and (espesor is None or abs(f.espesor - espesor) > 0.001):
                continue
            if clave == "detalle" and _detalle(f.calibre) != detalle:
                continue
            valor = getattr(f, campo)
            if valor is not None:
                return categoria, valor
    return None


def revisar_lineas(db: Session, tipo: str, siigo_iva: bool, lineas) -> list[dict | None]:
    """Para cada línea (None si va incluida en otra): cuánto se cobra y en qué
    unidad, como en las hojas (cantidad_lista, unidad, por: "metro", "unidad" o
    "unidad de 3 m"), y si está en la lista con precio para ese tipo de cliente
    el minimo y si va por debajo (bajo)."""
    campo = CAMPO_POR_TIPO.get(tipo, "")
    filas = db.query(PrecioLista).all() if campo else []
    ids = {l.producto_id for l in lineas if l.modalidad == ModalidadApartado.POR_STOCK and l.producto_id}
    productos = {p.id: p for p in db.query(Producto).filter(Producto.id.in_(ids))} if ids else {}
    ids_rollos = {l.rollo_id for l in lineas if l.rollo_id}
    rollos = {r.id: r for r in db.query(Rollo).filter(Rollo.id.in_(ids_rollos))} if ids_rollos else {}
    resultado: list[dict | None] = []
    for linea in lineas:
        if linea.siigo_incluido:
            resultado.append(None)
            continue
        cantidad = float(linea.cantidad or 0)
        que = None
        # Lo que no está en las hojas: por unidad (la teja de stock, por metro).
        cobro = (cantidad, "und", "unidad")
        if linea.modalidad == ModalidadApartado.POR_STOCK:
            producto = productos.get(linea.producto_id)
            if producto is not None and (q := que_es_producto(producto, cantidad, linea.medida)):
                que = ([q[0]], q[1], q[2], q[3])
            elif producto is not None:
                cobro = _cobro_fuera_de_lista(producto, cantidad, linea.medida)
        elif linea.rollo_id:
            rollo = rollos.get(linea.rollo_id)
            if rollo is not None and (q := que_es_rollo(rollo)):
                que = (q[0], q[1], "", q[2])
        elif (linea.tipo_producto or "") == "caballete":
            if categoria := categoria_caballete(linea.codigo_interno, linea.descripcion):
                metros = cantidad * (linea.medida or LARGO_CABALLETE)
                que = ([categoria], espesor_de_codigo(linea.codigo_interno), "", metros / LARGO_CABALLETE)
        elif (linea.tipo_producto or "") == "flanche":
            # La lista es de flanche desarrollo 24: otro desarrollo no se revisa.
            desarrollo = DESARROLLO_EN_TEXTO.search(linea.descripcion or "")
            if desarrollo is None or abs(float(desarrollo.group(1).replace(",", ".")) - 24) < 0.001:
                metros = cantidad * (linea.medida or LARGO_FLANCHE)
                que = (["FLANCHE DESARROLLO 24"], espesor_de_codigo(linea.codigo_interno), "", metros / LARGO_FLANCHE)
        else:
            categoria = categoria_de_linea(linea.modalidad, linea.codigo_interno, linea.descripcion,
                                           linea.tipo_producto, linea.rollo_id)
            if categoria:
                que = ([categoria], espesor_de_codigo(linea.codigo_interno), "", cantidad * (linea.medida or 0))
        if que:
            unidad = CATEGORIAS_INFO[que[0][0]][0]
            de_3_metros = que[0][0].startswith(("FLANCHE", "CABALLETE"))
            cobro = (que[3], unidad, "metro" if unidad == "m" else "unidad de 3 m" if de_3_metros else "unidad")
        encontrado = _buscar(filas, campo, que[0], que[1], que[2]) if campo and que and que[3] > 0 else None
        categoria, minimo = encontrado or ("", None)
        fila = {"categoria": categoria, "minimo": minimo, "cantidad_lista": round(cobro[0], 6),
                "unidad": cobro[1], "por": cobro[2], "por_unidad": None, "bajo": False}
        if minimo is not None and linea.precio is not None and linea.siigo_cantidad:
            pagado = linea.precio * linea.siigo_cantidad * (1 + IVA if siigo_iva else 1)
            fila["por_unidad"] = pagado / que[3]
            fila["bajo"] = fila["por_unidad"] + TOLERANCIA < minimo
        resultado.append(fila)
    return resultado


def exigir_autorizacion_rollo(db: Session, datos, usuario) -> None:
    """Un rollo completo de 0,29 no se vende cerrado: solo Admin Inventario lo guarda."""
    from app.models.usuario import RolUsuario
    if usuario.rol == RolUsuario.ADMIN_INVENTARIO or datos.orden_interna or datos.traslado_a:
        return
    ids = [l.rollo_id for l in datos.items if l.rollo_id]
    for rollo in db.query(Rollo).filter(Rollo.id.in_(ids)).all() if ids else []:
        espesor = espesor_de_codigo(rollo.codigo_interno)
        if espesor is not None and abs(espesor - ESPESOR_SIN_ROLLO_CERRADO) < 0.001:
            raise HTTPException(status_code=403, detail=(
                f"El rollo {rollo.identificador_rollo} es 0,29: ese calibre no se vende en rollo cerrado. "
                "Pide autorización a Admin Inventario (ella lo puede cotizar)."))


def revisar_cotizacion(db: Session, datos, usuario=None) -> None:
    """400 si alguna línea queda por debajo de la lista para el tipo de cliente.
    No revisa órdenes internas, traslados, maquila ni cotizaciones sin tipo de cliente.
    Las cuentas con permiso de precios (los dueños) sí pueden dejar precios
    por debajo de la lista (ej. a un amigo)."""
    if datos.orden_interna or datos.traslado_a or datos.maquila:
        return
    if usuario is not None:
        exigir_autorizacion_rollo(db, datos, usuario)
    tipo = (getattr(datos, "tipo_cliente", "") or "").strip()
    if not tipo:
        return
    if tipo not in TIPOS_CLIENTE:
        raise HTTPException(status_code=400, detail="El tipo de cliente debe ser cliente final, mayorista o exento.")
    sin_descripcion = next((n for n, l in enumerate(datos.items, start=1)
                            if l.modalidad == ModalidadApartado.POR_ROLLO and not l.rollo_id and not (l.descripcion or "").strip()), None)
    if sin_descripcion:
        raise HTTPException(status_code=400, detail=f"Producto {sin_descripcion}: escribe la descripción (ej. 10 TEJAS DE 5 MTS ARQUITECTONICA CAL 30 (0,27) AZUL).")
    if usuario is not None and usuario.tiene_permiso("precios"):
        return
    bajos = []
    for numero, (linea, r) in enumerate(zip(datos.items, revisar_lineas(db, tipo, datos.siigo_iva, datos.items)), start=1):
        if r and r["bajo"]:
            nombre = NOMBRE_UNIDAD[r["unidad"]]
            bajos.append(f"producto {numero} «{(linea.descripcion or linea.codigo_interno or '').strip()[:60]}»: va en "
                         f"{_pesos(r['por_unidad'])} {nombre} y la lista para {TIPOS_CLIENTE[tipo]} es {_pesos(r['minimo'])}")
    if bajos:
        raise HTTPException(status_code=400, detail="Precio por debajo de la lista de precios: " + "; ".join(bajos) + ".")
