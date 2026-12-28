"""Fabricación con material del cliente (maquila).

Un cliente trae su rollo (entero o un pedazo) para que le fabriquemos tejas,
caballetes, flanches o láminas lisas, y solo se le cobra la fabricación. Ese material no es
stock nuestro:

- Las líneas de la cotización usan el código "MAQ<id>-<código>" (ej.
  "MAQ812-LA50170,27") y los rollos del cliente entran con ese mismo código.
  Como todo el sistema aparta, valida y produce por código, nada más puede
  apartar ni usar ese material, y él no cubre a nadie más.
- Cada rollo del cliente queda amarrado a su cotización (`maquila_apartado_id`)
  y no se puede vender, prestar, trasladar ni sacar por otro lado.
- Lo que sobre se le devuelve («devuelto_a_cliente»), con su cuadre: lo que
  trajo = lo que se usó en lo fabricado + lo devuelto + lo que queda + merma.
"""

import re
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.apartado import Apartado, EstadoApartado, ModalidadApartado
from app.models.movimiento import Movimiento, TipoMovimiento
from app.models.produccion import RolloUtilizadoProduccion
from app.models.rollo import Rollo
from app.models.usuario import RolUsuario, Usuario

PREFIJO = re.compile(r"^MAQ\d+-")
MOTIVO_ENTRADA = "material_de_cliente"
MOTIVO_DEVUELTO = "devuelto_a_cliente"
# Estados en que ya no se va a fabricar más: lo que sobre se puede devolver.
ESTADOS_PARA_DEVOLVER = (EstadoApartado.PRODUCCION_TERMINADA, EstadoApartado.ENTREGADO, EstadoApartado.CANCELADO)


def codigo_real(codigo: str | None) -> str:
    """"MAQ812-LA50170,27" -> "LA50170,27" (el de clasificación)."""
    return PREFIJO.sub("", (codigo or "").strip())


def codigo_maquila(apartado_id: int, codigo: str | None) -> str:
    """El código de una línea (y de sus rollos) en la cotización de maquila."""
    return f"MAQ{apartado_id}-{codigo_real(codigo).upper()}"


def es_de_maquila(codigo: str | None) -> bool:
    return bool(PREFIJO.match((codigo or "").strip()))


def poner_codigos(apartado: Apartado, lineas) -> None:
    """Las líneas por rollo de una cotización de maquila quedan con su código
    "MAQ<id>-" (al crearla y al editarla; no cambia si ya lo tenía)."""
    for linea in lineas:
        if linea.modalidad == ModalidadApartado.POR_ROLLO and not getattr(linea, "rollo_id", None) and linea.codigo_interno:
            linea.codigo_interno = codigo_maquila(apartado.id, linea.codigo_interno)


def exigir_rollo_no_de_cliente(rollo: Rollo) -> None:
    """El material de un cliente solo sirve para fabricarle a él."""
    if rollo.maquila_apartado_id:
        raise HTTPException(
            status_code=400,
            detail=f"El rollo {rollo.identificador_rollo} es material de un cliente (fabricación con su material): "
            "solo se usa para fabricarle a él, y lo que sobre se le devuelve desde su cotización.",
        )


def _apartado_de_maquila(db: Session, apartado_id: int, usuario: Usuario) -> Apartado:
    apartado = db.query(Apartado).filter(Apartado.id == apartado_id).with_for_update().populate_existing().first()
    if apartado is None:
        raise HTTPException(status_code=404, detail="Esa cotización no existe.")
    if not apartado.maquila:
        raise HTTPException(status_code=400, detail="Esa cotización no es de fabricación con material del cliente.")
    if usuario.rol not in (RolUsuario.ADMIN_INVENTARIO, RolUsuario.ADMINISTRATIVO, RolUsuario.VENDEDOR):
        raise HTTPException(status_code=403, detail="Tu usuario no puede registrar el material del cliente.")
    if usuario.rol == RolUsuario.ADMINISTRATIVO and apartado.bodega_id != usuario.bodega_id:
        raise HTTPException(status_code=403, detail="Esa cotización es de otra bodega.")
    return apartado


def _calibre_del_codigo(codigo: str) -> float:
    """"LA50170,27" -> 0.27 (los dos últimos dígitos son el espesor)."""
    final = re.search(r",(\d{2})$", codigo)
    return float(f"0.{final.group(1)}") if final else 0.0


def recibir_material(db: Session, apartado_id: int, datos, usuario: Usuario) -> Rollo:
    """El cliente trajo un rollo o un pedazo: entra a la bodega de la
    cotización, con el código de la cotización, como material suyo."""
    apartado = _apartado_de_maquila(db, apartado_id, usuario)
    if apartado.estado not in (EstadoApartado.APARTADO, EstadoApartado.ENVIADO_A_PRODUCCION, EstadoApartado.EN_PRODUCCION):
        raise HTTPException(status_code=400, detail="La cotización ya no está activa: no se le puede recibir material.")
    real = codigo_real(datos.codigo_interno).upper()
    codigos = {codigo_real(it.codigo_interno) for it in apartado.items if it.modalidad == ModalidadApartado.POR_ROLLO}
    if real not in codigos:
        raise HTTPException(status_code=400, detail=f"La cotización no tiene líneas de {real}: el material del cliente "
                                                    f"tiene que ser de uno de sus códigos ({', '.join(sorted(codigos))}).")
    referencia = " ".join(datos.referencia.split()).upper()
    repetida = db.query(Rollo.id).filter(Rollo.bodega_id == apartado.bodega_id, Rollo.identificador_rollo == referencia).first()
    if repetida:
        raise HTTPException(status_code=400, detail=f"Ya hay un rollo con la referencia {referencia} en {apartado.bodega_nombre}. "
                                                    "Escribe una referencia distinta (ej. agrégale el nombre del cliente).")
    ahora = datetime.now(timezone.utc)
    rollo = Rollo(
        bodega_id=apartado.bodega_id,
        codigo_interno=codigo_maquila(apartado.id, real),
        identificador_rollo=referencia,
        # Lo factura la empresa de la cotización (no es préstamo entre empresas),
        # pero el rollo es del cliente: maquila_apartado_id.
        empresa=apartado.empresa,
        descripcion=f"Material de {apartado.cliente or 'cliente'} ({real})"[:255],
        color_material=datos.color.strip(),
        calibre=_calibre_del_codigo(real),
        peso_neto=datos.kilos,
        metros_proveedor=round(datos.metros, 2),
        metros_calculados=round(datos.metros, 2),
        metros_disponibles=round(datos.metros, 2),
        metros_consumidos=0,
        fecha_ingreso=ahora,
        observaciones=datos.observaciones.strip(),
        maquila_apartado_id=apartado.id,
    )
    rollo.recalcular_estado()
    db.add(rollo)
    db.flush()
    db.add(Movimiento(
        fecha=ahora, tipo=TipoMovimiento.ENTRADA, motivo=MOTIVO_ENTRADA, producto_codigo=rollo.codigo_interno,
        producto_descripcion=f"{rollo.descripcion} (rollo {rollo.identificador_rollo})", rollo_id=rollo.id,
        identificador_rollo=rollo.identificador_rollo, bodega_origen_id=None, bodega_destino_id=apartado.bodega_id,
        cantidad=rollo.metros_disponibles, usuario=usuario.correo, cotizacion=apartado.numero_cotizacion,
        observaciones=f"Material del cliente {apartado.cliente} para fabricarle (cotización {apartado.numero_cotizacion})"
        + (f", {datos.kilos:g} kg" if datos.kilos else "") + (f". {datos.observaciones.strip()}" if datos.observaciones.strip() else "") + ".",
    ))
    nota = f"Material del cliente recibido: rollo {referencia}, {rollo.metros_disponibles:g} m de {real}" + (
        f" ({datos.kilos:g} kg)" if datos.kilos else "") + f", lo recibió {usuario.correo} el {ahora:%Y-%m-%d}."
    apartado.observaciones = f"{apartado.observaciones}\n{nota}".strip() if apartado.observaciones else nota
    db.flush()
    return rollo


def devolver_sobrante(db: Session, apartado_id: int, observaciones: str, usuario: Usuario) -> Apartado:
    """Lo que quedó de los rollos del cliente se le devuelve (sale de la bodega)."""
    apartado = _apartado_de_maquila(db, apartado_id, usuario)
    pendiente = any(it.modalidad == ModalidadApartado.POR_ROLLO
                    and (it.metros_requeridos or 0) - (it.metros_consumidos or 0) > 0.005 for it in apartado.items)
    if pendiente and apartado.estado not in ESTADOS_PARA_DEVOLVER:
        raise HTTPException(status_code=400, detail="Todavía falta fabricar parte de la cotización: devuelve el sobrante "
                                                    "cuando Planta termine (o anula la cotización si el cliente se lleva todo).")
    rollos = (db.query(Rollo).filter(Rollo.maquila_apartado_id == apartado.id, Rollo.metros_disponibles > 0.005)
              .order_by(Rollo.id).with_for_update().populate_existing().all())
    if not rollos:
        raise HTTPException(status_code=400, detail="No queda material del cliente por devolver.")
    from app.services.apartados import kilos_actuales_rollo, tabla_espesores
    espesores = tabla_espesores(db)
    ahora = datetime.now(timezone.utc)
    partes = []
    for rollo in rollos:
        metros = round(rollo.metros_disponibles, 2)
        kilos = _kilos_de_metros(rollo, metros) or kilos_actuales_rollo(db, rollo, espesores)
        db.add(Movimiento(
            fecha=ahora, tipo=TipoMovimiento.SALIDA, motivo=MOTIVO_DEVUELTO, producto_codigo=rollo.codigo_interno,
            producto_descripcion=f"{rollo.descripcion} (rollo {rollo.identificador_rollo})", rollo_id=rollo.id,
            identificador_rollo=rollo.identificador_rollo, bodega_origen_id=rollo.bodega_id, bodega_destino_id=None,
            cantidad=metros, usuario=usuario.correo, cotizacion=apartado.numero_cotizacion,
            observaciones=f"Sobrante devuelto al cliente {apartado.cliente}" + (f" ({kilos:g} kg)" if kilos else "")
            + (f". {observaciones.strip()}" if observaciones.strip() else "") + ".",
        ))
        rollo.metros_consumidos = round((rollo.metros_consumidos or 0) + metros, 2)
        rollo.metros_disponibles = 0
        rollo.recalcular_estado()
        partes.append(f"{rollo.identificador_rollo}: {metros:g} m" + (f" ({kilos:g} kg)" if kilos else ""))
    nota = f"Sobrante devuelto al cliente ({'; '.join(partes)}) por {usuario.correo} el {ahora:%Y-%m-%d}."
    apartado.observaciones = f"{apartado.observaciones}\n{nota}".strip() if apartado.observaciones else nota
    db.flush()
    return apartado


def _kilos_de_metros(rollo: Rollo, metros: float) -> float | None:
    """Kilos de esos metros con el peso por metro de lo que trajo el cliente
    (sus kilos ÷ sus metros). None si no dijo los kilos."""
    from app.services.apartados import kilos_rollo
    kilos = kilos_rollo(rollo.peso_neto)
    if not kilos or not rollo.metros_proveedor:
        return None
    return round(kilos * metros / rollo.metros_proveedor, 1)


def material_de(db: Session, apartados: list[Apartado]) -> dict[int, dict]:
    """El material del cliente de cada cotización de maquila, con su cuadre."""
    ids = [a.id for a in apartados if a.maquila]
    if not ids:
        return {}
    rollos = db.query(Rollo).filter(Rollo.maquila_apartado_id.in_(ids)).order_by(Rollo.id).all()
    ids_rollos = [r.id for r in rollos]
    usados: dict[int, float] = {}
    devueltos: dict[int, float] = {}
    if ids_rollos:
        for rollo_id, metros in db.query(RolloUtilizadoProduccion.rollo_id, RolloUtilizadoProduccion.metros_consumidos).filter(
                RolloUtilizadoProduccion.rollo_id.in_(ids_rollos)):
            usados[rollo_id] = usados.get(rollo_id, 0.0) + float(metros or 0)
        for rollo_id, metros in db.query(Movimiento.rollo_id, Movimiento.cantidad).filter(
                Movimiento.rollo_id.in_(ids_rollos), Movimiento.motivo == MOTIVO_DEVUELTO):
            devueltos[rollo_id] = devueltos.get(rollo_id, 0.0) + float(metros or 0)
    from app.services.apartados import kilos_rollo
    resultado: dict[int, dict] = {}
    for apartado in apartados:
        if not apartado.maquila:
            continue
        propios = [r for r in rollos if r.maquila_apartado_id == apartado.id]
        filas = []
        total = {"recibidos": 0.0, "usados": 0.0, "devueltos": 0.0, "quedan": 0.0}
        kilos = {"recibidos": 0.0, "usados": 0.0, "devueltos": 0.0, "quedan": 0.0}
        con_kilos = bool(propios) and all(kilos_rollo(r.peso_neto) for r in propios)
        for r in propios:
            fila = {"recibidos": float(r.metros_proveedor or 0), "usados": round(usados.get(r.id, 0.0), 2),
                    "devueltos": round(devueltos.get(r.id, 0.0), 2), "quedan": round(float(r.metros_disponibles or 0), 2)}
            for clave, valor in fila.items():
                total[clave] += valor
                if con_kilos:
                    kilos[clave] += _kilos_de_metros(r, valor) or 0
            filas.append({
                "id": r.id, "referencia": r.identificador_rollo, "codigo": codigo_real(r.codigo_interno),
                "metros_recibidos": fila["recibidos"], "kilos_recibidos": kilos_rollo(r.peso_neto),
                "metros_usados": fila["usados"], "metros_devueltos": fila["devueltos"], "metros_quedan": fila["quedan"],
                "estado": r.estado.value if hasattr(r.estado, "value") else str(r.estado),
            })
        merma = round(total["recibidos"] - total["usados"] - total["devueltos"] - total["quedan"], 2)
        # Lo que piden las líneas y todavía no ha traído el cliente.
        pedido: dict[str, float] = {}
        for it in apartado.items:
            if it.modalidad == ModalidadApartado.POR_ROLLO:
                real = codigo_real(it.codigo_interno)
                pedido[real] = pedido.get(real, 0.0) + max((it.metros_requeridos or 0) - (it.metros_consumidos or 0), 0)
        hay: dict[str, float] = {}
        for r in propios:
            real = codigo_real(r.codigo_interno)
            hay[real] = hay.get(real, 0.0) + float(r.metros_disponibles or 0)
        faltan = [f"{round(m - hay.get(c, 0), 2):g} m de {c}" for c, m in pedido.items() if m - hay.get(c, 0) > 0.005]
        resultado[apartado.id] = {
            "rollos": filas,
            "metros_recibidos": round(total["recibidos"], 2), "metros_usados": round(total["usados"], 2),
            "metros_devueltos": round(total["devueltos"], 2), "metros_quedan": round(total["quedan"], 2),
            "metros_merma": max(merma, 0.0),
            **({f"kilos_{clave}": round(valor, 1) for clave, valor in kilos.items()} if con_kilos else {}),
            **({"kilos_merma": round(max(kilos["recibidos"] - kilos["usados"] - kilos["devueltos"] - kilos["quedan"], 0), 1)}
               if con_kilos else {}),
            "faltan": faltan,
        }
    return resultado
