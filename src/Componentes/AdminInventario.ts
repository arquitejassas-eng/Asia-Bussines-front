import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ErrorApi } from "./Api";
import { envioDesdeApi, rolloDesdeApi } from "./Mapeo";
import { useActualizacionAutomatica } from "../Hooks/useActualizacionAutomatica";
import { agruparProductosPorFamilia } from "../Utils/agrupacionProductos";
import type { AlmacenGlobal, Sesion } from "../types/dominio";
import { paginar } from "../Utils/paginar";

type Apartado = {
  reservadoPorBodega: Record<string, number>; reservadoTotal: number;
  librePorBodega: Record<string, number>; libreTotal: number;
};
type MetrosEmpresa = { fisico: number; reservado: number; libre: number };
type RolloResumen = Apartado & {
  porEmpresa: Record<string, MetrosEmpresa>;
  codigo: string; descripcion: string; colorMaterial: string; calibre: string;
  porBodega: Record<string, number>; total: number;
  pesoActualPorBodega: Record<string, number>; pesoActualTotal: number; rollosSinPesoActual: number;
  cantidadPorBodega: Record<string, number>; cantidadTotal: number; rollosConNota: number;
};
export type ProductoResumen = Apartado & {
  codigo: string; descripcion: string; calibre: string; familia: string;
  referencia: string; tipoProducto: string; metrosPorUnidad: number | null;
  porBodega: Record<string, number>; total: number;
  // Lo de cada empresa (el mismo código existe en Arquitejas y en Asia).
  porEmpresa: Record<string, MetrosEmpresa>; porBodegaEmpresa: Record<string, Record<string, number>>;
  notaPorBodega: Record<string, string>;
  segundaPorBodega: Record<string, number>; segundaTotal: number;
  enCaminoPorBodega: Record<string, string>;
};
type Comparativo = {
  bodegas: { id: number; nombre: string }[]; rollos: RolloResumen[]; productos: ProductoResumen[];
  pesoActualTotalPorBodega: Record<string, number>; pesoActualTotalGeneral: number; rollosSinPesoActualTotal: number;
  calibresSinEquivalencia: number[];
  totalesPorEmpresa: Record<string, MetrosEmpresa>;
};
type ItemProducto = { codigo: string; empresa: string; cantidad: string };
type FormularioEnvio = { bodegaDestinoId: string; rollosSeleccionados: number[]; itemsProducto: ItemProducto[]; observaciones: string };

const COMPARATIVO_VACIO: Comparativo = {
  bodegas: [], rollos: [], productos: [],
  pesoActualTotalPorBodega: {}, pesoActualTotalGeneral: 0, rollosSinPesoActualTotal: 0, calibresSinEquivalencia: [],
  totalesPorEmpresa: {},
};
// 5 s (el resto de pantallas usa SEGUNDOS_ACTUALIZACION_PANTALLAS): es la
// pantalla de los vendedores (~5), y un dato viejo puede llevar a ofrecer
// material que ya no existe.
const SEGUNDOS_ACTUALIZACION_AUTOMATICA = 5;

// Opción "Sin color" del filtro de color de Rollos en toda la empresa.
export const SIN_COLOR = "__sin_color__";

/** Controlador de la página "Inventario total" de Admin Inventario: resumen
 * comparativo entre sedes (con detalle expandible por rollo individual) y
 * despacho de material propio (envíos). El vendedor usa la misma página en
 * solo lectura: únicamente el resumen, sin inventario propio ni envíos. */
export function useControladorAdminInventario(sesion: Sesion, almacen: AlmacenGlobal) {
  const soloLectura = sesion?.rol === "vendedor";
  const bodegasPorId: Record<string, string> = (almacen?.bodegas || []).reduce((acc, b) => ({ ...acc, [b.id]: b.nombre }), {});

  // ---------- Resumen comparativo entre sedes ----------
  const [comparativo, setComparativo] = useState(COMPARATIVO_VACIO);
  const [errorComparativo, setErrorComparativo] = useState("");
  const [cargandoComparativo, setCargandoComparativo] = useState(true);
  // Sigla ("AR", "ABG"), "sin_empresa" o "" (todas). Filtra solo los rollos:
  // los productos no llevan empresa.
  const [empresaResumen, setEmpresaResumen] = useState("");
  const parametroEmpresa = empresaResumen ? `empresa=${encodeURIComponent(empresaResumen)}` : "";

  // Si una respuesta vieja llega después de una más nueva (ej. se cambió el
  // filtro de empresa justo durante una actualización automática), se ignora.
  const consultaComparativo = useRef(0);

  // `silenciosa` = actualización automática: no muestra "Cargando...", no
  // vuelve a la página 1, no cierra el detalle abierto y, si falla, conserva
  // los datos que ya estaban en pantalla.
  const cargarComparativo = useCallback(async (silenciosa = false) => {
    const consulta = ++consultaComparativo.current;
    if (!silenciosa) {
      setCargandoComparativo(true);
      setCodigoRolloExpandido(null);
    }
    try {
      const datos = await api.get<{
        bodegas?: { id: number; nombre: string }[];
        rollos?: Record<string, any>[]; productos?: Record<string, any>[];
        peso_actual_total_por_bodega?: Record<string, number>; peso_actual_total_general?: number;
        rollos_sin_peso_actual_total?: number; calibres_sin_equivalencia?: number[];
        totales_por_empresa?: Record<string, MetrosEmpresa>;
      }>(`/admin-inventario/comparativo${parametroEmpresa ? `?${parametroEmpresa}` : ""}`);
      if (!datos) throw new Error("Respuesta vacía del servidor.");
      if (consulta !== consultaComparativo.current) return;
      const apartado = (f: Record<string, any>) => ({
        reservadoPorBodega: f.reservado_por_bodega || {}, reservadoTotal: f.reservado_total || 0,
        librePorBodega: f.libre_por_bodega || {}, libreTotal: f.libre_total ?? f.total,
      });
      setComparativo({
        bodegas: datos.bodegas || [],
        rollos: (datos.rollos || []).map((f) => ({
          codigo: f.codigo, descripcion: f.descripcion, colorMaterial: f.color_material, calibre: f.calibre,
          porBodega: f.por_bodega, total: f.total,
          pesoActualPorBodega: f.peso_actual_por_bodega || {}, pesoActualTotal: f.peso_actual_total || 0,
          rollosSinPesoActual: f.rollos_sin_peso_actual || 0,
          cantidadPorBodega: f.cantidad_por_bodega || {}, cantidadTotal: f.cantidad_total || 0, rollosConNota: f.rollos_con_nota || 0,
          porEmpresa: f.por_empresa || {},
          ...apartado(f),
        })),
        productos: (datos.productos || []).map((f) => ({
          codigo: f.codigo, descripcion: f.descripcion, calibre: f.calibre, familia: f.familia || "",
          referencia: f.referencia || "", tipoProducto: f.tipo_producto || "",
          metrosPorUnidad: f.metros_por_unidad == null ? null : Number(f.metros_por_unidad),
          porBodega: f.por_bodega, total: f.total,
          porEmpresa: f.por_empresa || {}, porBodegaEmpresa: f.por_bodega_empresa || {},
          notaPorBodega: f.nota_por_bodega || {},
          segundaPorBodega: f.segunda_por_bodega || {}, segundaTotal: Number(f.segunda_total) || 0,
          enCaminoPorBodega: f.en_camino_por_bodega || {},
          ...apartado(f),
        })),
        pesoActualTotalPorBodega: datos.peso_actual_total_por_bodega || {},
        pesoActualTotalGeneral: datos.peso_actual_total_general || 0,
        rollosSinPesoActualTotal: datos.rollos_sin_peso_actual_total || 0,
        calibresSinEquivalencia: datos.calibres_sin_equivalencia || [],
        totalesPorEmpresa: datos.totales_por_empresa || {},
      });
      setErrorComparativo("");
      if (!silenciosa) {
        setPaginaRollos(1);
        setPaginaProductos(1);
      }
    } catch {
      // Un error NO se muestra como inventario vacío: un vendedor podría
      // negar una venta creyendo que no hay material. La actualización
      // automática lo reintenta sola y borra el aviso cuando lo logra.
      if (!silenciosa && consulta === consultaComparativo.current) {
        setComparativo(COMPARATIVO_VACIO);
        setErrorComparativo("No se pudo cargar el inventario (revisa tu conexión). Se reintentará solo en unos segundos; mientras tanto no des por hecho que no hay material.");
      }
    } finally {
      // La consulta más reciente apaga el indicador, sea o no silenciosa: si
      // una automática reemplazó a una normal en curso, le toca a ella.
      if (consulta === consultaComparativo.current) setCargandoComparativo(false);
    }
  }, [parametroEmpresa]);

  useEffect(() => { cargarComparativo(); }, [cargarComparativo]);

  // Lo que otra sede carga (ej. un Excel en Ricaurte) aparece sin recargar
  // la página.
  useActualizacionAutomatica(() => cargarComparativo(true), { segundos: SEGUNDOS_ACTUALIZACION_AUTOMATICA });

  // ---------- Paginación del resumen (10 por página, cada tabla aparte) ----------
  const [paginaRollos, setPaginaRollos] = useState(1);
  const [paginaProductos, setPaginaProductos] = useState(1);

  // ---------- Búsqueda del resumen (por código o descripción, cada tabla aparte) ----------
  const [busquedaResumenRollos, setBusquedaResumenRollos] = useState("");
  const [busquedaResumenProductos, setBusquedaResumenProductos] = useState("");

  // Filtro por color ("" = todos; SIN_COLOR = los que no tienen color).
  const [colorResumenRollos, setColorResumenRollos] = useState("");
  const coloresResumenRollos = useMemo(() => [...new Set(comparativo.rollos
    .map((f) => normalizarTexto(f.colorMaterial || "")).filter(Boolean))].sort(), [comparativo.rollos]);

  const rollosResumenFiltrados = useMemo(() => {
    const termino = normalizarTexto(busquedaResumenRollos);
    return comparativo.rollos.filter((f) =>
      (!termino || normalizarTexto(f.codigo).includes(termino) || normalizarTexto(f.descripcion).includes(termino))
      && (!colorResumenRollos || (colorResumenRollos === SIN_COLOR ? !normalizarTexto(f.colorMaterial || "")
        : normalizarTexto(f.colorMaterial || "") === colorResumenRollos))
    );
  }, [comparativo.rollos, busquedaResumenRollos, colorResumenRollos]);

  function filtrarColorResumenRollos(color: string) {
    setColorResumenRollos(color);
    setPaginaRollos(1);
  }

  // "" = todos; "segunda" = solo lo de segunda (código 2T… o unidades marcadas de segunda); "primera" = sin segunda.
  const [segundaResumenProductos, setSegundaResumenProductos] = useState("");
  const productosResumenFiltrados = useMemo(() => {
    const termino = normalizarTexto(busquedaResumenProductos);
    const esSegunda = (f: ProductoResumen) => /^2T/i.test(f.codigo.trim()) || f.segundaTotal > 0;
    return comparativo.productos.filter((f) =>
      (!termino || normalizarTexto(f.codigo).includes(termino) || normalizarTexto(f.descripcion).includes(termino))
      && (!segundaResumenProductos || (segundaResumenProductos === "segunda") === esSegunda(f))
    );
  }, [comparativo.productos, busquedaResumenProductos, segundaResumenProductos]);

  function filtrarSegundaResumenProductos(valor: string) {
    setSegundaResumenProductos(valor);
    setPaginaProductos(1);
  }

  function buscarResumenRollos(texto: string) {
    setBusquedaResumenRollos(texto);
    setPaginaRollos(1);
  }

  function buscarResumenProductos(texto: string) {
    setBusquedaResumenProductos(texto);
    setPaginaProductos(1);
  }

  const { items: rollosResumenPagina, paginacion: paginacionRollos } = paginar(rollosResumenFiltrados, paginaRollos);
  const { items: productosResumenPagina, paginacion: paginacionProductos } = paginar(productosResumenFiltrados, paginaProductos);
  // Mismas tarjetas que el inventario de cada bodega (ver Utils/agrupacionProductos).
  const gruposResumenProductos = useMemo(() => agruparProductosPorFamilia(productosResumenFiltrados), [productosResumenFiltrados]);

  // ---------- Expandir una fila del resumen: ver cada rollo individual (con su peso) ----------
  const [codigoRolloExpandido, setCodigoRolloExpandido] = useState<string | null>(null);
  const [rollosDelCodigoExpandido, setRollosDelCodigoExpandido] = useState<ReturnType<typeof rolloDesdeApi>[]>([]);
  const [cargandoRollosExpandido, setCargandoRollosExpandido] = useState(false);

  // Si se abre un código y enseguida otro, la respuesta del primero podía
  // llegar después y mostrar sus rollos debajo del segundo: solo cuenta la
  // consulta más reciente.
  const consultaExpandido = useRef(0);

  async function alternarExpandirCodigoRollo(codigo: string) {
    if (codigoRolloExpandido === codigo) {
      ++consultaExpandido.current;
      setCodigoRolloExpandido(null);
      return;
    }
    setCodigoRolloExpandido(codigo);
    setRollosDelCodigoExpandido([]);
    await cargarRollosDelCodigo(codigo);
  }

  // Tras una salida externa: vuelve a pedir los rollos del código abierto.
  async function recargarRollosExpandido() {
    await cargarComparativo(true);
    if (codigoRolloExpandido) await cargarRollosDelCodigo(codigoRolloExpandido);
  }

  async function cargarRollosDelCodigo(codigo: string) {
    const consulta = ++consultaExpandido.current;
    setCargandoRollosExpandido(true);
    try {
      const datos = await api.get<Record<string, unknown>[]>(
        `/admin-inventario/rollos-por-codigo?codigo_interno=${encodeURIComponent(codigo)}${parametroEmpresa ? `&${parametroEmpresa}` : ""}`
      );
      if (consulta !== consultaExpandido.current) return;
      setRollosDelCodigoExpandido((datos || []).map(rolloDesdeApi));
    } catch {
      if (consulta === consultaExpandido.current) setRollosDelCodigoExpandido([]);
    } finally {
      if (consulta === consultaExpandido.current) setCargandoRollosExpandido(false);
    }
  }

  // ---------- Inventario propio (sin asignar), para elegir qué despachar ----------
  const [misRollos, setMisRollos] = useState<ReturnType<typeof rolloDesdeApi>[]>([]);
  const [misProductos, setMisProductos] = useState<Record<string, unknown>[]>([]);
  const [cargandoPropio, setCargandoPropio] = useState(true);

  const cargarInventarioPropio = useCallback(async () => {
    setCargandoPropio(true);
    try {
      const [rollos, productos] = await Promise.all([
        api.get<Record<string, unknown>[]>("/rollos"),
        api.get<Record<string, unknown>[]>("/inventario/productos"),
      ]);
      setMisRollos((rollos || []).map(rolloDesdeApi));
      setMisProductos(productos || []);
    } catch {
      setMisRollos([]);
      setMisProductos([]);
    } finally {
      setCargandoPropio(false);
    }
  }, []);

  useEffect(() => {
    if (soloLectura) {
      setCargandoPropio(false);
      return;
    }
    cargarInventarioPropio();
  }, [cargarInventarioPropio, soloLectura]);

  // ---------- Formulario de nuevo envío ----------
  const FORMULARIO_VACIO: FormularioEnvio = { bodegaDestinoId: "", rollosSeleccionados: [], itemsProducto: [], observaciones: "" };
  const [mostrarFormularioEnvio, setMostrarFormularioEnvio] = useState(false);
  const [formularioEnvio, setFormularioEnvio] = useState<FormularioEnvio>(FORMULARIO_VACIO);
  const [guardandoEnvio, setGuardandoEnvio] = useState(false);
  const [errorFormularioEnvio, setErrorFormularioEnvio] = useState("");
  const [busquedaRollosEnvio, setBusquedaRollosEnvio] = useState("");

  function abrirFormularioEnvio() {
    setFormularioEnvio(FORMULARIO_VACIO);
    setErrorFormularioEnvio("");
    setBusquedaRollosEnvio("");
    setMostrarFormularioEnvio(true);
  }

  function cerrarFormularioEnvio() {
    setMostrarFormularioEnvio(false);
    setErrorFormularioEnvio("");
    setBusquedaRollosEnvio("");
  }

  function normalizarTexto(texto: string) {
    return texto.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim();
  }

  // Se busca por referencia, código, color o kilos. Los kilos se escriben como
  // se ven en la tabla o sin puntos: "4.558", "4558" y "4558,5" sirven.
  const misRollosFiltrados = useMemo(() => {
    const termino = normalizarTexto(busquedaRollosEnvio);
    if (!termino) return misRollos;
    const kilos = termino.replace(/\.(?=\d{3}(\D|$))/g, "").replace(",", ".");
    return misRollos.filter((r) =>
      normalizarTexto(r.codigoInterno).includes(termino) || normalizarTexto(r.identificadorRollo).includes(termino)
      || normalizarTexto(r.colorMaterial || "").includes(termino)
      || (r.pesoNeto != null && String(r.pesoNeto).includes(kilos))
    );
  }, [misRollos, busquedaRollosEnvio]);

  function actualizarCampoEnvio(campo: keyof FormularioEnvio, valor: string) {
    setFormularioEnvio((actual) => ({ ...actual, [campo]: valor }));
  }

  function alternarRolloEnvio(rolloId: number) {
    setFormularioEnvio((actual) => ({
      ...actual,
      rollosSeleccionados: actual.rollosSeleccionados.includes(rolloId)
        ? actual.rollosSeleccionados.filter((id) => id !== rolloId)
        : [...actual.rollosSeleccionados, rolloId],
    }));
  }

  // Marca (o desmarca) de una vez los rollos que se ven con la búsqueda.
  function marcarRollosEnvio(ids: number[], marcar: boolean) {
    setFormularioEnvio((actual) => ({
      ...actual,
      rollosSeleccionados: marcar
        ? [...new Set([...actual.rollosSeleccionados, ...ids])]
        : actual.rollosSeleccionados.filter((id) => !ids.includes(id)),
    }));
  }

  // El mismo código puede ser de las dos empresas: cada uno es un ítem aparte.
  function actualizarCantidadProductoEnvio(codigo: string, empresa: string, cantidadTexto: string) {
    setFormularioEnvio((actual) => {
      const cantidad = cantidadTexto.trim();
      const resto = actual.itemsProducto.filter((it) => !(it.codigo === codigo && it.empresa === empresa));
      if (!cantidad) return { ...actual, itemsProducto: resto };
      return { ...actual, itemsProducto: [...resto, { codigo, empresa, cantidad }] };
    });
  }

  async function crearEnvio(evento: { preventDefault: () => void }) {
    evento.preventDefault();
    const f = formularioEnvio;
    if (!f.bodegaDestinoId) {
      setErrorFormularioEnvio("Selecciona la bodega destino.");
      return;
    }
    const itemsRollo = f.rollosSeleccionados.map((rolloId) => ({ rollo_id: rolloId }));
    const itemsProducto = f.itemsProducto
      .filter((it) => Number(it.cantidad) > 0)
      .map((it) => ({ producto_codigo: it.codigo, empresa: it.empresa, cantidad: Number(it.cantidad) }));
    const items = [...itemsRollo, ...itemsProducto];
    if (items.length === 0) {
      setErrorFormularioEnvio("Selecciona al menos un rollo o una cantidad de producto para enviar.");
      return;
    }
    setGuardandoEnvio(true);
    setErrorFormularioEnvio("");
    try {
      await api.post("/envios", {
        bodega_destino_id: Number(f.bodegaDestinoId),
        items,
        observaciones: f.observaciones,
      });
      await Promise.all([cargarEnviosEnviados(), cargarInventarioPropio(), cargarComparativo()]);
      setMostrarFormularioEnvio(false);
    } catch (err) {
      setErrorFormularioEnvio(err instanceof ErrorApi ? err.message : "No se pudo crear el envío.");
    } finally {
      setGuardandoEnvio(false);
    }
  }

  // ---------- Envíos ya enviados (historial con estado) ----------
  const [enviosEnviados, setEnviosEnviados] = useState<ReturnType<typeof envioDesdeApi>[]>([]);
  const [cargandoEnvios, setCargandoEnvios] = useState(true);

  const cargarEnviosEnviados = useCallback(async () => {
    setCargandoEnvios(true);
    try {
      const datos = await api.get<Record<string, unknown>[]>("/envios/enviados");
      setEnviosEnviados((datos || []).map((e) => envioDesdeApi(e, bodegasPorId)));
    } catch {
      setEnviosEnviados([]);
    } finally {
      setCargandoEnvios(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(bodegasPorId)]);

  useEffect(() => {
    if (soloLectura) {
      setCargandoEnvios(false);
      return;
    }
    cargarEnviosEnviados();
  }, [cargarEnviosEnviados, soloLectura]);

  // Nota de un código en una bodega (ej. "2 dañadas"); vacía la quita.
  async function guardarNotaProducto(bodegaId: number, codigo: string, nota: string) {
    await api.put("/admin-inventario/notas-producto", { bodega_id: bodegaId, codigo, nota });
    await cargarComparativo(true);
  }

  // Nota de un rollo (ej. "espichado"); vacía la quita.
  async function guardarNotaRollo(rolloId: number, nota: string) {
    await api.put(`/admin-inventario/rollos/${rolloId}/nota`, { nota });
    await recargarRollosExpandido();
  }

  return {
    soloLectura, cargarComparativo, guardarNotaProducto, guardarNotaRollo,
    comparativo, cargandoComparativo, errorComparativo, empresaResumen, setEmpresaResumen,

    rollosResumenPagina, paginacionRollos, paginaRollos, setPaginaRollos,
    productosResumenPagina, paginacionProductos, paginaProductos, setPaginaProductos, gruposResumenProductos,
    busquedaResumenRollos, buscarResumenRollos, busquedaResumenProductos, buscarResumenProductos,
    segundaResumenProductos, filtrarSegundaResumenProductos,
    colorResumenRollos, coloresResumenRollos, filtrarColorResumenRollos,

    codigoRolloExpandido, rollosDelCodigoExpandido, cargandoRollosExpandido, alternarExpandirCodigoRollo, recargarRollosExpandido,

    misRollos, misProductos, cargandoPropio,

    mostrarFormularioEnvio, formularioEnvio, guardandoEnvio, errorFormularioEnvio,
    abrirFormularioEnvio, cerrarFormularioEnvio, actualizarCampoEnvio,
    busquedaRollosEnvio, setBusquedaRollosEnvio, misRollosFiltrados,
    alternarRolloEnvio, marcarRollosEnvio, actualizarCantidadProductoEnvio, crearEnvio,

    enviosEnviados, cargandoEnvios,
  };
}
