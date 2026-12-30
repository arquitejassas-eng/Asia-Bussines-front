import { useCallback, useEffect, useRef, useState } from "react";
import { api, ErrorApi } from "../Componentes/Api";
import { useActualizacionAutomatica } from "./useActualizacionAutomatica";
import { apartadoDesdeApi, disponibilidadCodigoDesdeApi, disponibilidadProductoDesdeApi, productoDesdeApi, type MaterialCliente } from "../Componentes/Mapeo";
import { codigoReal } from "../Utils/maquila";

export const DIAS_RECIENTES = 30;
import { armarDescripcionTeja, cantidadEnDetalle, leerDescripcionTeja, modeloQueNoCuadra } from "../Utils/teja";
import { AMBAS_EMPRESAS } from "../Utils/empresas";
import { esCantidadDeCajas, esPorcelanato } from "../Utils/porcelanato";
import { useSiigoCotizacion } from "./useSiigoCotizacion";
import { desarrolloEnTexto, problemaDesarrollo } from "../Utils/flanche";
import { NOMBRE_UNIDAD_PRECIO, type RevisionPrecio } from "../Utils/precios";

// Cada línea del formulario declara su propia modalidad -- un mismo apartado
// puede mezclar líneas POR_ROLLO y POR_STOCK (ver backend/app/models/apartado.py::ModalidadApartado).
// POR_ROLLO usa codigoInterno/medida (comportamiento original, sin cambios);
// POR_STOCK usa productoId (seleccionado por búsqueda) — nunca los dos a la vez.
// "rollo_completo" solo existe en el formulario: se guarda como POR_ROLLO con
// rollo_id (el backend pone código, 1 rollo y sus metros).
const ITEM_VACIO = {
  modalidad: "por_rollo",
  codigoInterno: "", medida: "",
  rolloId: null, rolloResumen: "", busquedaRollo: "",
  productoId: null, productoCodigo: "", productoDescripcion: "", busquedaProducto: "",
  descripcion: "", cantidad: "",
  // Solo por rollo: "" = teja; "caballete" o "flanche" se cortan a lo ancho
  // del rollo (3 o 5 por corte) y apartan cortes × medida, no cantidad × medida.
  tipoProducto: "",
  // Teja de una cotización: modelo elegido y detalle (calibre, color); la
  // descripción se arma con ellos (ver esTejaGuiada). undefined = línea vieja con descripción libre.
  modeloTeja: "" as string | undefined, detalleTeja: "",
  // Bodega de donde sale esta línea (cada línea elige la suya).
  bodegaId: "",
  // Empresa de la que sale el material ("" = la de la cotización).
  empresa: "",
  // Solo stock: el sistema no lo tiene (0 o negativo) pero sí está en la bodega.
  hayFisico: false,
  // Orden interna, lámina lisa: en qué se convierte y qué bodega la convierte ("" = la misma).
  convertirEn: "caballete", bodegaConversionId: "",
  // Siigo: producto de Siigo, cantidad en su unidad (kilos / centímetros /
  // unidades; el programa la sugiere y no la toca si se escribió a mano) y lo
  // que vale la línea CON IVA (a Siigo va el precio sin IVA por kilo/cm: ver factorIva).
  siigoProducto: "", siigoCantidad: "", siigoCantidadManual: false, siigoUnidad: "", siigoAviso: "", valorLinea: "",
  // Va incluida en otra línea de Siigo (el capuchón en "TORNILLO 2\" CON
  // CAPUCHON AZUL"): descuenta su inventario pero no sube a Siigo.
  siigoIncluido: false,
};
const CAMPOS_QUE_CAMBIAN_LA_CANTIDAD_SIIGO: string[] = ["cantidad", "medida", "codigoInterno", "tipoProducto"];

const FORMULARIO_VACIO = {
  bodegaId: "", empresa: "", materialEnCamino: false, numeroCotizacion: "", cliente: "", observaciones: "", ordenInterna: false,
  // Fabricación con material del cliente (maquila): solo tejas/caballetes/flanches/lámina lisa por fabricar.
  maquila: false,
  // Traslado a una bodega sin inventario en el sistema (ej. "San Gil"); "" = cotización.
  trasladoA: "",
  // Traslado: la cotización que se hizo directo en Siigo (ej. "C-1-4140").
  siigoNumeroTraslado: "",
  // Siigo: si va a Siigo (toda cotización nueva de una empresa conectada; el
  // número lo pone Siigo), cédula/NIT, vendedor e impuestos.
  deSiigo: true, clienteIdentificacion: "", siigoVendedor: "", siigoCentroCosto: "", siigoIva: true, siigoRetefuente: false, tipoCliente: "",
  items: [{ ...ITEM_VACIO }],
};

type ItemFormulario = {
  modalidad: string;
  codigoInterno: string; medida: string | number;
  rolloId: number | null; rolloResumen: string; busquedaRollo: string;
  productoId: number | null; productoCodigo: string; productoDescripcion: string; busquedaProducto: string;
  // Del producto de stock elegido (UPVC: calibre en mm y largo), para la lista de precios.
  productoCalibre?: string; productoMetrosPorUnidad?: number | null; productoFamilia?: string;
  descripcion: string; cantidad: string | number;
  tipoProducto: string;
  modeloTeja?: string; detalleTeja?: string;
  // Bodega de donde sale esta línea.
  bodegaId?: string;
  // Empresa de la que sale su material ("" = la de la cotización).
  empresa?: string;
  hayFisico?: boolean;
  // Se venden unidades de segunda del producto (y cuántas tiene de segunda).
  deSegunda?: boolean; productoSegunda?: number;
  // La línea ya era "sí está en la bodega" al abrirla para editar (solo esas la conservan).
  hayFisicoOriginal?: boolean;
  convertirEn?: string; bodegaConversionId?: string; laminasConvertidas?: number;
  // Solo al editar: la línea que ya existe y lo que ya tuvo salida.
  id?: number; metrosConsumidos?: number; stockDescontado?: boolean;
  siigoProducto: string; siigoCantidad: string; siigoCantidadManual?: boolean; siigoUnidad?: string; siigoAviso?: string; valorLinea: string;
  // Precio del metro o de la unidad que escribe el vendedor, y cuántos cobra la
  // línea (lo dice el servidor, como en las hojas): valorLinea = precio × cantidadCobro.
  precioUnidad?: string; cantidadCobro?: number; cobroPor?: string;
  siigoKilos?: number | null; siigoIncluido?: boolean;
};
type FormularioApartado = {
  bodegaId: string; empresa: string; materialEnCamino: boolean; numeroCotizacion: string; cliente: string; observaciones: string;
  // Orden de producción interna (Admin Inventario): solo lámina por producir, todo va al stock.
  ordenInterna: boolean;
  maquila: boolean;
  // Traslado a una bodega sin inventario (San Gil): sin cliente, precios ni Siigo.
  trasladoA: string;
  siigoNumeroTraslado: string;
  deSiigo: boolean; clienteIdentificacion: string; siigoVendedor: string; siigoCentroCosto: string; siigoIva: boolean; siigoRetefuente: boolean;
  // Contra qué precio de la lista se revisa cada línea (src/Utils/precios.ts).
  tipoCliente: string;
  items: ItemFormulario[];
};
type ApartadoItem = {
  id: number; orden?: number | null; modalidad: string; codigoInterno: string | null; descripcion: string; cantidad: number;
  medida: number | null; metrosRequeridos: number | null; metrosConsumidos: number;
  productoId: number | null; stockDescontado: boolean;
  metrosPendientes: number | null; tieneProduccionRegistrada: boolean;
  rolloId: number | null; rolloReferencia: string; tipoProducto: string;
  productoCodigo: string; productoDescripcion: string;
  productoMetrosPorUnidad?: number | null; productoTipo?: string; productoCalibre?: string; productoFamilia?: string;
  empresaMaterial: string; // "" = la de la cotización
  hayFisico: boolean; deSegunda: boolean; productoSegunda: number;
  convertirEn: string; bodegaConversionId: number | null; laminasConvertidas: number;
  precio: number | null; siigoCantidad: number | null; siigoProducto: string; siigoIncluido: boolean;
  /** Producida en otra bodega y pasada a esta parte (y si todavía viene en camino). */
  producidaEnNombre?: string; enCamino?: boolean;
};
/** Línea que Planta sacó de stock en vez de producir ("Completar con stock"):
 * en el formulario no se muestra como otro producto. */
// Teja por fabricar de una cotización (no orden interna ni traslado; metaldeck incluido):
// el vendedor elige el modelo y la descripción se arma con la cantidad y la medida.
export function esTejaGuiada(item: { modalidad: string; tipoProducto: string; codigoInterno: string; modeloTeja?: string },
  formulario: { ordenInterna: boolean; trasladoA: string }): boolean {
  return !formulario.ordenInterna && !formulario.trasladoA && item.modalidad === "por_rollo" && !item.tipoProducto
    && item.modeloTeja !== undefined;
}
const conDescripcionTeja = <T extends ItemFormulario>(item: T, formulario: { ordenInterna: boolean; trasladoA: string }): T =>
  esTejaGuiada(item, formulario)
    ? { ...item, descripcion: armarDescripcionTeja(item.cantidad, item.medida, item.modeloTeja || "", item.detalleTeja || "", item.codigoInterno) } : item;

export function esStockEnVezDeProducir(it: { modalidad: string; descripcion: string }): boolean {
  return it.modalidad === "por_stock" && /\(de stock(, en vez de producir:.*)?\)\s*$/.test(it.descripcion || "");
}

export type RolloParaApartar = {
  id: number; identificadorRollo: string; codigoInterno: string; descripcion: string;
  colorMaterial: string; empresa: string; pesoNeto: number | null; metrosDisponibles: number;
  /** Lo que pesa hoy: si ya se usó una parte, por sus metros; si está entero, su peso neto. */
  pesoActualKg?: number | null;
  /** Va en un envío de Admin Inventario hacia esa bodega: se vende antes de que llegue. */
  enCamino?: boolean;
};
type Apartado = {
  id: number; bodegaId: number; bodegaNombre: string; numeroCotizacion: string; empresa: string; salidaPendiente: boolean; ordenInterna: boolean; trasladoA: string;
  maquila: boolean; materialCliente: MaterialCliente | null;
  envioEstado?: string; envioDestinoBodegaId?: number | null; envioDestinoNombre?: string; envioOrigenNombre?: string; envioTransporta?: string;
  envioEnviadoPor?: string; envioFechaEnvio?: string; envioRecibidoPor?: string; envioFechaRecibido?: string;
  cliente: string; creadoPor: string;
  fechaCreacion: string; estado: string; enviadoAProduccionPor: string; fechaEnviadoAProduccion: string | null;
  aprobadaPor: string; aprobadaEn: string | null; despachoAutorizadoPor: string; despachoAutorizadoEn: string | null;
  canceladoPor: string; fechaCancelado: string | null; fechaEntregado: string | null; observaciones: string;
  stockSeparadoConfirmado: boolean; stockSeparadoPor: string; stockSeparadoEn: string | null;
  faltantes: string[]; faltantesEnCamino: boolean; otrasPartes: string[]; items: ApartadoItem[];
  clienteIdentificacion: string; siigoId: string; siigoNumero: string; siigoTotal: number | null;
  siigoIva: boolean; siigoRetefuente: boolean; siigoVendedor: number | null; siigoCentroCosto: number | null;
  siigoPendiente: boolean; siigoError: string; tipoCliente?: string;
};

/** Número escrito a la colombiana o no: "4.266,32", "4266,32", "1.000" y
 * "1.000.000" (puntos de miles), "4266.32" (punto decimal). 0 si no es un número. */
/** El vendedor escribe el valor de la línea SIEMPRE con el IVA incluido: a
 * Siigo va la base (valor ÷ 1,19). Si el cliente paga IVA, Siigo se lo suma y
 * el total es lo que se escribió; si no, paga solo la base. */
const pesosPorMetro = (valor: number) => `$ ${Math.round(valor).toLocaleString("es-CO")}`;

export function factorIva(porcentaje: number | null | undefined) {
  return 1 + (porcentaje ?? 19) / 100;
}

/** Lo que trae el valor escrito de la línea: el IVA (1,19), salvo cliente
 * EXENTO, que no lleva IVA: ahí el valor escrito es lo que paga (1). */
export function factorDelValor(tipoCliente: string | undefined, porcentaje: number | null | undefined) {
  return tipoCliente === "exento" ? 1 : factorIva(porcentaje);
}

/** Valor de la línea: precio × cantidad que se cobra ("" si falta alguno). */
function valorDeLinea(precio: string, cantidad: number | undefined) {
  if (!precio.trim() || !(cantidad && cantidad > 0)) return "";
  return String(Math.round(numeroDe(precio) * cantidad * 100) / 100).replace(".", ",");
}
/** Precio de una línea guardada solo con el valor total. */
function precioDeLinea(valorLinea: string, cantidad: number) {
  if (!valorLinea.trim() || !(cantidad > 0)) return undefined;
  return String(Math.round((numeroDe(valorLinea) / cantidad) * 100) / 100).replace(".", ",");
}

export function numeroDe(valor: string | number) {
  const texto = String(valor ?? "").trim().replace(/\s|\$/g, "");
  let normal = texto;
  if (texto.includes(",")) normal = texto.replace(/\./g, "").replace(",", ".");
  else if (/^\d{1,3}(\.\d{3})+$/.test(texto)) normal = texto.replace(/\./g, "");
  return Number(normal) || 0;
}

/** "3811-AR" / "3811-ABG" -> "3811" (ver backend numero_sin_empresa). */
export function numeroSinEmpresa(numero: string) {
  return numero.trim().replace(/-(AR|ABG)$/i, "");
}

/** Quita la posición `indice` de un objeto indexado por posición y corre
 * una posición hacia arriba todo lo que estaba después. */
/** Abre la posición `indice` en un objeto indexado por posición: lo que
 * estaba ahí o después baja una posición. */
function insertarPosicion<T>(porPosicion: Record<number, T>, indice: number): Record<number, T> {
  const resultado: Record<number, T> = {};
  for (const [clave, valor] of Object.entries(porPosicion)) {
    const posicion = Number(clave);
    resultado[posicion < indice ? posicion : posicion + 1] = valor;
  }
  return resultado;
}

/** Intercambia lo guardado en dos posiciones (al mover una línea arriba o abajo). */
function cambiarPosiciones<T>(porPosicion: Record<number, T>, x: number, y: number): Record<number, T> {
  const resultado: Record<number, T> = { ...porPosicion };
  delete resultado[x]; delete resultado[y];
  if (x in porPosicion) resultado[y] = porPosicion[x];
  if (y in porPosicion) resultado[x] = porPosicion[y];
  return resultado;
}

function quitarPosicion<T>(porPosicion: Record<number, T>, indice: number): Record<number, T> {
  const resultado: Record<number, T> = {};
  for (const [clave, valor] of Object.entries(porPosicion)) {
    const posicion = Number(clave);
    if (posicion < indice) resultado[posicion] = valor;
    else if (posicion > indice) resultado[posicion - 1] = valor;
  }
  return resultado;
}

/** Estado y operaciones del módulo Apartados (reserva de material por cotización).
 * Cada línea del formulario elige su modalidad (POR_ROLLO/POR_STOCK) de forma
 * independiente -- ver ITEM_VACIO arriba. */
export function useApartados(sesion: { rol?: string; bodegaId?: number | null; permisos?: string[] } | null | undefined, alCambiarApartados?: () => void) {
  // El vendedor crea y corrige sus cotizaciones (aprobadas, eligiendo la
  // bodega); Admin Inventario también las crea, las corrige y las anula; la
  // bodega (administrativo) decide cuándo enviarlas a producción.
  const puedeCrearApartados = sesion?.rol === "vendedor" || sesion?.rol === "admin_inventario";
  // Las órdenes de producción interna (para stock) solo las crea Admin Inventario.
  // La jefe de bodega también: solo de su bodega.
  const puedeCrearOrdenInterna = sesion?.rol === "admin_inventario" || (sesion?.rol === "administrativo" && Boolean(sesion.bodegaId));
  // Traslados a una bodega sin inventario (San Gil): la encargada de la bodega
  // (con material de la suya) y Admin Inventario. También los anula y les da Salida.
  const puedeCrearTraslado = sesion?.rol === "administrativo" || sesion?.rol === "admin_inventario";
  const bodegaFija = sesion?.rol === "administrativo" && sesion.bodegaId ? String(sesion.bodegaId) : "";
  const puedeEditarApartados = sesion?.rol === "vendedor" || sesion?.rol === "admin_inventario";
  const puedeCancelarApartados = sesion?.rol === "admin_inventario";
  const puedeEnviarAProduccion = sesion?.rol === "administrativo";
  // Permiso "aprobar" (Usuarios > Permisos): aprueba ventas y maquilas antes de producción.
  const puedeAprobar = (sesion?.permisos || []).includes("aprobar");
  const puedeQuitarDeProduccion = sesion?.rol === "administrativo" || sesion?.rol === "admin_inventario";
  const puedeMarcarTerminado = sesion?.rol === "jefe_planta";
  // "Salida": la encargada de la bodega entrega al cliente lo ya producido.
  const puedeMarcarEntregado = sesion?.rol === "administrativo";

  const [apartados, setApartados] = useState<Apartado[]>([]);
  // Bodega: las partes de sus cotizaciones que salen de OTRAS bodegas (solo
  // para ver la cotización completa; no cuentan en nada más).
  const [partesDeOtrasBodegas, setPartesDeOtrasBodegas] = useState<Apartado[]>([]);
  const esBodega = sesion?.rol === "administrativo";
  const miBodega = sesion?.bodegaId ?? null;
  const [cargandoApartados, setCargandoApartados] = useState(true);

  // Nuevo orden de líneas (flechas de la tabla), en la lista que ya está en
  // pantalla: sin volver a cargar todo (se cerraba la tabla en cada clic).
  function ordenarLineasEnPantalla(itemIds: number[]) {
    const posicion = new Map(itemIds.map((id, k) => [id, k] as const));
    setApartados((actual) => actual.map((ap) => !ap.items.some((it) => posicion.has(it.id)) ? ap : {
      ...ap,
      items: ap.items.map((it) => posicion.has(it.id) ? { ...it, orden: posicion.get(it.id)! } : it)
        .sort((x, y) => ((x.orden ?? x.id) - (y.orden ?? y.id)) || x.id - y.id),
    }));
  }
  const [errorApartados, setErrorApartados] = useState("");
  const [filtroEstado, setFiltroEstado] = useState("");
  // Sin búsqueda llegan las activas y las cerradas de los últimos DIAS_RECIENTES
  // días; con búsqueda (número, cliente, Siigo o código) se busca en todo el historial.
  const [busqueda, setBusqueda] = useState<{ texto: string; codigos: string[] }>({ texto: "", codigos: [] });

  // `silenciosa` (actualización automática): sin "Cargando..." ni mensaje de
  // error, y sin tocar el formulario de nuevo apartado. `ultimaConsulta`
  // descarta una respuesta vieja (ej. de otro filtro de estado) que llegue
  // después de una más nueva.
  const ultimaConsulta = useRef(0);
  const consultarApartados = useCallback(async (silenciosa: boolean) => {
    const consulta = ++ultimaConsulta.current;
    if (!silenciosa) {
      setCargandoApartados(true);
      setErrorApartados("");
    }
    try {
      const parametros = new URLSearchParams();
      if (filtroEstado) parametros.set("estado", filtroEstado);
      if (esBodega) parametros.set("con_otras_partes", "true");
      if (busqueda.texto) parametros.set("buscar", busqueda.texto);
      busqueda.codigos.forEach((c) => parametros.append("codigos", c));
      if (!busqueda.texto && !busqueda.codigos.length) parametros.set("recientes_dias", String(DIAS_RECIENTES));
      const cadena = parametros.toString();
      const datos = await api.get(`/apartados${cadena ? `?${cadena}` : ""}`);
      if (consulta !== ultimaConsulta.current) return;
      const todos = (datos as Record<string, unknown>[]).map(apartadoDesdeApi);
      // Lo producido en otra bodega que viene en camino a esta también va en la
      // lista propia: aquí se recibe (y después se le da la Salida).
      const esMia = (ap: (typeof todos)[number]) => ap.bodegaId === miBodega
        || (ap.envioEstado === "en_camino" && ap.envioDestinoBodegaId === miBodega);
      setApartados(esBodega ? todos.filter(esMia) : todos);
      setPartesDeOtrasBodegas(esBodega ? todos.filter((ap) => !esMia(ap)) : []);
    } catch {
      if (!silenciosa && consulta === ultimaConsulta.current) setErrorApartados("No se pudieron cargar los apartados.");
    } finally {
      if (consulta === ultimaConsulta.current) setCargandoApartados(false);
    }
  }, [filtroEstado, esBodega, miBodega, busqueda]);

  // Tras un cambio también se avisa a App (alCambiarApartados) para que el
  // contador de "Apartados" en la barra lateral se actualice de una vez.
  const cargarApartados = useCallback(async () => {
    await consultarApartados(false);
    alCambiarApartados?.();
  }, [consultarApartados, alCambiarApartados]);

  useEffect(() => { cargarApartados(); }, [cargarApartados]);
  useActualizacionAutomatica(() => consultarApartados(true));

  const [formulario, setFormulario] = useState<FormularioApartado>(FORMULARIO_VACIO);
  const [mostrarFormularioApartado, setMostrarFormularioApartado] = useState(false);
  const [guardandoApartado, setGuardandoApartado] = useState(false);
  const [errorFormularioApartado, setErrorFormularioApartado] = useState("");

  // Cotización que se está editando (null = se está creando una nueva).
  const [editandoId, setEditandoId] = useState<number | null>(null);
  const editadoEnSiigo = editandoId ? apartados.find((ap) => ap.id === editandoId) : undefined;
  const siigo = useSiigoCotizacion(puedeCrearApartados, formulario, setFormulario,
    Boolean(editadoEnSiigo?.siigoId && editadoEnSiigo?.siigoVendedor));
  // Cada línea contra la lista de precios: lo pregunta al servidor (una sola
  // regla, backend services/precios.py) poco después de cada cambio.
  const [revisiones, setRevisiones] = useState<(RevisionPrecio | null)[]>([]);
  // De qué líneas es la última respuesta: sus cantidades solo valen para esas.
  const [claveCobroLista, setClaveCobroLista] = useState("");
  const [reintentoRevision, setReintentoRevision] = useState(0);
  const lineasParaRevisar = siigo.enSiigo ? formulario.items.map((i) => {
    const cantidadSiigo = numeroDe(i.siigoCantidad);
    return {
      modalidad: i.modalidad === "rollo_completo" ? "por_rollo" : i.modalidad, codigo_interno: i.codigoInterno || null,
      descripcion: i.descripcion, cantidad: numeroDe(i.cantidad) || 0, medida: numeroDe(i.medida) || null,
      tipo_producto: i.tipoProducto || "", producto_id: i.productoId, rollo_id: i.modalidad === "rollo_completo" ? i.rolloId ?? null : null,
      precio: i.valorLinea.trim() && cantidadSiigo > 0 ? numeroDe(i.valorLinea) / factorDelValor(formulario.tipoCliente, siigo.impuestos?.iva) / cantidadSiigo : null,
      siigo_cantidad: cantidadSiigo > 0 ? cantidadSiigo : null, siigo_incluido: Boolean(i.siigoIncluido),
    };
  }) : null;
  const claveRevision = lineasParaRevisar ? JSON.stringify([formulario.tipoCliente, formulario.siigoIva, lineasParaRevisar]) : "";
  const claveDeCobro = (lineas: Record<string, unknown>[] | null) =>
    (lineas ? JSON.stringify(lineas.map((l) => ({ ...l, precio: null, siigo_cantidad: null }))) : "");
  const claveCobro = claveDeCobro(lineasParaRevisar);
  useEffect(() => {
    if (!claveRevision) { setRevisiones([]); setClaveCobroLista(""); return; }
    let vigente = true;
    const espera = setTimeout(async () => {
      try {
        const [tipo_cliente, siigo_iva, lineas] = JSON.parse(claveRevision);
        const datos = await api.post<(Record<string, unknown> | null)[]>("/precios/revisar", { tipo_cliente, siigo_iva, lineas });
        if (!vigente) return;
        setClaveCobroLista(claveDeCobro(lineas));
        setRevisiones((datos || []).map((r) => (r ? {
          minimo: r.minimo == null ? null : Number(r.minimo), por: String(r.por || "unidad"), cantidadLista: Number(r.cantidad_lista) || 0,
          porUnidad: r.por_unidad == null ? null : Number(r.por_unidad), unidad: String(r.unidad), bajo: Boolean(r.bajo),
        } : null)));
      } catch {
        if (!vigente) return;
        setRevisiones([]);  // si no responde, al guardar lo revisa el servidor
        setClaveCobroLista("");
        setTimeout(() => { if (vigente) setReintentoRevision((n) => n + 1); }, 3000);
      }
    }, 400);
    return () => { vigente = false; clearTimeout(espera); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [claveRevision, reintentoRevision]);
  // Con la cantidad que se cobra, el valor de cada línea = precio × cantidad.
  // La línea que ya venía guardada solo con el total no cambia de valor: se le
  // saca el precio y se recalcula cuando cambie su cantidad.
  const cobroAlDia = claveCobro === claveCobroLista;
  useEffect(() => {
    if (!cobroAlDia || !claveCobro) return;
    setFormulario((actual) => {
      let cambio = false;
      const items = actual.items.map((item, i) => {
        const r = revisiones[i];
        if (!r || (item.cantidadCobro === r.cantidadLista && item.cobroPor === r.por)) return item;
        cambio = true;
        const cobro = { cantidadCobro: r.cantidadLista, cobroPor: r.por };
        // Pasó de cobrarse por metro a por unidad (otro producto): ese precio ya no sirve.
        if (item.cobroPor && item.cobroPor !== r.por) return { ...item, ...cobro, precioUnidad: "", valorLinea: "" };
        if (item.precioUnidad === undefined) return { ...item, ...cobro, precioUnidad: precioDeLinea(item.valorLinea, r.cantidadLista) };
        return { ...item, ...cobro, valorLinea: valorDeLinea(item.precioUnidad, r.cantidadLista) };
      });
      return cambio ? { ...actual, items } : actual;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [revisiones, cobroAlDia]);
  function revisionPrecio(indice: number): RevisionPrecio | null {
    return claveRevision ? revisiones[indice] ?? null : null;
  }
  // Bodega y otras partes activas de la cotización que se está editando: si
  // tiene otras partes, se le pueden quitar todas las líneas (se borra solo
  // esta parte; ver backend quitar_parte).
  const [parteEditada, setParteEditada] = useState<{ bodega: string; otrasPartes: string[] }>({ bodega: "", otrasPartes: [] });
  // Al editar la cotización completa: las otras partes (otras bodegas, mismo
  // número) que se guardan junto con la que se abrió (ver backend
  // _editar_cotizacion_completa). Vacío = se edita solo esta parte.
  const [otrasPartesIds, setOtrasPartesIds] = useState<number[]>([]);

  function abrirFormularioApartado(ordenInterna = false, trasladoA = "", maquila = false) {
    numeroAutomatico.current = "";
    esOrdenInterna.current = ordenInterna;
    setEditandoId(null);
    setOtrasPartesIds([]);
    setParteEditada({ bodega: "", otrasPartes: [] });
    // La encargada de la bodega solo traslada material de la suya: va fija;
    // un traslado empieza con un producto de stock (no lleva lámina por producir).
    setFormulario({
      ...FORMULARIO_VACIO, ordenInterna, trasladoA, maquila, bodegaId: bodegaFija,
      deSiigo: !trasladoA,
      items: [{ ...ITEM_VACIO, bodegaId: bodegaFija, modalidad: trasladoA ? "por_stock" : ITEM_VACIO.modalidad }],
    });
    setErrorFormularioApartado("");
    setDisponibilidadItems({});
    setResultadosBusquedaProducto({});
    setMostrarFormularioApartado(true);
  }

  /** Alerta de importación controlada: abre una cotización nueva de la
   *  empresa dueña del rollo para la otra empresa, con el rollo completo ya
   *  escogido. Al darle salida el rollo pasa a la compradora (ver
   *  venta_entre_empresas) y la alerta se cierra sola. */
  function abrirVentaRolloCompleto(venta: {
    rollo_id: number; referencia: string; codigo: string; metros: number; bodega_id: number;
    empresa_vende: string; empresa_compra: string; numero_cotizacion: string;
  }) {
    abrirFormularioApartado(false);
    const bodegaId = String(venta.bodega_id);
    const cliente = venta.empresa_compra === "ABG" ? "ASIA BUSINESS GROUP S.A.S." : venta.empresa_compra === "AR" ? "ARQUITEJAS S.A.S." : "";
    setFormulario((actual) => ({
      ...actual, empresa: venta.empresa_vende, bodegaId, cliente,
      observaciones: `Venta del rollo completo ${venta.referencia} (importación que solo se vende completa) para la cotización ${venta.numero_cotizacion}.`,
      items: [{
        ...ITEM_VACIO, modalidad: "rollo_completo", bodegaId, rolloId: venta.rollo_id, rolloResumen: venta.referencia,
        codigoInterno: venta.codigo, medida: String(venta.metros), cantidad: "1", descripcion: `ROLLO COMPLETO ${venta.referencia}`,
      }],
    }));
    ponerSiguienteNumero(venta.empresa_vende);
  }

  /** Abre el mismo formulario con los datos de la cotización para corregirla.
   *  Con varias partes (la misma cotización en varias bodegas) se abre
   *  completa: cada línea con su bodega, y al guardar se reparte sola. */
  function abrirEdicionApartado(ap: Apartado, otras: Apartado[] = []) {
    const partes = [ap, ...otras.filter((o) => o.id !== ap.id)];
    const nombresPartes = new Set(partes.map((p) => p.bodegaNombre));
    setEditandoId(ap.id);
    setOtrasPartesIds(partes.slice(1).map((p) => p.id));
    setParteEditada({
      bodega: ap.bodegaNombre,
      // Las partes que se editan juntas ya no cuentan como "otras".
      otrasPartes: partes.length > 1 ? [] : ap.otrasPartes.filter((o) => !nombresPartes.has(o)),
    });
    // La empresa de la cotización es la de la parte sin "-AR"/"-ABG" (si la hay).
    const empresaCotizacion = (partes.find((p) => p.numeroCotizacion === numeroSinEmpresa(p.numeroCotizacion)) ?? ap).empresa;
    esOrdenInterna.current = ap.ordenInterna;
    setFormulario({
      ordenInterna: ap.ordenInterna, maquila: ap.maquila, trasladoA: ap.trasladoA || "", siigoNumeroTraslado: ap.trasladoA ? ap.siigoNumero : "",
      bodegaId: String(ap.bodegaId), empresa: empresaCotizacion, materialEnCamino: partes.some((p) => (p.faltantes?.length ?? 0) > 0),
      numeroCotizacion: numeroSinEmpresa(ap.numeroCotizacion), cliente: ap.cliente, observaciones: ap.observaciones,
      deSiigo: Boolean(ap.siigoId || ap.siigoPendiente), clienteIdentificacion: ap.clienteIdentificacion || "", siigoVendedor: ap.siigoVendedor ? String(ap.siigoVendedor) : "",
      siigoCentroCosto: ap.siigoCentroCosto ? String(ap.siigoCentroCosto) : "",
      siigoIva: ap.siigoIva, siigoRetefuente: ap.siigoRetefuente, tipoCliente: ap.tipoCliente || "",
      // Todas las partes juntas, en el orden del formulario (sin orden guardado, por su id).
      items: partes.flatMap((parte) => parte.items.map((it) => ({ parte, it })))
        .sort((x, y) => ((x.it.orden ?? x.it.id) - (y.it.orden ?? y.it.id)) || x.it.id - y.it.id)
        .map(({ parte, it }) => {
        // La de la línea; en una parte vieja "-AR"/"-ABG", la de esa parte.
        const empresaMaterial = it.empresaMaterial || parte.empresa;
        return {
        ...ITEM_VACIO,
        id: it.id, modalidad: it.rolloId ? "rollo_completo" : it.modalidad, descripcion: it.descripcion, cantidad: String(it.cantidad),
        // Teja con la descripción de siempre ("10 TEJAS DE 5 MTS ARQUITECTONICA ..."): queda guiada; si no, libre como antes.
        ...(() => {
          const teja = it.modalidad === "por_rollo" && !it.rolloId && !it.tipoProducto ? leerDescripcionTeja(it.descripcion) : null;
          return { modeloTeja: teja ? teja.modelo : undefined, detalleTeja: teja?.detalle || "" };
        })(),
        rolloId: it.rolloId, rolloResumen: it.rolloReferencia,
        // Con material del cliente se edita el código de clasificación (sin "MAQ<id>-").
        codigoInterno: codigoReal(it.codigoInterno), medida: it.medida == null ? "" : String(it.medida), tipoProducto: it.tipoProducto || "",
        productoId: it.productoId, productoDescripcion: it.modalidad === "por_stock" ? it.descripcion : "",
        productoCodigo: it.productoCodigo || "", productoCalibre: it.productoCalibre || "", productoMetrosPorUnidad: it.productoMetrosPorUnidad ?? null,
        productoFamilia: it.productoFamilia || "",
        metrosConsumidos: it.metrosConsumidos, stockDescontado: it.stockDescontado,
        bodegaId: String(parte.bodegaId),
        empresa: empresaMaterial && empresaMaterial !== empresaCotizacion ? empresaMaterial : "",
        hayFisico: it.hayFisico, hayFisicoOriginal: it.hayFisico, deSegunda: it.deSegunda, productoSegunda: it.productoSegunda,
        // Lámina lisa sin conversión = queda lisa ("lisa" en el formulario, "" en el servidor).
        convertirEn: it.tipoProducto === "lamina_lisa" && !it.convertirEn ? "lisa" : (it.convertirEn || "caballete"), bodegaConversionId: it.bodegaConversionId ? String(it.bodegaConversionId) : "",
        laminasConvertidas: it.laminasConvertidas,
        siigoProducto: it.siigoProducto || "",
        // La que Planta sacó de stock en vez de producir se cobra en la línea original.
        siigoIncluido: it.siigoIncluido || (esStockEnVezDeProducir(it) && it.precio == null),
        valorLinea: it.precio == null || it.siigoCantidad == null ? ""
          : String(Math.round(it.precio * it.siigoCantidad * factorDelValor(ap.tipoCliente, siigo.impuestos?.iva) * 100) / 100).replace(".", ","),
        siigoCantidad: it.siigoCantidad == null ? "" : String(it.siigoCantidad), siigoCantidadManual: it.siigoCantidad != null,
        };
      }),
    });
    setErrorFormularioApartado("");
    setDisponibilidadItems({});
    setResultadosBusquedaProducto({});
    setMostrarFormularioApartado(true);
  }

  function cerrarFormularioApartado() {
    setEditandoId(null);
    setOtrasPartesIds([]);
    setMostrarFormularioApartado(false);
    setErrorFormularioApartado("");
    setDisponibilidadItems({});
    setResultadosBusquedaProducto({});
  }

  function marcarMaterialEnCamino(valor: boolean) {
    setFormulario((actual) => ({ ...actual, materialEnCamino: valor }));
  }

  // El número que la pantalla puso sola: si no lo cambiaron a mano, al
  // cambiar la empresa se reemplaza por el consecutivo de la otra.
  const numeroAutomatico = useRef("");
  // Una orden interna lleva su propio consecutivo ("OI-0001").
  const esOrdenInterna = useRef(false);
  async function ponerSiguienteNumero(empresa: string) {
    if (!empresa) return;
    try {
      const numero = (await api.get<{ numero: string }>(
        `/apartados/siguiente-numero?empresa=${encodeURIComponent(empresa)}${esOrdenInterna.current ? "&orden_interna=true" : ""}`,
      ))?.numero ?? "";
      if (!numero) return;
      setFormulario((actual) => {
        if (actual.numeroCotizacion.trim() && actual.numeroCotizacion !== numeroAutomatico.current) return actual;
        numeroAutomatico.current = numero;
        return { ...actual, numeroCotizacion: numero };
      });
    } catch {
      // Sin número sugerido: lo escriben a mano.
    }
  }

  function actualizarCampoApartado(campo: keyof FormularioApartado, valor: string) {
    if (campo !== "empresa") {
      setFormulario((actual) => ({ ...actual, [campo]: valor }));
      return;
    }
    // "Esta cotización es de": las líneas sin empresa propia siguen a la
    // cotización, así que su producto de stock (que es de una empresa) se
    // vuelve a elegir y su disponibilidad se vuelve a consultar.
    setFormulario((actual) => ({
      ...actual, empresa: valor,
      items: actual.items.map((item) => (item.empresa || item.id || item.modalidad !== "por_stock" ? item
        : { ...item, productoId: null, productoCodigo: "", productoDescripcion: "", busquedaProducto: "" })),
    }));
    formulario.items.forEach((item, indice) => {
      if (!item.empresa && item.modalidad === "por_rollo" && item.codigoInterno) {
        consultarDisponibilidadItem(indice, item.codigoInterno, undefined, valor);
      }
    });
    if (!editandoId) ponerSiguienteNumero(valor);
  }

  // Datos de Siigo de la cotización (casillas y textos).
  function actualizarCampoSiigo(campo: "clienteIdentificacion" | "siigoVendedor" | "siigoCentroCosto" | "siigoIva" | "siigoRetefuente" | "tipoCliente", valor: string | boolean) {
    setFormulario((actual) => ({ ...actual, [campo]: valor }));
  }

  // Empresa de la que sale el material de UNA línea.
  function cambiarEmpresaItem(indice: number, empresa: string) {
    const item = formulario.items[indice];
    setFormulario((actual) => ({
      ...actual,
      items: actual.items.map((it, i) => (i === indice
        ? { ...it, empresa: empresa === actual.empresa ? "" : empresa, productoId: null, productoCodigo: "", productoDescripcion: "", busquedaProducto: "" }
        : it)),
    }));
    setResultadosBusquedaProducto((actual) => {
      const { [indice]: _quitado, ...resto } = actual;
      return resto;
    });
    if (item?.modalidad === "por_rollo" && item.codigoInterno) {
      consultarDisponibilidadItem(indice, item.codigoInterno, undefined, empresa || formulario.empresa);
    } else {
      setDisponibilidadItems((actual) => {
        const { [indice]: _quitado, ...resto } = actual;
        return resto;
      });
    }
  }

  function empresaDeItem(indice: number) {
    return formulario.items[indice]?.empresa || formulario.empresa;
  }

  // Bodega de donde sale una línea: la suya o, si no tiene, la de la cotización.
  function bodegaDeItem(indice: number) {
    return formulario.items[indice]?.bodegaId || formulario.bodegaId;
  }

  // Cambiar la bodega de UNA línea: el mismo producto de stock sale de la
  // otra bodega (el backend usa su fila allá, ver producto_en_bodega) y solo
  // se vuelve a consultar cuánto hay; la de rollo también se vuelve a
  // consultar en la nueva. El rollo completo escogido sí se borra: ese rollo
  // está en la bodega anterior.
  function cambiarBodegaItem(indice: number, bodegaId: string, conservarSiempre = false) {
    const item = formulario.items[indice];
    const conservar = conservarSiempre || (item?.modalidad === "por_stock" && Boolean(item.productoId));
    setFormulario((actual) => ({
      ...actual,
      items: actual.items.map((it, i) => (i === indice
        ? (conservar ? { ...it, bodegaId }
          : { ...it, bodegaId, productoId: null, productoCodigo: "", productoDescripcion: "", busquedaProducto: "", rolloId: null, rolloResumen: "", busquedaRollo: "" })
        : it)),
    }));
    if (conservar && item?.modalidad === "por_stock" && item.productoId) {
      consultarDisponibilidadProductoItem(indice, item.productoId, bodegaId);
      return;
    }
    setDisponibilidadItems((actual) => {
      const { [indice]: _quitado, ...resto } = actual;
      return resto;
    });
    setResultadosBusquedaProducto((actual) => {
      const { [indice]: _quitado, ...resto } = actual;
      return resto;
    });
    if (item?.modalidad === "por_rollo" && item.codigoInterno) {
      consultarDisponibilidadItem(indice, item.codigoInterno, bodegaId || formulario.bodegaId);
    }
    if (item?.modalidad === "rollo_completo") cargarRollosParaApartar(bodegaId || formulario.bodegaId);
  }

  // La línea nueva arranca con la bodega y la empresa de la anterior.
  function agregarItemApartado() {
    setFormulario((actual) => {
      const anterior = actual.items[actual.items.length - 1];
      // En un traslado la línea nueva empieza como producto de stock (también puede llevar material por rollo).
      return { ...actual, items: [...actual.items, { ...ITEM_VACIO, bodegaId: anterior?.bodegaId || bodegaFija, empresa: anterior?.empresa || "",
        modalidad: actual.trasladoA ? "por_stock" : ITEM_VACIO.modalidad }] };
    });
  }

  // Línea nueva en la mitad: queda antes de la línea `indice`, con la bodega y la empresa de esa línea.
  function insertarItemApartado(indice: number) {
    setFormulario((actual) => {
      const vecina = actual.items[indice] ?? actual.items[actual.items.length - 1];
      const nueva = { ...ITEM_VACIO, bodegaId: vecina?.bodegaId || bodegaFija, empresa: vecina?.empresa || "",
        modalidad: actual.trasladoA ? "por_stock" : ITEM_VACIO.modalidad };
      return { ...actual, items: [...actual.items.slice(0, indice), nueva, ...actual.items.slice(indice)] };
    });
    setDisponibilidadItems((actual) => insertarPosicion(actual, indice));
    setResultadosBusquedaProducto((actual) => insertarPosicion(actual, indice));
    consultasDisponibilidad.current = insertarPosicion(consultasDisponibilidad.current, indice);
  }

  // Sube (-1) o baja (+1) una línea: cambia de puesto con el producto visible
  // de al lado (las líneas «(de stock)» van ocultas y no cuentan). Así queda
  // en la cotización, en la hoja impresa y en Siigo.
  function moverItemApartado(indice: number, direccion: -1 | 1) {
    const items = formulario.items;
    let destino = indice + direccion;
    while (destino >= 0 && destino < items.length && esStockEnVezDeProducir(items[destino])) destino += direccion;
    if (destino < 0 || destino >= items.length) return;
    setFormulario((actual) => {
      const nuevos = [...actual.items];
      [nuevos[indice], nuevos[destino]] = [nuevos[destino], nuevos[indice]];
      return { ...actual, items: nuevos };
    });
    setDisponibilidadItems((actual) => cambiarPosiciones(actual, indice, destino));
    setResultadosBusquedaProducto((actual) => cambiarPosiciones(actual, indice, destino));
    consultasDisponibilidad.current = cambiarPosiciones(consultasDisponibilidad.current, indice, destino);
  }

  function quitarItemApartado(indice: number) {
    setFormulario((actual) => ({ ...actual, items: actual.items.filter((_, i) => i !== indice) }));
    // Disponibilidad y búsquedas se guardan por POSICIÓN de la línea: al quitar
    // una, las siguientes suben un puesto y sus datos tienen que subir con
    // ellas. Antes se quedaban en la posición vieja y la línea de al lado
    // mostraba la disponibilidad de otro código.
    setDisponibilidadItems((actual) => quitarPosicion(actual, indice));
    setResultadosBusquedaProducto((actual) => quitarPosicion(actual, indice));
    consultasDisponibilidad.current = quitarPosicion(consultasDisponibilidad.current, indice);
  }

  function actualizarItemApartado(indice: number, campo: keyof ItemFormulario, valor: string | boolean) {
    setFormulario((actual) => ({
      ...actual,
      items: actual.items.map((item, i) => (i === indice ? conDescripcionTeja({
        ...item, [campo]: valor,
        // Otro tipo de pieza (teja -> caballete...): la descripción era de la anterior.
        ...(campo === "tipoProducto" && valor !== item.tipoProducto ? { descripcion: "" } : {}),
        // Si la línea acaba de cambiar y el servidor no ha dicho cómo se cobra, el
        // valor se calcula cuando responda (y no se borra el precio recién escrito).
        ...(campo !== "precioUnidad" ? {}
          : cobroAlDia ? { valorLinea: valorDeLinea(String(valor), item.cantidadCobro) }
          : { valorLinea: "", cantidadCobro: undefined, cobroPor: undefined }),
        // Cambió lo que define cuánto material lleva: los kilos/cm de Siigo se
        // recalculan aunque los hubieran escrito a mano (o vinieran guardados),
        // si no, 2 tejas de 4 m quedaban con los kilos de 1.
        ...(CAMPOS_QUE_CAMBIAN_LA_CANTIDAD_SIIGO.includes(campo) ? { siigoCantidadManual: false } : {}),
      }, actual) : item)),
    }));
  }

  // Cambiar la modalidad de una línea limpia los campos de la otra modalidad
  // (y su disponibilidad/búsqueda ya consultada), para no arrastrar datos de
  // un modo al otro por accidente.
  // Caballetes o flanches "por fabricar" que la bodega YA TIENE HECHOS: se
  // ofrece sacarlos de stock (ver GET /apartados/stock-hecho).
  type StockHecho = { producto: Record<string, unknown>; disponible: number };
  const [stockHecho, setStockHecho] = useState<Record<number, StockHecho[]>>({});
  const claveStockHecho = JSON.stringify(formulario.items.map((it, i) => (
    it.modalidad === "por_rollo" && ["caballete", "flanche"].includes(it.tipoProducto) && it.codigoInterno.trim()
      && !(it.metrosConsumidos ?? 0) ? [i, it.codigoInterno.trim().toUpperCase(), it.tipoProducto, String(it.medida), bodegaDeItem(i), desarrolloEnTexto(it.descripcion)] : null)));
  useEffect(() => {
    const lineas = (JSON.parse(claveStockHecho) as ([number, string, string, string, string, string] | null)[]).filter(Boolean) as [number, string, string, string, string, string][];
    if (!lineas.length) { setStockHecho({}); return; }
    const espera = setTimeout(async () => {
      const nuevo: Record<number, StockHecho[]> = {};
      await Promise.all(lineas.map(async ([i, codigo, tipo, medida, bodega, desarrollo]) => {
        if (!bodega) return;
        try {
          const medidaNum = numeroDe(medida);
          const datos = await api.get<StockHecho[]>(`/apartados/stock-hecho?codigo_interno=${encodeURIComponent(codigo)}`
            + `&tipo_producto=${tipo}&bodega_id=${bodega}${medidaNum > 0 ? `&medida=${medidaNum}` : ""}${desarrollo ? `&desarrollo=${desarrollo}` : ""}`);
          if (datos?.length) nuevo[i] = datos;
        } catch { /* sin sugerencia */ }
      }));
      setStockHecho(nuevo);
    }, 600);
    return () => clearTimeout(espera);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [claveStockHecho]);

  function usarStockHecho(indice: number, opcion: StockHecho) {
    const original = formulario.items[indice];
    cambiarModalidadItem(indice, "por_stock");
    // Una línea que ya existía pasa a ser una nueva de stock (la de fabricar se quita al guardar).
    setFormulario((actual) => ({
      ...actual,
      items: actual.items.map((item, i) => (i === indice ? { ...item, id: undefined, metrosConsumidos: undefined, tipoProducto: "" } : item)),
    }));
    seleccionarProductoParaItem(indice, opcion.producto);
    // Caballetes y flanches de stock van en metros: las piezas por su largo (3 m si no dice).
    const largoPieza = numeroDe(original?.medida ?? "") || 3;
    const metros = Math.round(numeroDe(original?.cantidad ?? "") * largoPieza * 100) / 100;
    if (metros > 0) {
      setFormulario((actual) => ({
        ...actual, items: actual.items.map((item, i) => (i === indice ? { ...item, cantidad: String(metros) } : item)),
      }));
    }
    // Siigo cobra el caballete/flanche de stock por kilo con el largo que dice la
    // descripción ("DE 3 MTS"): si no lo dice, se le pone el de la línea.
    const medida = numeroDe(original?.medida ?? "");
    if (original && medida > 0 && !/\bDE\s+\d/i.test(original.descripcion)) {
      const pieza = original.tipoProducto === "flanche" ? "FLANCHES" : "CABALLETES";
      const base = original.descripcion.trim() || String((opcion.producto as { descripcion?: string }).descripcion || "");
      const descripcion = `${original.cantidad} ${pieza} DE ${String(medida).replace(".", ",")} MTS ${base}`.trim();
      setFormulario((actual) => ({
        ...actual, items: actual.items.map((item, i) => (i === indice ? { ...item, descripcion } : item)),
      }));
    }
    setStockHecho((actual) => { const { [indice]: _q, ...resto } = actual; return resto; });
  }

  function cambiarModalidadItem(indice: number, modalidad: string) {
    setFormulario((actual) => ({
      ...actual,
      items: actual.items.map((item, i) => (i === indice ? {
        ...item, modalidad,
        // Solo una línea de stock (el capuchón) va incluida en otra de Siigo.
        siigoIncluido: modalidad === "por_stock" ? item.siigoIncluido : false,
        // "Material de las dos empresas" es solo para lámina por producir.
        empresa: modalidad !== "por_rollo" && item.empresa === AMBAS_EMPRESAS ? "" : item.empresa,
        codigoInterno: "", medida: "",
        // La descripción era del tipo anterior (ej. «TEJAS» de material por rollo): no pasa al nuevo.
        descripcion: modalidad === item.modalidad ? item.descripcion : "",
        productoId: null, productoCodigo: "", productoDescripcion: "", busquedaProducto: "",
        rolloId: null, rolloResumen: "", busquedaRollo: "",
        cantidad: modalidad === "rollo_completo" ? "1" : (item.modalidad === "rollo_completo" ? "" : item.cantidad),
      } : item)),
    }));
    if (modalidad === "rollo_completo") cargarRollosParaApartar(formulario.items[indice]?.bodegaId || formulario.bodegaId);
    setDisponibilidadItems((actual) => {
      const { [indice]: _quitado, ...resto } = actual;
      return resto;
    });
    setResultadosBusquedaProducto((actual) => {
      const { [indice]: _quitado, ...resto } = actual;
      return resto;
    });
  }

  const [disponibilidadItems, setDisponibilidadItems] = useState<Record<number, Record<string, unknown>>>({});

  // Rollo completo: rollos de cada bodega que se pueden vender enteros.
  const [rollosParaApartar, setRollosParaApartar] = useState<Record<string, RolloParaApartar[] | "cargando" | "error">>({});
  async function cargarRollosParaApartar(bodegaId: string, forzar = false) {
    if (!bodegaId || (!forzar && rollosParaApartar[bodegaId] && rollosParaApartar[bodegaId] !== "error")) return;
    setRollosParaApartar((actual) => ({ ...actual, [bodegaId]: "cargando" }));
    try {
      const datos = await api.get<Record<string, unknown>[]>(`/apartados/rollos-para-apartar?bodega_id=${bodegaId}`) || [];
      setRollosParaApartar((actual) => ({ ...actual, [bodegaId]: datos.map((r) => ({
        id: Number(r.id), identificadorRollo: String(r.identificador_rollo ?? ""), codigoInterno: String(r.codigo_interno ?? ""),
        descripcion: String(r.descripcion ?? ""), colorMaterial: String(r.color_material ?? ""), empresa: String(r.empresa ?? ""),
        pesoNeto: r.peso_neto == null ? null : Number(r.peso_neto), metrosDisponibles: Number(r.metros_disponibles ?? 0),
        pesoActualKg: r.peso_actual_kg == null ? null : Number(r.peso_actual_kg),
        enCamino: Boolean(r.en_camino),
      })) }));
    } catch {
      setRollosParaApartar((actual) => ({ ...actual, [bodegaId]: "error" }));
    }
  }
  function seleccionarRolloCompleto(indice: number, rollo: RolloParaApartar | null, descripcion = "") {
    setFormulario((actual) => ({
      ...actual,
      items: actual.items.map((it, i) => (i === indice ? {
        ...it, rolloId: rollo?.id ?? null, rolloResumen: rollo?.identificadorRollo ?? "", busquedaRollo: "",
        codigoInterno: rollo?.codigoInterno ?? "", medida: rollo ? String(rollo.metrosDisponibles) : "", cantidad: "1",
        descripcion: rollo ? (it.descripcion.trim() ? it.descripcion : descripcion) : "",
      } : it)),
    }));
  }

  // La consulta de disponibilidad más reciente de cada línea. Si llega tarde
  // la respuesta de una anterior (ej. se cambió la empresa dos veces seguidas
  // con internet lento), se descarta: antes podía quedar en pantalla la
  // disponibilidad de la otra empresa. Va por posición y sube con la línea al
  // quitar una de arriba (ver quitarItemApartado).
  const consultasDisponibilidad = useRef<Record<number, object>>({});
  function iniciarConsultaDisponibilidad(indice: number) {
    const consulta = {};
    consultasDisponibilidad.current = { ...consultasDisponibilidad.current, [indice]: consulta };
    return consulta;
  }
  function posicionDeConsulta(consulta: object) {
    const encontrada = Object.entries(consultasDisponibilidad.current).find(([, c]) => c === consulta);
    return encontrada ? Number(encontrada[0]) : null;
  }

  // POR_ROLLO: disponibilidad por código de clasificación (comportamiento original).
  async function consultarDisponibilidadItem(indice: number, codigoInterno: string, bodegaElegida?: string, empresaElegida?: string) {
    const bodega = bodegaElegida ?? bodegaDeItem(indice);
    const codigo = codigoInterno.trim();
    const consulta = iniciarConsultaDisponibilidad(indice);
    // Con material del cliente no se mira lo nuestro: el material lo trae él.
    if (!codigo || formulario.maquila) {
      setDisponibilidadItems((actual) => {
        const { [indice]: _quitado, ...resto } = actual;
        return resto;
      });
      return;
    }
    if (!bodega) {
      setDisponibilidadItems((actual) => ({ ...actual, [indice]: { cargando: false, sinBodega: true } }));
      return;
    }
    setDisponibilidadItems((actual) => ({ ...actual, [indice]: { cargando: true } }));
    try {
      // Solo lo de la empresa del material: el mismo código existe en Arquitejas y en Asia.
      const empresa = empresaElegida ?? empresaDeItem(indice);
      const datos = await api.get(`/apartados/disponibilidad?codigo_interno=${encodeURIComponent(codigo)}&bodega_id=${bodega}&empresa=${encodeURIComponent(empresa)}`);
      const posicion = posicionDeConsulta(consulta);
      if (posicion === null) return;
      setDisponibilidadItems((actual) => ({ ...actual, [posicion]: { cargando: false, datos: disponibilidadCodigoDesdeApi(datos as Record<string, unknown>) } }));
    } catch {
      const posicion = posicionDeConsulta(consulta);
      if (posicion === null) return;
      setDisponibilidadItems((actual) => ({ ...actual, [posicion]: { cargando: false, error: true } }));
    }
  }

  // POR_STOCK: disponibilidad de un Producto concreto ya seleccionado.
  async function consultarDisponibilidadProductoItem(indice: number, productoId: number, bodegaElegida?: string) {
    const consulta = iniciarConsultaDisponibilidad(indice);
    setDisponibilidadItems((actual) => ({ ...actual, [indice]: { cargando: true } }));
    try {
      const datos = await api.get(`/apartados/disponibilidad-producto?producto_id=${productoId}&bodega_id=${bodegaElegida ?? bodegaDeItem(indice)}`);
      const posicion = posicionDeConsulta(consulta);
      if (posicion === null) return;
      setDisponibilidadItems((actual) => ({ ...actual, [posicion]: { cargando: false, datos: disponibilidadProductoDesdeApi(datos as Record<string, unknown>) } }));
    } catch {
      const posicion = posicionDeConsulta(consulta);
      if (posicion === null) return;
      setDisponibilidadItems((actual) => ({ ...actual, [posicion]: { cargando: false, error: true } }));
    }
  }

  const [resultadosBusquedaProducto, setResultadosBusquedaProducto] = useState<Record<number, Record<string, unknown>[]>>({});

  // Busca productos por texto libre (código o descripción) para elegir uno
  // como línea POR_STOCK -- mismo endpoint que ya usa Inventario.
  // Búsqueda de productos: espera a que se deje de escribir y solo muestra la
  // respuesta de lo ÚLTIMO escrito en esa línea. Antes buscaba con cada letra
  // y la respuesta de "p" (casi todo) llegaba después que la de "perfil" y
  // reemplazaba la lista.
  const busquedaPendiente = useRef<Record<number, ReturnType<typeof setTimeout>>>({});
  const ultimaBusqueda = useRef<Record<number, string>>({});

  function buscarProductoParaItem(indice: number, texto: string) {
    actualizarItemApartado(indice, "busquedaProducto", texto);
    const consulta = texto.trim();
    ultimaBusqueda.current[indice] = consulta;
    clearTimeout(busquedaPendiente.current[indice]);
    if (consulta.length < 2 || !bodegaDeItem(indice)) {
      setResultadosBusquedaProducto((actual) => {
        const { [indice]: _quitado, ...resto } = actual;
        return resto;
      });
      return;
    }
    busquedaPendiente.current[indice] = setTimeout(async () => {
      try {
        // Solo productos de la empresa del material (el mismo código existe en las dos).
        const datos = await api.get(`/apartados/productos?busqueda=${encodeURIComponent(consulta)}&bodega_id=${bodegaDeItem(indice)}`
          + `&empresa=${encodeURIComponent(empresaDeItem(indice))}`);
        if (ultimaBusqueda.current[indice] !== consulta) return; // ya escribió otra cosa
        setResultadosBusquedaProducto((actual) => ({ ...actual, [indice]: datos as Record<string, unknown>[] }));
      } catch {
        if (ultimaBusqueda.current[indice] === consulta) setResultadosBusquedaProducto((actual) => ({ ...actual, [indice]: [] }));
      }
    }, 300);
  }

  function seleccionarProductoParaItem(indice: number, productoApi: Record<string, unknown>) {
    clearTimeout(busquedaPendiente.current[indice]);
    ultimaBusqueda.current[indice] = "";
    const producto = productoDesdeApi(productoApi);
    setFormulario((actual) => ({
      ...actual,
      items: actual.items.map((item, i) => (i === indice ? {
        ...item, productoId: producto.id, productoCodigo: producto.codigo, productoDescripcion: producto.descripcion,
        productoCalibre: producto.calibre, productoMetrosPorUnidad: producto.metrosPorUnidad, productoFamilia: producto.familia,
        busquedaProducto: "", hayFisico: false, deSegunda: false, productoSegunda: producto.stockSegunda || 0,
        // La descripción de un producto de stock la pone el sistema (el nombre
        // del producto, o su código si no tiene) y no se puede cambiar.
        descripcion: producto.descripcion || producto.codigo,
      } : item)),
    }));
    setResultadosBusquedaProducto((actual) => {
      const { [indice]: _quitado, ...resto } = actual;
      return resto;
    });
    consultarDisponibilidadProductoItem(indice, producto.id);
  }

  async function crearApartado(evento: { preventDefault: () => void }) {
    evento.preventDefault();
    // Abierto como traslado aunque hayan borrado el destino (queda " "): se pide escribirlo.
    const esTraslado = formulario.trasladoA !== "";
    if (esTraslado && !formulario.trasladoA.trim()) {
      setErrorFormularioApartado("Escribe a qué bodega va el traslado (ej. San Gil).");
      return;
    }
    if (!formulario.empresa) {
      setErrorFormularioApartado(esTraslado ? "Elige de qué empresa es el material." : "Elige de qué empresa es la cotización: Arquitejas o Asia Business.");
      return;
    }
    const flancheMal = formulario.items.findIndex((i) => problemaDesarrollo(i));
    if (flancheMal >= 0) {
      setErrorFormularioApartado(`Producto ${flancheMal + 1}: ${problemaDesarrollo(formulario.items[flancheMal])}`);
      return;
    }
    const sinModelo = formulario.items.findIndex((i) => esTejaGuiada(i, formulario) && !i.modeloTeja);
    if (sinModelo >= 0) {
      setErrorFormularioApartado(`Producto ${sinModelo + 1}: elige el modelo de la teja.`);
      return;
    }
    const noCuadra = formulario.items.findIndex((i) => esTejaGuiada(i, formulario) && modeloQueNoCuadra(i.modeloTeja || "", i.codigoInterno));
    if (noCuadra >= 0) {
      const it = formulario.items[noCuadra];
      setErrorFormularioApartado(`Producto ${noCuadra + 1}: ${modeloQueNoCuadra(it.modeloTeja || "", it.codigoInterno)}`);
      return;
    }
    const conCantidad = formulario.items.findIndex((i) => esTejaGuiada(i, formulario) && cantidadEnDetalle(i.detalleTeja || ""));
    if (conCantidad >= 0) {
      const sobra = cantidadEnDetalle(formulario.items[conCantidad].detalleTeja || "");
      setErrorFormularioApartado(`Producto ${conCantidad + 1}: quita «${sobra}» del detalle. La cantidad y la medida van en sus campos.`);
      return;
    }
    if (formulario.items.some((_, indice) => !bodegaDeItem(indice))) {
      setErrorFormularioApartado("Elige de qué bodega sale cada producto.");
      return;
    }
    // La que va a Siigo: el número lo pone Siigo (al crearla) y no se cambia.
    const enSiigo = siigo.enSiigo;
    if (!enSiigo && !esTraslado && !formulario.numeroCotizacion.trim()) {
      setErrorFormularioApartado("Indica el número de cotización.");
      return;
    }
    if (enSiigo) {
      const numeroLinea = formulario.items.findIndex((i) => !i.siigoIncluido
        && (!i.siigoProducto.trim() || !i.valorLinea.trim() || !(numeroDe(i.siigoCantidad) > 0)));
      // Si Siigo no responde no hay lista de vendedores: se guarda y queda pendiente de Siigo.
      const falta = !formulario.clienteIdentificacion.replace(/[^0-9A-Za-z]/g, "") ? "Escribe la cédula o NIT del cliente."
        : !formulario.siigoVendedor && siigo.vendedores !== "error" ? "Elige el vendedor de Siigo."
        : !formulario.siigoCentroCosto && (siigo.centrosCosto?.length ?? 0) > 0 ? "Elige el centro de costo."
        : !formulario.tipoCliente && !editandoId ? "Elige el tipo de cliente (cliente final, mayorista o exento)."
        : formulario.items.every((i) => i.siigoIncluido) ? "Al menos un producto tiene que subir a Siigo: todos están marcados «va incluido con otra línea»."
        : numeroLinea >= 0 ? `Producto ${numeroLinea + 1}: falta el producto de Siigo, la cantidad (${siigo.unidadDe(formulario.items[numeroLinea])}) o el precio.`
        : !cobroAlDia ? "Espera un momento: se está calculando el valor de los productos." : "";
      if (falta) {
        setErrorFormularioApartado(falta);
        return;
      }
      // Lámina por rollo: la descripción dice qué es (arquitectónica, colonial...) y con eso se revisa el precio.
      const sinDescripcion = !formulario.tipoCliente ? -1
        : formulario.items.findIndex((item) => item.modalidad === "por_rollo" && !item.descripcion.trim());
      if (sinDescripcion >= 0) {
        setErrorFormularioApartado(`Producto ${sinDescripcion + 1}: escribe la descripción (ej. 10 TEJAS DE 5 MTS ARQUITECTONICA CAL 30 (0,27) AZUL).`);
        return;
      }
      // Los dueños (permiso de precios) pueden dejar un precio por debajo de la lista.
      const puedeBajarPrecio = (sesion?.permisos || []).includes("precios");
      const bajo = puedeBajarPrecio ? undefined : formulario.items.map((_, i) => ({ i, r: revisionPrecio(i) })).find((x) => x.r?.bajo);
      if (bajo?.r) {
        setErrorFormularioApartado(`Producto ${bajo.i + 1}: va en ${pesosPorMetro(bajo.r.porUnidad ?? 0)} ${NOMBRE_UNIDAD_PRECIO[bajo.r.unidad] || ""} y la lista es ${pesosPorMetro(bajo.r.minimo ?? 0)}. Súbele el precio.`);
        return;
      }
    }
    if (formulario.items.length === 0 && !(editandoId && parteEditada.otrasPartes.length > 0)) {
      setErrorFormularioApartado("Agrega al menos un producto solicitado.");
      return;
    }
    for (const item of formulario.items) {
      if (!(Number(item.cantidad) > 0)) {
        setErrorFormularioApartado("Cada producto solicitado necesita una cantidad mayor a cero.");
        return;
      }
      if (item.modalidad === "por_stock" && esPorcelanato(item.productoFamilia) && !esCantidadDeCajas(Number(item.cantidad))) {
        setErrorFormularioApartado(`${item.productoCodigo || "El porcelanato"}: se vende por caja o media caja (ej. 10 o 10,5).`);
        return;
      }
      if (item.modalidad === "rollo_completo") {
        if (!item.rolloId) {
          setErrorFormularioApartado("Elige el rollo de cada línea de rollo completo.");
          return;
        }
        continue;
      }
      if (item.modalidad === "por_stock") {
        if (!item.productoId) {
          setErrorFormularioApartado("Selecciona un producto para cada línea de stock.");
          return;
        }
      } else if (!item.codigoInterno || !(Number(item.medida) > 0)) {
        setErrorFormularioApartado("Cada línea de rollo necesita código de clasificación y medida mayores a cero.");
        return;
      }
    }
    setGuardandoApartado(true);
    setErrorFormularioApartado("");
    try {
      const enviar = editandoId ? (cuerpo: unknown) => api.put(`/apartados/${editandoId}`, cuerpo) : (cuerpo: unknown) => api.post("/apartados", cuerpo);
      const guardada = await enviar({
        bodega_id: Number(bodegaDeItem(0) || formulario.bodegaId),
        material_en_camino: formulario.materialEnCamino,
        // El de una cotización nueva para Siigo lo pone Siigo (el backend ignora este).
        // El de un traslado lo pone el sistema ("TR-0001").
        numero_cotizacion: esTraslado ? "TR" : enSiigo && !editandoId ? "SIIGO" : formulario.numeroCotizacion.trim(),
        traslado_a: formulario.trasladoA.trim(),
        siigo_numero_traslado: esTraslado ? formulario.siigoNumeroTraslado.trim() : "",
        empresa: formulario.empresa,
        cliente: formulario.cliente.trim(),
        observaciones: formulario.observaciones,
        orden_interna: formulario.ordenInterna,
        maquila: formulario.maquila,
        cliente_identificacion: formulario.ordenInterna ? "" : formulario.clienteIdentificacion.trim(),
        siigo_iva: formulario.siigoIva, siigo_retefuente: formulario.siigoRetefuente,
        tipo_cliente: siigo.enSiigo ? formulario.tipoCliente : "",
        siigo_vendedor: formulario.siigoVendedor ? Number(formulario.siigoVendedor) : null,
        siigo_centro_costo: formulario.siigoCentroCosto ? Number(formulario.siigoCentroCosto) : null,
        ...(editandoId && otrasPartesIds.length ? { otras_partes_ids: otrasPartesIds } : {}),
        items: formulario.items.map((i, orden) => {
          // Cada línea dice de qué bodega y de qué empresa sale: el backend
          // guarda una parte por (bodega, empresa) con el mismo número.
          const bodega_id = Number(i.bodegaId || formulario.bodegaId);
          const empresa = i.empresa || formulario.empresa;
          const datosSiigo = {
            siigo_producto: i.siigoProducto.trim(),
            // Siigo pide precio SIN IVA por kilo/cm/unidad: el valor de la línea (con IVA) sin el IVA,
            // entre la cantidad (6 decimales, así el total da exacto). Un 0
            // escrito vale (ej. un traslado sin valor); vacío es que falta.
            precio: i.valorLinea.trim() && numeroDe(i.siigoCantidad) > 0
              ? Math.round(numeroDe(i.valorLinea) / factorDelValor(formulario.tipoCliente, siigo.impuestos?.iva) / numeroDe(i.siigoCantidad) * 1e6) / 1e6 : null,
            siigo_cantidad: numeroDe(i.siigoCantidad) > 0 ? numeroDe(i.siigoCantidad) : null,
            siigo_incluido: Boolean(i.siigoIncluido),
          };
          if (i.modalidad === "rollo_completo") {
            return { id: i.id, orden, bodega_id, empresa, modalidad: "por_rollo", rollo_id: i.rolloId, descripcion: i.descripcion, cantidad: 1,
              codigo_interno: i.codigoInterno || undefined, medida: Number(i.medida) || undefined, ...datosSiigo };
          }
          return i.modalidad === "por_stock"
            // "Cortar a (m)" es opcional en una línea de stock (ej. teja UPVC de 11,80 cortada a 7).
            ? { id: i.id, orden, bodega_id, empresa, modalidad: "por_stock", producto_id: i.productoId, descripcion: i.descripcion, cantidad: Number(i.cantidad), ...datosSiigo,
                hay_fisico: Boolean(i.hayFisico), de_segunda: Boolean(i.deSegunda),
                // En una orden interna, una línea de stock son tiras de desarrollo 40 que se convierten en caballetes.
                ...(formulario.ordenInterna ? { convertir_en: "caballete" } : {}),
                medida: Number(String(i.medida).replace(",", ".")) > 0 ? Number(String(i.medida).replace(",", ".")) : undefined }
            : { id: i.id, orden, bodega_id, empresa, modalidad: "por_rollo", codigo_interno: i.codigoInterno, descripcion: conDescripcionTeja(i, formulario).descripcion, cantidad: Number(i.cantidad), medida: Number(i.medida),
                tipo_producto: i.tipoProducto || "", ...datosSiigo,
                ...(i.tipoProducto === "lamina_lisa" ? {
                  convertir_en: i.convertirEn === "lisa" ? "" : (i.convertirEn || "caballete"),
                  bodega_conversion_id: i.convertirEn !== "lisa" && i.bodegaConversionId ? Number(i.bodegaConversionId) : null,
                } : {}) };
        }),
      });
      // Se guardó, pero si Siigo falló queda pendiente: que se sepa por qué.
      const registro = (guardada || {}) as { numero_cotizacion?: string; siigo_numero?: string; siigo_pendiente?: boolean; siigo_error?: string };
      setAvisoSiigo(registro.siigo_pendiente
        ? { tipo: "pendiente", texto: `La cotización se guardó como ${registro.numero_cotizacion}, pero no se pudo ${editandoId && registro.siigo_numero ? "actualizar" : "subir"} a Siigo: ${registro.siigo_error} Corrígelo y usa «${registro.siigo_numero ? "Actualizar" : "Subir"} a Siigo» en la lista.` }
        : enSiigo && registro.siigo_numero
          ? { tipo: "ok", texto: `Cotización ${registro.numero_cotizacion} ${editandoId ? "actualizada" : "creada"} en Siigo (${registro.siigo_numero}).` }
          : null);
      await cargarApartados();
      setMostrarFormularioApartado(false);
      setEditandoId(null);
      setOtrasPartesIds([]);
    } catch (err) {
      setErrorFormularioApartado(err instanceof ErrorApi ? err.message : editandoId ? "No se pudieron guardar los cambios." : "No se pudo crear el apartado.");
    } finally {
      setGuardandoApartado(false);
    }
  }

  const [errorAccionApartado, setErrorAccionApartado] = useState("");

  // Línea de stock descontada que no salió (ej. del Excel sin stock): vuelve
  // a la bodega y queda libre para cambiarla en el formulario.
  async function devolverLineaABodega(indice: number) {
    const id = formulario.items[indice]?.id;
    if (!id) return;
    setErrorFormularioApartado("");
    try {
      await api.post(`/apartados/items/${id}/devolver-a-bodega`, {});
      setFormulario((actual) => ({
        ...actual,
        items: actual.items.map((it) => (it.id === id ? { ...it, stockDescontado: false, hayFisico: false, hayFisicoOriginal: false } : it)),
      }));
      await cargarApartados();
    } catch (err) {
      setErrorFormularioApartado(err instanceof ErrorApi ? err.message : "No se pudo devolver la línea a la bodega.");
    }
  }

  // Resultado del último envío a Siigo (se muestra arriba de la lista).
  const [avisoSiigo, setAvisoSiigo] = useState<{ tipo: "ok" | "pendiente"; texto: string } | null>(null);

  // Cotización que quedó pendiente de Siigo (Siigo falló al guardarla): se vuelve a intentar.
  const [subiendoASiigo, setSubiendoASiigo] = useState<number | null>(null);
  async function subirApartadoASiigo(id: number) {
    setErrorAccionApartado("");
    setAvisoSiigo(null);
    setSubiendoASiigo(id);
    try {
      const subida = await api.post<{ numero_cotizacion: string; siigo_numero: string }>(`/siigo/cotizaciones/${id}`, {});
      if (subida) setAvisoSiigo({ tipo: "ok", texto: `Cotización ${subida.numero_cotizacion} quedó en Siigo (${subida.siigo_numero}).` });
      await cargarApartados();
    } catch (err) {
      setErrorAccionApartado(err instanceof ErrorApi ? err.message : "No se pudo subir la cotización a Siigo.");
      await cargarApartados();
    } finally {
      setSubiendoASiigo(null);
    }
  }

  // Pendiente que se hizo a mano en Siigo: se enlaza con esa sin crear otra.
  async function enlazarApartadoConSiigo(id: number, numeroActual: string) {
    const numero = window.prompt(
      `¿Qué número quedó en Siigo para la ${numeroActual}? (ej. 4140 o C-1-4140)\n`
      + "Se enlaza con esa cotización de Siigo sin crear otra; la cotización toma ese número.");
    if (!numero || !numero.trim()) return;
    setErrorAccionApartado("");
    setAvisoSiigo(null);
    setSubiendoASiigo(id);
    try {
      const enlazada = await api.post<{ numero_cotizacion: string; siigo_numero: string }>(`/siigo/cotizaciones/${id}/enlazar`, { numero: numero.trim() });
      if (enlazada) setAvisoSiigo({ tipo: "ok", texto: `${numeroActual} quedó enlazada con ${enlazada.siigo_numero} de Siigo: ahora es la ${enlazada.numero_cotizacion}.` });
      await cargarApartados();
    } catch (err) {
      setErrorAccionApartado(err instanceof ErrorApi ? err.message : "No se pudo enlazar con Siigo.");
    } finally {
      setSubiendoASiigo(null);
    }
  }

  // Siigo no deja cambiar el NIT: se crea una nueva igual con el NIT correcto
  // (Siigo le da su número) y la vieja queda anulada. Todo o nada.
  async function copiarConOtroNit(id: number, nit: string, cliente: string): Promise<string> {
    setErrorAccionApartado("");
    setAvisoSiigo(null);
    const nueva = await api.post<{ numero_cotizacion: string; siigo_numero: string }>(
      `/apartados/${id}/copiar-con-nit`, { cliente_identificacion: nit.trim(), cliente: cliente.trim() });
    await cargarApartados();
    return nueva ? nueva.numero_cotizacion : "";
  }

  // La anulada que estaba en Siigo no se toca allá: se recuerda anularla a mano.
  function avisarSiSiigoFallo(respuesta: unknown) {
    const motivo = (respuesta as { siigo_error?: string } | null)?.siigo_error;
    if (motivo) setAvisoSiigo({ tipo: "pendiente", texto: motivo });
  }

  async function cancelarApartado(id: number) {
    setErrorAccionApartado("");
    try {
      avisarSiSiigoFallo(await api.patch(`/apartados/${id}/cancelar`));
      await cargarApartados();
    } catch (err) {
      setErrorAccionApartado(err instanceof ErrorApi ? err.message : "No se pudo cancelar el apartado.");
    }
  }

  async function eliminarApartado(id: number) {
    setErrorAccionApartado("");
    try {
      await api.delete(`/apartados/${id}`);
      await cargarApartados();
    } catch (err) {
      setErrorAccionApartado(err instanceof ErrorApi ? err.message : "No se pudo eliminar la cotización.");
    }
  }

  async function enviarApartadoAProduccion(id: number) {
    setErrorAccionApartado("");
    try {
      await api.patch(`/apartados/${id}/enviar-a-produccion`);
      await cargarApartados();
    } catch (err) {
      setErrorAccionApartado(err instanceof ErrorApi ? err.message : "No se pudo enviar el apartado a producción.");
    }
  }

  // Cotización de varias bodegas: la misma acción en todas sus partes.
  async function enVarios(ids: number[], ruta: (id: number) => Promise<unknown>, error: string) {
    setErrorAccionApartado("");
    try {
      for (const id of ids) await ruta(id);
    } catch (err) {
      setErrorAccionApartado(err instanceof ErrorApi ? err.message : error);
    } finally {
      await cargarApartados();
    }
  }
  const cancelarVarios = (ids: number[]) =>
    enVarios(ids, async (id) => avisarSiSiigoFallo(await api.patch(`/apartados/${id}/cancelar`)), "No se pudo cancelar la cotización.");
  const quitarVariosDeProduccion = (ids: number[]) =>
    enVarios(ids, (id) => api.patch(`/apartados/${id}/quitar-de-produccion`), "No se pudo quitar la cotización de producción.");
  const aprobarCotizacion = (id: number) =>
    enVarios([id], (i) => api.patch(`/apartados/${i}/aprobar`), "No se pudo aprobar la cotización.");
  const quitarAprobacion = (id: number) =>
    enVarios([id], (i) => api.patch(`/apartados/${i}/quitar-aprobacion`), "No se pudo quitar la aprobación.");
  const autorizarDespacho = (id: number) =>
    enVarios([id], (i) => api.patch(`/apartados/${i}/autorizar-despacho`), "No se pudo autorizar el despacho.");
  const quitarAutorizacionDespacho = (id: number) =>
    enVarios([id], (i) => api.patch(`/apartados/${i}/quitar-autorizacion-despacho`), "No se pudo quitar la autorización de despacho.");
  const enviarVariosAProduccion = (ids: number[]) =>
    enVarios(ids, (id) => api.patch(`/apartados/${id}/enviar-a-produccion`), "No se pudo enviar la cotización a producción.");
  const eliminarVarios = (ids: number[]) =>
    enVarios(ids, (id) => api.delete(`/apartados/${id}`), "No se pudo eliminar la cotización.");

  async function marcarApartadoProduccionTerminada(id: number) {
    setErrorAccionApartado("");
    try {
      await api.patch(`/apartados/${id}/marcar-terminado`);
      await cargarApartados();
    } catch (err) {
      setErrorAccionApartado(err instanceof ErrorApi ? err.message : "No se pudo marcar la producción como terminada.");
    }
  }

  // Sale el camión del traslado a San Gil: se descuenta todo y queda Entregado.
  /** Devuelve "" si quedó conectada, o el error para mostrarlo en el modal. */
  async function conectarSiigoTraslado(id: number, numero: string): Promise<string> {
    try {
      await api.patch(`/apartados/${id}/cotizacion-siigo-traslado`, { numero });
      await cargarApartados();
      return "";
    } catch (err) {
      return err instanceof ErrorApi ? err.message : "No se pudo conectar la cotización de Siigo.";
    }
  }

  async function darSalidaTraslado(id: number) {
    setErrorAccionApartado("");
    try {
      await api.post(`/apartados/${id}/salida-traslado`);
      await cargarApartados();
    } catch (err) {
      setErrorAccionApartado(err instanceof ErrorApi ? err.message : "No se pudo registrar la salida del traslado.");
    }
  }

  async function marcarApartadoEntregado(id: number) {
    setErrorAccionApartado("");
    try {
      await api.patch(`/apartados/${id}/marcar-entregado`);
      await cargarApartados();
    } catch (err) {
      setErrorAccionApartado(err instanceof ErrorApi ? err.message : "No se pudo registrar la salida.");
    }
  }

  return {
    puedeCrearApartados, puedeCrearOrdenInterna, puedeCrearTraslado, bodegaFija, darSalidaTraslado, conectarSiigoTraslado, puedeEditarApartados, puedeCancelarApartados, puedeEnviarAProduccion, puedeQuitarDeProduccion, puedeMarcarTerminado, puedeMarcarEntregado,
    puedeAprobar, aprobarCotizacion, quitarAprobacion, autorizarDespacho, quitarAutorizacionDespacho,
    apartados, partesDeOtrasBodegas, cargandoApartados, errorApartados, cargarApartados, ordenarLineasEnPantalla, busqueda, setBusqueda,
    filtroEstado, setFiltroEstado,

    formulario, mostrarFormularioApartado, abrirFormularioApartado, cerrarFormularioApartado,
    editandoId, abrirEdicionApartado, abrirVentaRolloCompleto, parteEditada, otrasPartesIds,
    actualizarCampoApartado, actualizarCampoSiigo, cambiarBodegaItem, cambiarEmpresaItem, marcarMaterialEnCamino, agregarItemApartado, insertarItemApartado, moverItemApartado, quitarItemApartado, actualizarItemApartado,
    cambiarModalidadItem, stockHecho, usarStockHecho, rollosParaApartar, cargarRollosParaApartar, seleccionarRolloCompleto,
    guardandoApartado, errorFormularioApartado, crearApartado,
    disponibilidadItems, consultarDisponibilidadItem,
    resultadosBusquedaProducto, buscarProductoParaItem, seleccionarProductoParaItem,

    siigo, revisionPrecio, subirApartadoASiigo, enlazarApartadoConSiigo, copiarConOtroNit, subiendoASiigo, avisoSiigo, setAvisoSiigo,
    errorAccionApartado, cancelarApartado, eliminarApartado, enviarApartadoAProduccion, devolverLineaABodega,
    cancelarVarios, enviarVariosAProduccion, quitarVariosDeProduccion, eliminarVarios,
    marcarApartadoProduccionTerminada, marcarApartadoEntregado,
  };
}
