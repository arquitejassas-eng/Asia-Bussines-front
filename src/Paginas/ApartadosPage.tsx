import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import ElegirRolloCompleto from "../Componentes/ElegirRolloCompleto";
import { descripcionRolloCompleto } from "../Utils/rolloCompleto";
import { useNavigate } from "react-router-dom";
import BarraLateral from "../Componentes/BarraLateral";
import ModalConfirmacion from "../Componentes/ModalConfirmacion";
import { IconoSubir } from "../Componentes/Iconos";
import ModalDefinirConversion from "../Componentes/ModalDefinirConversion";
import { CampoCotizacionSiigoTraslado, ModalConectarSiigoTraslado, VerCotizacionSiigoTraslado } from "../Componentes/CotizacionSiigoTraslado";
import "../Style/Rollos.css";
import { formatearFechaColombia } from "../Utils/fechas";
import { EMPRESAS, AMBAS_EMPRESAS, compradoraPorCliente, nombreMaterial } from "../Utils/empresas";
import PanelImportarCotizaciones from "../Componentes/PanelImportarCotizaciones";
import PanelAlertasImportacion from "../Componentes/PanelAlertasImportacion";
import PanelConvertirLaminaLisa from "../Componentes/PanelConvertirLaminaLisa";
import "../Style/Produccion.css";
import PanelRegistrarSalida from "../Componentes/PanelRegistrarSalida";
import PanelSepararCotizacion from "../Componentes/PanelSepararCotizacion";
import PanelUnirCotizacion from "../Componentes/PanelUnirCotizacion";
import Paginacion from "../Componentes/Paginacion";
import { esStockEnVezDeProducir, esTejaGuiada, factorDelValor, numeroSinEmpresa, useApartados } from "../Hooks/useApartados";
import { MODELOS_TEJA_COTIZACION, cantidadEnDetalle, modeloQueNoCuadra } from "../Utils/teja";
import { contarNotificacionesBarraLateral } from "../Utils/notificaciones";
import { calcularSolicitudesPendientes, calcularStockParaAlistar, esColonial, metrosDeLinea, pideCorte } from "../Utils/produccion";
import "../Style/Inventario.css";
import { AvisoSiigoCotizacion, CampoSiigoCliente, CamposSiigoLinea, ImpuestosSiigo, ResumenSiigo } from "../Componentes/SiigoCotizacion";
import { NOMBRE_UNIDAD_PRECIO, TIPOS_CLIENTE } from "../Utils/precios";
import { conDesarrollo, DESARROLLOS, desarrolloEnTexto, problemaDesarrollo, tipoConDesarrollo } from "../Utils/flanche";
import { esPorcelanato, textoCajas } from "../Utils/porcelanato";

const pesosEnteros = (valor: number) => `$ ${Math.round(valor).toLocaleString("es-CO")}`;
import type { AlmacenGlobal, Sesion } from "../types/dominio";
import { api, ErrorApi } from "../Componentes/Api";
import { apartadoDesdeApi } from "../Componentes/Mapeo";
import { exportarHojasAExcel } from "../Utils/exportarExcel";
import { abrirVentanaImpresion, imprimirCotizacion } from "../Utils/imprimirCotizacion";
import { imprimirDespachoProduccion } from "../Utils/imprimirTraslados";
import { codigoReal } from "../Utils/maquila";
import PanelMaterialCliente from "../Componentes/PanelMaterialCliente";

// Mismos estados que backend/app/services/apartados.py::ESTADOS_CANCELABLES:
// se puede cancelar mientras la producción no haya terminado.
const ESTADOS_CANCELABLES = ["apartado", "enviado_a_produccion", "en_produccion"];

const APARTADOS_POR_PAGINA = 15;
// En la fila se ven las primeras; con más, "Ver las N líneas" abre debajo de
// la cotización el detalle completo, de lado a lado (ver detalleDeLineas).
const LINEAS_VISIBLES = 3;

// "LR30020,27 LA50170,25" → ["LR30020,27", "LA50170,25"]: varios códigos
// separados por espacio (el código ya trae coma, por eso no se separa con coma).
const formatoMetros = (metros: number) => metros.toLocaleString("es-CO", { maximumFractionDigits: 2 });

function codigosDelFiltro(texto: string): string[] {
  return texto.trim().toUpperCase().split(/\s+/).filter(Boolean);
}

// La línea usa alguno de los códigos: el de la lámina o el del producto de
// stock. Basta con una parte ("LR30020" encuentra todos los calibres).
function lineaUsaCodigo(it: { codigoInterno: string | null; productoCodigo: string }, codigos: string[]): boolean {
  if (codigos.length === 0) return false;
  const suyos = [it.codigoInterno, it.productoCodigo].map((c) => (c || "").trim().toUpperCase()).filter(Boolean);
  return codigos.some((c) => suyos.some((s) => s.includes(c)));
}

type ApartadoDeLista = ReturnType<typeof useApartados>["apartados"][number];

/** Cantidad legible de una línea: metros para rollo (con la cuenta si son
 * piezas de una medida, ej. "18 × 6 m = 108 m"), unidades para producto. */
// "CAL 28 (0.33)" con código LR30020,38: Planta junta por código y mezclaría
// espesores (ver backend exigir_calibre_de_la_descripcion).
function calibreQueNoCuadra(codigo: string, descripcion: string): string | null {
  const final = /,(\d{2})$/.exec((codigo || "").trim());
  const espesores = [...(descripcion || "").matchAll(/\(\s*0\s*[.,]\s*(\d{2})\s*\)/g)].map((m) => m[1]);
  if (!final || !espesores.length || espesores.includes(final[1])) return null;
  return `La descripción dice espesor ${[...new Set(espesores)].map((e) => `0,${e}`).join(" / ")} y el código es ${codigo.trim()} `
    + `(0,${final[1]}). Corrige uno de los dos: si no, Planta mezclaría espesores al producir.`;
}

// Para ordenar la lista por número de cotización: "4002" -> 4002; "3811-AR"
// -> 3811; una orden interna ("OI-0003") va en su propio grupo, después.
function claveDeNumero(numero: string) {
  const texto = (numero || "").trim().toUpperCase();
  const digitos = /^OI-/.test(texto) ? texto.match(/\d+/) : texto.match(/^\d+/) ?? texto.match(/\d+/);
  return { orden: /^OI-/.test(texto) ? 2 : digitos ? 0 : 1, numero: digitos ? Number(digitos[0]) : 0, texto };
}

// Con coma decimal, como se escriben en las cotizaciones: 5,3 m.
const num = (n: number | null | undefined) => (n ?? 0).toLocaleString("es-CO", { maximumFractionDigits: 2 });

// La unidad de la familia del producto (Inventario → unidades): "metros" -> "m".
function siglaUnidad(unidad: string | undefined) {
  const u = (unidad || "").trim().toLowerCase();
  if (!u) return "und";
  if (u.startsWith("metro") || u === "m" || u === "mts" || u === "mt") return "m";
  if (u.startsWith("unidad") || u === "und" || u === "un") return "und";
  return u;
}

// Caballetes y flanches de lámina de stock se cotizan en metros.
function enMetros(item: { modalidad: string; productoFamilia?: string }) {
  return item.modalidad === "por_stock" && ["CABALLETES", "FLANCHES"].includes((item.productoFamilia || "").trim().toUpperCase());
}

function cantidadLinea(it: { modalidad: string; cantidad: number; medida: number | null; metrosRequeridos: number | null; tipoProducto?: string; convertirEn?: string;
  productoMetrosPorUnidad?: number | null; productoTipo?: string; descripcion?: string; productoDescripcion?: string; productoFamilia?: string },
  unidadPorFamilia?: Record<string, string>) {
  if (it.modalidad === "por_stock" && ["CABALLETES", "FLANCHES"].includes((it.productoFamilia || "").trim().toUpperCase())) {
    return `${num(it.cantidad)} m`;  // caballetes y flanches de stock van en metros
  }
  if (it.modalidad === "por_stock" && esPorcelanato(it.productoFamilia)) {
    return textoCajas(it.cantidad, it.productoMetrosPorUnidad);  // 10 cajas + 1 tableta = 15,12 m²
  }
  if (it.modalidad === "por_stock") {
    // Teja, caballete o flanche de stock: las piezas y los metros que suman
    // (cortadas, con la medida del corte).
    // El largo: el del corte, el del producto o el escrito en la descripción
    // ("2 FLANCHES DE 3 MTR ... 0,33"), solo si es lámina (tiene espesor 0,xx).
    const textos = `${it.descripcion || ""} ${it.productoDescripcion || ""}`.toUpperCase();
    const esLamina = /\b0\s*[.,]\s*\d{2}\b/.test(textos) && !/UPVC|PORCELANATO/.test(textos);
    const escrito = esLamina ? /\bDE\s+(\d+(?:[.,]\d+)?)\s*(?:M|MT|MTS|MTR|MTRS|METROS)\b/.exec(textos) : null;
    // El caballete de stock siempre es de 3 m aunque la descripción no lo diga.
    const caballete = esLamina && (it.productoTipo === "caballete" || textos.includes("CABALLETE"));
    const largo = it.medida || it.productoMetrosPorUnidad || (escrito ? Number(escrito[1].replace(",", ".")) : 0) || (caballete ? 3 : 0);
    if (!largo) return `${num(it.cantidad)} ${siglaUnidad(unidadPorFamilia?.[it.productoFamilia || ""])}`;
    const tipo = it.productoTipo || (textos.includes("FLANCHE") ? "flanche" : textos.includes("CABALLETE") ? "caballete" : "");
    const pieza = tipo === "caballete" ? "caballete" : tipo === "flanche" ? "flanche" : "und";
    const nombre = pieza === "und" ? "und" : `${pieza}${it.cantidad === 1 ? "" : "s"}`;
    return `${num(it.cantidad)} ${nombre} de ${num(largo)} m = ${num(Math.round(it.cantidad * largo * 100) / 100)} m`;
  }
  if (it.tipoProducto === "lamina_lisa") {
    return `${num(it.cantidad)} lámina${it.cantidad === 1 ? "" : "s"} lisa${it.cantidad === 1 ? "" : "s"} de ${num(it.medida)} m = ${num(it.metrosRequeridos)} m`
      + (it.convertirEn === "desarrollo40" ? ` → ${num(it.cantidad * 3)} tiras desarrollo 40`
        : it.convertirEn ? ` → ${num(it.cantidad * (it.convertirEn === "flanche" ? 5 : 3))} ${it.convertirEn}s` : "");
  }
  if (it.tipoProducto && it.medida) return `${num(it.cantidad)} ${it.tipoProducto}${it.cantidad === 1 ? "" : "s"} de ${num(it.medida)} m = ${num(it.metrosRequeridos)} m de lámina`;
  if (it.medida && it.medida !== 1) return `${num(it.cantidad)} × ${num(it.medida)} m = ${num(it.metrosRequeridos)} m`;
  return `${num(it.metrosRequeridos ?? it.cantidad)} m`;
}

// Color del material por la letra del código (LR30010,29 -> R = rojo), para
// la franja del código. El código sigue escrito completo: el color solo ayuda.
const COLOR_POR_LETRA: Record<string, string> = {
  A: "azul", B: "blanco", N: "negro", P: "plateado", R: "rojo", T: "terracota", V: "verde",
};
function colorDeCodigo(codigo: string) {
  return COLOR_POR_LETRA[(codigo || "").trim().toUpperCase().charAt(1)] || "otro";
}

// "… CALIBRE 30 (0,27) AZUL 5017 …": esa parte va en el color del material,
// como en el otro aplicativo, para compararla de un vistazo.
const CALIBRE_Y_COLOR = /(CALIBRE|CAL\.?)\s*\d+\s*\(\s*\d+[.,]\d+\s*\)\s*[A-ZÁÉÍÓÚÑ]+(\s+\d{3,4})?/i;
// Sin código de rollo (línea de stock): el color sale de lo que dice ("ROJO").
const COLOR_POR_NOMBRE: Record<string, string> = {
  AZUL: "azul", BLANCO: "blanco", NEGRO: "negro", PLATA: "plateado", PLATEADO: "plateado",
  ROJO: "rojo", TERRACOTA: "terracota", VERDE: "verde",
};
function descripcionResaltada(texto: string, color: string) {
  const encontrado = CALIBRE_Y_COLOR.exec(texto);
  if (encontrado && color === "otro") {
    const palabras = encontrado[0].toUpperCase().match(/[A-ZÁÉÍÓÚÑ]+/g) ?? [];
    color = COLOR_POR_NOMBRE[palabras[palabras.length - 1]] || "otro";
  }
  if (!encontrado || color === "otro") return texto;
  const inicio = encontrado.index, fin = inicio + encontrado[0].length;
  return (
    <>
      {texto.slice(0, inicio)}
      <span className={`apartado-linea-resaltado codigo-${color}`}>{texto.slice(inicio, fin)}</span>
      {texto.slice(fin)}
    </>
  );
}

// Pestañas de la lista: las abiertas, y aparte las entregadas y las canceladas.
// "Pendientes por dar salida": las que Planta ya terminó (la bodega les da
// "Salida") y las que ya salieron pero falta saber de qué rollo (REFERENCIA
// "SI" en el Excel; se cierran con Registrar salida).
type Pestana = "cotizaciones" | "pendientes_salida" | "entregadas" | "canceladas";
const PESTANAS: Record<Pestana, string> = {
  cotizaciones: "Cotizaciones", pendientes_salida: "Pendientes por dar salida", entregadas: "Entregadas", canceladas: "Anuladas",
};
const ESTADO_DE_PESTANA: Partial<Record<Pestana, string>> = { entregadas: "entregado", canceladas: "cancelado" };
const CERRADAS = Object.values(ESTADO_DE_PESTANA);
// Una cotización de rollo completo creada antes de que pasaran por Planta
// quedaba "por dar salida" sin enviarse: mientras esté en "apartado" se
// trata como cualquier otra (se envía a producción).
function porDarSalida(ap: { estado: string; salidaPendiente: boolean }) {
  return ap.salidaPendiente && ap.estado !== "apartado";
}
// "Por dar salida" que solo espera sus rollos completos: el rollo ya está
// escogido en la línea, así que la bodega le da "Salida" y sale entero. Si
// falta saber de qué rollo salió una lámina, la cierra Admin Inventario.
function soloEsperaRollosCompletos(ap: { estado: string; salidaPendiente: boolean; ordenInterna: boolean;
  items: { modalidad: string; rolloId: number | null; metrosPendientes: number | null }[] }) {
  return porDarSalida(ap) && !ap.ordenInterna && !CERRADAS.includes(ap.estado)
    && ap.items.filter((it) => it.modalidad === "por_rollo" && (it.metrosPendientes ?? 0) > 0.005).every((it) => it.rolloId);
}
function vaEnPestana(ap: { estado: string; salidaPendiente: boolean }, pestana: Pestana) {
  const estadoPropio = ESTADO_DE_PESTANA[pestana];
  if (estadoPropio) return ap.estado === estadoPropio;
  if (CERRADAS.includes(ap.estado)) return false;
  const pendienteDeSalida = porDarSalida(ap) || ap.estado === "produccion_terminada";
  return pendienteDeSalida === (pestana === "pendientes_salida");
}

const ETIQUETAS_ESTADO: Record<string, string> = {
  apartado: "Apartado",
  enviado_a_produccion: "Enviado a producción",
  en_produccion: "En producción",
  produccion_terminada: "Producción terminada",
  entregado: "Entregado",
  cancelado: "Anulado",
};

type DatosDisponibilidad = {
  cantidadRollos?: number; familia?: string; metrosDisponibles?: number; metrosReservados?: number;
  metrosEnCamino?: number; metrosPorRepartir?: number; metrosEsperando?: number; metrosParaApartar?: number;
  stock?: number; cantidadReservada?: number; cantidadDisponible?: number;
  disponibleEmpresa?: number | null; enOtrasBodegas?: string;
  otrasBodegas?: { bodegaId: number; bodega: string; cantidad: number }[];
  otrasEmpresas?: { empresa: string; cantidad: number; total: number }[];
  productoId?: number; codigo?: string; descripcion?: string;
};
type ItemDisponibilidad = { cargando?: boolean; error?: boolean; sinBodega?: boolean; datos?: DatosDisponibilidad };

function ApartadosPage({ sesion, onCerrarSesion, almacen }: { sesion: Sesion; onCerrarSesion: () => void; almacen: AlmacenGlobal }) {
  const a = useApartados(sesion, almacen.refrescarApartadosPorEnviar);
  const esAdminInventario = sesion.rol === "admin_inventario";
  // Orden interna de la bodega de la jefe de bodega (la puede editar y anular mientras esté «Apartado»).
  const esMiOrdenInterna = (ap: { ordenInterna: boolean; bodegaId: number | null }) =>
    sesion.rol === "administrativo" && ap.ordenInterna && ap.bodegaId === sesion.bodegaId;
  // Admin Inventario y el vendedor no tienen bodega fija: ven las cotizaciones
  // de todas las bodegas (el vendedor, solo las suyas).
  const veTodasLasBodegas = esAdminInventario || sesion.rol === "vendedor";

  function confirmarEnvioAProduccion(ap: { id: number; numeroCotizacion: string }) {
    setConfirmacion({
      titulo: `¿Enviar ${ap.numeroCotizacion} a producción?`,
      mensaje: "Planta verá esta cotización como pendiente de producir.",
      textoConfirmar: "Sí, enviar a producción",
      ejecutar: () => a.enviarApartadoAProduccion(ap.id),
    });
  }
  const disponibilidadItems = a.disponibilidadItems as Record<number, ItemDisponibilidad>;
  const lineaSinMaterial = a.formulario.items.some((item, indice) => {
    const datos = disponibilidadItems[indice]?.datos;
    if (!datos) return false;
    if (item.modalidad === "por_stock") return Number(item.cantidad) > (datos.cantidadDisponible ?? 0);
    return datos.cantidadRollos === 0
      || metrosDeLinea(Number(item.cantidad), Number(item.medida), item.tipoProducto, item.descripcion).metros > (datos.metrosDisponibles ?? 0);
  });
  // Las líneas del mismo código se suman (como al guardar): la línea con la
  // que la cotización pasa de lo libre en toda la compañía (Arquitejas + Asia,
  // todas las bodegas y lo que viene en camino) queda marcada de una vez, sin
  // esperar a guardar. Al editar no: lo que ya estaba apartado es de ella y lo
  // revisa el backend al guardar.
  const excesoPorLinea: Record<number, { codigo: string; pedido: number; hay: number }> = {};
  // Venta a la otra empresa: no sale del grupo, la revisa el backend contra lo que tiene la que vende.
  if (!a.editandoId && !compradoraPorCliente(a.formulario.cliente, a.formulario.empresa)) {
    const pedidoPorCodigo: Record<string, number> = {};
    a.formulario.items.forEach((item, indice) => {
      const codigo = String(item.codigoInterno || "").trim().toUpperCase();
      if (item.modalidad !== "por_rollo" || !codigo || !(Number(item.cantidad) > 0) || !(Number(item.medida) > 0)) return;
      pedidoPorCodigo[codigo] = (pedidoPorCodigo[codigo] ?? 0) + metrosDeLinea(Number(item.cantidad), Number(item.medida), item.tipoProducto, item.descripcion).metros;
      const datos = disponibilidadItems[indice]?.datos;
      if (!datos || datos.disponibleEmpresa == null) return;
      const hay = Math.max(datos.disponibleEmpresa, 0) + (datos.otrasEmpresas ?? []).reduce((suma, o) => suma + Math.max(o.total, 0), 0);
      const pedido = Math.round(pedidoPorCodigo[codigo] * 100) / 100;
      if (pedido > hay + 0.005) excesoPorLinea[indice] = { codigo, pedido, hay: Math.round(hay * 100) / 100 };
    });
  }
  const lineasQueSePasan = Object.keys(excesoPorLinea).map((i) => Number(i) + 1);

  // Pie del formulario: cuántos productos lleva y cuántos metros de cada código.
  function resumenDelFormulario() {
    const metrosPorCodigo: Record<string, number> = {};
    for (const item of a.formulario.items) {
      const codigo = String(item.codigoInterno || "").trim().toUpperCase();
      if (item.modalidad !== "por_rollo" || !codigo || !(Number(item.cantidad) > 0) || !(Number(item.medida) > 0)) continue;
      metrosPorCodigo[codigo] = (metrosPorCodigo[codigo] ?? 0) + metrosDeLinea(Number(item.cantidad), Number(item.medida), item.tipoProducto, item.descripcion).metros;
    }
    const n = a.formulario.items.filter((i) => !esStockEnVezDeProducir(i)).length;
    return (
      <>
        <strong>{n} producto{n === 1 ? "" : "s"}</strong>
        {Object.entries(metrosPorCodigo).map(([codigo, metros]) => (
          <span key={codigo} className="apartado-form-resumen-codigo">{codigo}: <strong>{num(metros)} m</strong></span>
        ))}
      </>
    );
  }
  const ofrecerMaterialEnCamino = lineaSinMaterial || a.formulario.materialEnCamino
    || a.errorFormularioApartado.includes("viene en camino");

  // Si no alcanza lo de la empresa del material en la bodega elegida (o en
  // toda esa empresa), se avisa dónde hay: otra bodega de la misma empresa
  // (-> "Despachar desde ...") u otra empresa (-> "Usar material de ...").
  // La cotización se puede crear si alcanza sumando Arquitejas y Asia; si no
  // se cambia nada, queda esperando material (el traslado lo pide la bodega).
  function avisoOtraBodega(item: (typeof a.formulario.items)[number], indice: number) {
    const datos = disponibilidadItems[indice]?.datos;
    if (!datos || !item.bodegaId) return null;
    const pedido = item.modalidad === "por_stock"
      ? Number(item.cantidad) || 0
      : Number(item.cantidad) > 0 && Number(item.medida) > 0 ? metrosDeLinea(Number(item.cantidad), Number(item.medida), item.tipoProducto, item.descripcion).metros : 0;
    const necesita = (hay: number) => (pedido > 0 ? hay + 0.005 < pedido : hay <= 0.005);
    const libre = item.modalidad === "por_stock" ? datos.cantidadDisponible ?? 0 : datos.metrosDisponibles ?? 0;
    const totalEmpresa = datos.disponibleEmpresa ?? null;
    const faltaAqui = necesita(libre);
    const faltaEnEmpresa = totalEmpresa != null && necesita(totalEmpresa);
    if (!faltaAqui && !faltaEnEmpresa) return null;
    const otras = faltaEnEmpresa ? [] : (datos.otrasBodegas ?? []).filter((o) => String(o.bodegaId) !== String(item.bodegaId));
    const otra = otras.find((o) => o.cantidad + 0.005 >= pedido) ?? otras[0];
    const otrasEmpresas = datos.otrasEmpresas ?? [];
    const otraEmpresa = otrasEmpresas.find((o) => o.total + 0.005 >= pedido) ?? otrasEmpresas.find((o) => o.cantidad > 0.005);
    if (!otra && !otraEmpresa && !faltaEnEmpresa) return null;
    const aqui = almacen.bodegas.find((b) => String(b.id) === String(item.bodegaId))?.nombre || "esta bodega";
    const empresa = EMPRESAS[item.empresa || a.formulario.empresa] || "esta empresa";
    const nombreOtra = otraEmpresa ? EMPRESAS[otraEmpresa.empresa] || otraEmpresa.empresa : "";
    const unidad = item.modalidad === "por_stock" ? " und" : " m";
    const codigo = item.modalidad === "por_stock" ? item.productoCodigo : item.codigoInterno;
    // Otra bodega de la misma empresa alcanza: aviso en verde, la venta entre empresas es solo otra opción.
    const alcanzaOtra = Boolean(otra) && (pedido <= 0 || (otra?.cantidad ?? 0) + 0.005 >= pedido);
    const enOtraEmpresa = otraEmpresa ? (otraEmpresa.cantidad > 0.005 ? otraEmpresa.cantidad : otraEmpresa.total) : 0;
    return (
      <div className={`apartado-aviso-otra-bodega${alcanzaOtra ? " apartado-aviso-hay-en-otra" : ""}`}>
        <p><strong>Material de {empresa}{codigo ? ` (${String(codigo).toUpperCase()})` : ""}:</strong></p>
        <ul className="apartado-aviso-lista">
          <li>{aqui}: <strong>{num(Math.max(libre, 0))}{unidad} libres</strong>{libre <= 0.005 && " (todo apartado)"}</li>
          {(datos.otrasBodegas ?? []).filter((o) => String(o.bodegaId) !== String(item.bodegaId) && o.cantidad > 0.005).map((o) => (
            <li key={o.bodegaId}>{o.bodega}: <strong>{num(o.cantidad)}{unidad} libres</strong></li>
          ))}
          {faltaEnEmpresa && <li>Total {empresa}: <strong>{num(Math.max(totalEmpresa ?? 0, 0))}{unidad}</strong>, no alcanza</li>}
        </ul>
        {otra && (
          <div className="apartado-aviso-botones">
            <button type="button" onClick={() => a.cambiarBodegaItem(indice, String(otra.bodegaId), true)}>
              Despachar desde {otra.bodega}
            </button>
          </div>
        )}
        {otraEmpresa && enOtraEmpresa > 0.005 && (
          <p className={alcanzaOtra ? undefined : "apartado-aviso-venta-empresas"}>
            {nombreOtra} tiene {num(enOtraEmpresa)}{unidad} {otraEmpresa.cantidad > 0.005 ? `en ${aqui}` : "en total"}. Para usarlos,{" "}
            {nombreOtra} se los vende a {empresa}.
          </p>
        )}
      </div>
    );
  }

  // Lo que hay del código en la bodega de la línea, en palabras sencillas:
  // "Ricaurte tiene acero de Asia Business, pero todo está reservado…".
  function disponibilidadDelCodigo(item: (typeof a.formulario.items)[number], datos: DatosDisponibilidad) {
    const bodega = almacen.bodegas.find((b) => String(b.id) === String(item.bodegaId))?.nombre || "Esta bodega";
    const empresa = EMPRESAS[item.empresa || a.formulario.empresa] || "esta empresa";
    const rollos = datos.cantidadRollos ?? 0;
    const libre = datos.metrosDisponibles ?? 0;
    const enCamino = datos.metrosEnCamino ?? 0;
    const porRepartir = datos.metrosPorRepartir ?? 0;
    if (rollos === 0 && !enCamino && !porRepartir) {
      return <p className="inventario-error u-solo-arriba-025">{bodega} no tiene rollos de {empresa} con este código.</p>;
    }
    return (
      <p className="inventario-carga-ayuda u-solo-arriba-025">
        {rollos === 0
          ? <>{bodega} no tiene rollos de {empresa} con este código.</>
          : libre > 0.005
            ? <>{bodega} tiene <strong>{num(libre)} m disponibles</strong> de {empresa} ({rollos} rollo{rollos === 1 ? "" : "s"}
                {(datos.metrosReservados ?? 0) > 0 && <>; otros {num(datos.metrosReservados)} m ya están reservados para otras cotizaciones</>}).</>
            : <>{bodega}: <strong>sin material libre de {empresa}</strong> (todo está apartado).</>}
        {(enCamino > 0 || porRepartir > 0) && (
          <>
            <br />
            Además, a {empresa} le {enCamino > 0 ? <>vienen {num(enCamino)} m en camino</> : null}
            {enCamino > 0 && porRepartir > 0 ? " y " : ""}
            {porRepartir > 0 && <>Admin Inventario tiene {num(porRepartir)} m por repartir</>}
            {(datos.metrosEsperando ?? 0) > 0 && <> ({num(datos.metrosEsperando)} m de eso ya están apartados)</>}.{" "}
            <strong>Puedes apartar hasta {num(datos.metrosParaApartar)} m.</strong>
          </>
        )}
      </p>
    );
  }

  // Línea de stock en la que se está creando un producto que no existía.

  const navigate = useNavigate();

  const notificaciones = contarNotificacionesBarraLateral(almacen, sesion);
  const [mensajeInformativo, setMensajeInformativo] = useState("");
  // Cotizaciones que esperan la decisión de Admin Inventario: les falta
  // material y hay de una importación que solo se vende en rollo completo.
  const [esperandoDecision, setEsperandoDecision] = useState<Map<number, string>>(new Map());
  const cargarEsperandoDecision = useCallback(async () => {
    try {
      const datos = await api.get<{ apartado_id: number; codigo: string; metros_faltantes: number; importaciones: string }[]>(
        "/importaciones-controladas/alertas/pendientes") || [];
      setEsperandoDecision(new Map(datos.map((d) => [d.apartado_id,
        `Faltan ${d.metros_faltantes.toLocaleString("es-CO")} m de ${d.codigo} en esta bodega y hay de la ${d.importaciones} (solo se vende en rollo completo). Hasta que Admin Inventario decida no se puede producir.`])));
    } catch {
      /* Sin conexión un momento: se conserva lo que había. */
    }
  }, []);
  useEffect(() => { cargarEsperandoDecision(); }, [cargarEsperandoDecision, a.apartados]);
  // Acciones que cambian el estado de un apartado piden confirmación: antes
  // un clic accidental lo enviaba a producción o cerraba la producción.
  // Carga desde Excel y salida con hoja de vida (solo Admin Inventario).
  const [mostrarImportar, setMostrarImportar] = useState(false);
  const [salidaAbierta, setSalidaAbierta] = useState<number | null>(null);
  // "Separar": el cliente no se lleva todo y parte pasa a una cotización nueva.
  const [separarAbierta, setSepararAbierta] = useState<number | null>(null);
  const cerrarSeparar = useCallback(() => setSepararAbierta(null), []);
  // "Unir": lo contrario de Separar; otra cotización pasa sus líneas a esta.
  const [unirAbierta, setUnirAbierta] = useState<number | null>(null);
  // Orden interna con lámina lisa producida sin decir en qué se convierte.
  const [conversionAbierta, setConversionAbierta] = useState<ApartadoDeLista | null>(null);
  const [siigoTraslado, setSiigoTraslado] = useState<ApartadoDeLista | null>(null);
  const cerrarUnir = useCallback(() => setUnirAbierta(null), []);
  // Las que se pueden unir a esta: misma bodega, empresa y estado (ver backend unir_apartado).
  const candidatasParaUnir = (ap: ApartadoDeLista) => a.apartados.filter((otra) => otra.id !== ap.id && !otra.ordenInterna
    && otra.bodegaId === ap.bodegaId && otra.empresa === ap.empresa && otra.estado === ap.estado);
  const cerrarSalida = useCallback(() => setSalidaAbierta(null), []);
  const [lineasExpandidas, setLineasExpandidas] = useState<Set<number>>(new Set());
  function alternarLineas(id: number) {
    setLineasExpandidas((actual) => {
      const nueva = new Set(actual);
      if (nueva.has(id)) nueva.delete(id); else nueva.add(id);
      return nueva;
    });
  }

  // Filtros de la lista (en el navegador, sobre lo que llegó del servidor).
  const [filtroTexto, setFiltroTexto] = useState("");
  const [filtroCodigo, setFiltroCodigo] = useState("");
  const codigosBuscados = useMemo(() => codigosDelFiltro(filtroCodigo), [filtroCodigo]);
  const [filtroBodega, setFiltroBodega] = useState("");
  const [filtroEmpresa, setFiltroEmpresa] = useState("");
  const [soloPendientesSalida, setSoloPendientesSalida] = useState(false);
  // Las entregadas (la bodega ya les dio "Salida") y las canceladas no se
  // mezclan con las que siguen abiertas: cada una va en su pestaña.
  const [pestana, setPestana] = useState<Pestana>("cotizaciones");
  function cambiarPestana(nueva: Pestana) {
    setPestana(nueva);
    setSoloPendientesSalida(false);
    a.setFiltroEstado("");
  }
  // La búsqueda va al servidor (todo el historial), un momento después de escribir.
  const { setBusqueda } = a;
  useEffect(() => {
    const espera = setTimeout(() => {
      const texto = filtroTexto.trim();
      setBusqueda((actual) => (actual.texto === texto && actual.codigos.join(" ") === codigosBuscados.join(" ")
        ? actual : { texto, codigos: codigosBuscados }));
    }, 400);
    return () => clearTimeout(espera);
  }, [filtroTexto, codigosBuscados, setBusqueda]);
  const apartadosFiltrados = useMemo(() => {
    const texto = filtroTexto.trim().toLowerCase();
    // Por número, de mayor a menor (4002, 4001, 4000…), sin importar cuándo
    // se creó cada una; las órdenes internas (OI-…) van después. Las partes de
    // un mismo número (3811, 3811-AR, 3776-SAL) quedan juntas, la primera arriba.
    return [...a.apartados].sort((x, y) => {
      const kx = claveDeNumero(x.numeroCotizacion), ky = claveDeNumero(y.numeroCotizacion);
      return kx.orden - ky.orden || ky.numero - kx.numero || kx.texto.localeCompare(ky.texto) || x.id - y.id;
    }).filter((ap) =>
      vaEnPestana(ap, pestana)
      && (!texto || ap.numeroCotizacion.toLowerCase().includes(texto) || ap.cliente.toLowerCase().includes(texto)
        || (ap.siigoNumero || "").toLowerCase().includes(texto))
      && (codigosBuscados.length === 0 || ap.items.some((it) => lineaUsaCodigo(it, codigosBuscados)))
      && (!filtroBodega || String(ap.bodegaId) === filtroBodega)
      && (!filtroEmpresa || ap.empresa === filtroEmpresa)
      && (!soloPendientesSalida || ESTADOS_CANCELABLES.includes(ap.estado)));
  }, [a.apartados, filtroTexto, codigosBuscados, filtroBodega, filtroEmpresa, soloPendientesSalida, pestana]);

  // Excel de TODAS las cotizaciones: las que faltan por producir, las
  // pendientes por dar salida, las entregadas y las anuladas, en orden de
  // número. Cada fila dice en qué pestaña de Apartados se busca. Usa los
  // filtros de búsqueda, código, bodega y empresa, pero no la pestaña ni el
  // estado: siempre salen las cuatro.
  const [descargando, setDescargando] = useState(false);
  async function descargarExcel() {
    setDescargando(true);
    try {
      // La lista en pantalla trae solo lo reciente (o lo buscado): se piden todas.
      const datos = await api.get<Record<string, unknown>[]>("/apartados");
      const todas = (datos || []).map(apartadoDesdeApi)
        .filter((ap) => sesion.rol !== "administrativo" || ap.bodegaId === sesion.bodegaId);
      const texto = filtroTexto.trim().toLowerCase();
      const pasaFiltros = (ap: (typeof a.apartados)[number]) =>
        (!texto || ap.numeroCotizacion.toLowerCase().includes(texto) || ap.cliente.toLowerCase().includes(texto)
        || (ap.siigoNumero || "").toLowerCase().includes(texto))
        && (codigosBuscados.length === 0 || ap.items.some((it) => lineaUsaCodigo(it, codigosBuscados)))
        && (!filtroBodega || String(ap.bodegaId) === filtroBodega)
        && (!filtroEmpresa || ap.empresa === filtroEmpresa);
      const fecha = (valor: string | null) => (valor ? formatearFechaColombia(valor, false) : "");
      // En qué pestaña está y cómo se llama esa situación, en ese orden.
      const GRUPOS: [Pestana, string, string][] = [
        ["cotizaciones", "1. Falta por producir", "Apartados → Cotizaciones"],
        ["pendientes_salida", "2. Pendiente por dar salida", "Apartados → Pendientes por dar salida"],
        ["entregadas", "3. Entregada", "Apartados → Entregadas"],
        ["canceladas", "4. Anulada", "Apartados → Anuladas"],
      ];
      // Todas juntas en orden de número (4041, 4042, 4043...): la columna
      // SITUACIÓN dice en qué pestaña está cada una.
      const lista = GRUPOS.flatMap(([pestanaGrupo, situacion, donde]) => todas
        .filter((ap) => vaEnPestana(ap, pestanaGrupo) && pasaFiltros(ap))
        .map((ap) => ({ ap, situacion, donde })))
        .sort(({ ap: x }, { ap: y }) => {
          // Primero las cotizaciones (4041, 4042...), luego traslados (TR-), órdenes internas (OI-) y el resto.
          const grupo = (n: string) => (/^\s*\d/.test(n) ? 0 : /^\s*TR-/i.test(n) ? 1 : /^\s*OI-/i.test(n) ? 2 : 3);
          const kx = claveDeNumero(x.numeroCotizacion), ky = claveDeNumero(y.numeroCotizacion);
          return grupo(x.numeroCotizacion) - grupo(y.numeroCotizacion) || kx.numero - ky.numero
            || kx.texto.localeCompare(ky.texto) || x.id - y.id;
        });
      if (lista.length === 0) { window.alert("No hay cotizaciones con esos filtros."); return; }
      const cabecera = ({ ap, situacion, donde }: (typeof lista)[number]) => ({
        "Situación": situacion, "Dónde buscarla": donde,
        "Cotización": ap.numeroCotizacion, "Cliente": ap.ordenInterna ? "Orden interna" : ap.cliente,
        "Bodega": ap.bodegaNombre, "Empresa": EMPRESAS[ap.empresa] || ap.empresa,
        "Estado en el sistema": porDarSalida(ap) && ap.estado !== "entregado" ? "Por dar salida" : (ETIQUETAS_ESTADO[ap.estado] || ap.estado),
        "Creada": fecha(ap.fechaCreacion), "Creada por": ap.creadoPor, "Entregada": fecha(ap.fechaEntregado),
      });
      // Las de Siigo traen saltos de línea y tabulaciones: en Excel quedaban
      // renglones escondidos dentro de la celda. Todo en un solo renglón.
      const descripcionLinea = (it: (typeof a.apartados)[number]["items"][number]) =>
        (it.descripcion || it.productoDescripcion || it.codigoInterno || it.productoCodigo || "").replace(/\s+/g, " ").trim();
      // Una fila por cada producto de la cotización (una sin líneas, como las
      // unidas a otra, sale en una fila vacía).
      // "Línea" cuenta la cotización completa: sus partes (una por bodega,
      // mismo número) suman sus productos ("1 de 3", "2 de 3", "3 de 3").
      const totalDeLineas = new Map<string, number>();
      for (const { ap } of lista) {
        const clave = numeroSinEmpresa(ap.numeroCotizacion).toUpperCase();
        totalDeLineas.set(clave, (totalDeLineas.get(clave) ?? 0) + ap.items.length);
      }
      const lineaActual = new Map<string, number>();
      const resumen = lista.flatMap((fila) => (fila.ap.items.length ? fila.ap.items : [null]).map((it) => {
        const deRollo = it?.modalidad === "por_rollo";
        const clave = numeroSinEmpresa(fila.ap.numeroCotizacion).toUpperCase();
        const numeroLinea = it ? (lineaActual.get(clave) ?? 0) + 1 : 0;
        if (it) lineaActual.set(clave, numeroLinea);
        return {
          ...cabecera(fila),
          "Línea": it ? `${numeroLinea} de ${totalDeLineas.get(clave)}` : "",
          "Producto": it ? descripcionLinea(it) : "",
          "Código": it ? (deRollo ? codigoReal(it.codigoInterno) : it.productoCodigo || "") : "",
          "Cantidad": it ? it.cantidad : "",
          "Medida (m)": it?.medida ?? "",
          "Metros de rollo": it && deRollo
            ? (it.metrosRequeridos ?? metrosDeLinea(it.cantidad, it.medida ?? 0, it.tipoProducto, it.descripcion).metros) : "",
          "Tipo": !it ? "" : it.rolloId ? "Rollo completo" : deRollo ? "Material por rollo" : "Producto de stock",
          "Siigo": fila.ap.siigoNumero,
        };
      }));
      // Hoja "SALIDA": las mismas columnas de la hoja SALIDA del Excel de
      // inventario (inventario 1000.xlsx), una fila por línea, más en qué
      // situación está y dónde buscarla en el sistema.
      const EMPRESA_EXCEL: Record<string, string> = { AR: "ARQUITEJAS", ABG: "ASIA", [AMBAS_EMPRESAS]: "LAS DOS" };
      const empresaExcel = (sigla: string) => EMPRESA_EXCEL[sigla] || sigla;
      // Nombre del material como en la hoja SALIDA: LR30020,33 → "LAMINA PREPINTADA ROJO 3002 0,33",
      // CA50170,27 → "CABALLETE AZUL 5017 0,27", MD0,68 → "LAMINA METALDECK 0,68".
      const COLOR_LETRA: Record<string, string> = { A: "AZUL", R: "ROJO", B: "BLANCO", N: "NEGRO", P: "PLATEADO", T: "TERRACOTA TEXTURIZADO", V: "VERDE" };
      const productoDeCodigo = (codigo: string | null) => {
        const texto = (codigo || "").trim().toUpperCase();
        const metaldeck = /^MD(\d,\d+)$/.exec(texto);
        if (metaldeck) return `LAMINA METALDECK ${metaldeck[1]}`;
        const m = /^([LC])([A-Z])(\d{4})\d,(\d+)$/.exec(texto);
        if (!m || !COLOR_LETRA[m[2]]) return "";
        const tipo = m[1] === "L" ? (m[2] === "P" ? "LAMINA PREPINTADA PLATEADA" : "LAMINA PREPINTADA") : "CABALLETE";
        const color = m[1] === "L" && m[2] === "P" ? "" : `${COLOR_LETRA[m[2]]} `;
        return `${tipo} ${color}${m[3]} 0,${m[4]}`.replace(/\s+/g, " ");
      };
      const calibreDe = (codigo: string | null) => { const m = /,(\d+)$/.exec(codigo || ""); return m ? `0,${m[1]}` : ""; };
      const salida = lista.flatMap((fila) => (fila.ap.items.length ? fila.ap.items : [null]).map((it) => {
        const { ap } = fila;
        const deRollo = it?.modalidad === "por_rollo";
        const codigo = it ? (deRollo ? codigoReal(it.codigoInterno) : it.productoCodigo) : "";
        const metros = it && deRollo ? (it.metrosRequeridos ?? metrosDeLinea(it.cantidad, it.medida ?? 0, it.tipoProducto, it.descripcion).metros) : null;
        return {
          "SITUACIÓN": fila.situacion, "DÓNDE BUSCARLA": fila.donde,
          "DE QUE EMPRESA SALE EL MATERIAL": empresaExcel((it?.empresaMaterial || ap.empresa) ?? ""),
          "# DE COT": ap.numeroCotizacion,
          "FECHA": fecha(ap.fechaCreacion),
          "CODIGO": codigo,
          "REFERENCIA": it?.rolloReferencia || "",
          "PRODUCTO": it ? (deRollo ? productoDeCodigo(codigo) || descripcionLinea(it) : (it.productoDescripcion || productoDeCodigo(codigo)).replace(/\s+/g, " ").trim()) : "",
          "CALIBRE": deRollo ? calibreDe(codigo) : "",
          "INFORMACION SIIGO": it ? `${descripcionLinea(it)} - BODEGA ${(ap.bodegaNombre || "").toUpperCase()}` : "",
          "SALE": it ? (deRollo ? metros ?? "" : it.cantidad) : "",
          "CLIENTE": ap.ordenInterna ? "ORDEN INTERNA" : ap.cliente,
          "RESPONSABLE VENTA": ap.creadoPor,
          "BODEGA DE SALIDA": (ap.bodegaNombre || "").toUpperCase(),
          "OBSERVACION": ap.estado === "entregado" ? "DESPACHADO" : "NO",
          "ESTADO": porDarSalida(ap) && ap.estado !== "entregado" ? "POR DAR SALIDA" : (ETIQUETAS_ESTADO[ap.estado] || ap.estado).toUpperCase(),
          "FECHA SALIDA": fecha(ap.fechaEntregado),
          "salida de la cot": empresaExcel(ap.empresa),
          "SIIGO": ap.siigoNumero,
        };
      }));
      const cuenta = (s: string) => lista.filter((f) => f.situacion === s).length;
      const totales = GRUPOS.map(([, situacion, donde]) => ({ "Situación": situacion, "Dónde buscarla": donde, "Cotizaciones": cuenta(situacion) }));
      totales.push({ "Situación": "TOTAL", "Dónde buscarla": "", "Cotizaciones": lista.length });
      const hoy = new Date().toLocaleDateString("es-CO").replace(/\//g, "-");
      await exportarHojasAExcel([
        { nombre: "SALIDA", filas: salida },
        { nombre: "Cotizaciones", filas: resumen },
        { nombre: "Totales", filas: totales },
      ], `Cotizaciones ${hoy}.xlsx`);
    } catch {
      window.alert("No se pudo descargar el Excel. Intenta de nuevo.");
    } finally {
      setDescargando(false);
    }
  }

  // Con "Filtrar por código" (un código, un espesor como 0,43 o un RAL como
  // 3002): los metros que las cotizaciones abiertas todavía no han producido,
  // por código y bodega.
  const faltaPorProducir = useMemo(() => {
    if (codigosBuscados.length === 0 || pestana !== "cotizaciones") return [];
    const grupos = new Map<string, { codigo: string; bodega: string; metros: number; rollos: number; cotizaciones: string[] }>();
    for (const ap of apartadosFiltrados) {
      if (!["apartado", "enviado_a_produccion", "en_produccion"].includes(ap.estado)) continue;
      for (const it of ap.items) {
        if (it.modalidad !== "por_rollo" || !lineaUsaCodigo(it, codigosBuscados) || (it.metrosPendientes ?? 0) <= 0.005) continue;
        const codigo = (it.codigoInterno || "").toUpperCase();
        const clave = `${codigo}|${ap.bodegaNombre}`;
        const g = grupos.get(clave) || { codigo, bodega: ap.bodegaNombre, metros: 0, rollos: 0, cotizaciones: [] };
        g.metros += it.metrosPendientes ?? 0;
        if (it.rolloId) g.rollos += 1;
        if (!g.cotizaciones.includes(ap.numeroCotizacion)) g.cotizaciones.push(ap.numeroCotizacion);
        grupos.set(clave, g);
      }
    }
    return [...grupos.values()].sort((x, y) => x.codigo.localeCompare(y.codigo) || x.bodega.localeCompare(y.bodega));
  }, [apartadosFiltrados, codigosBuscados, pestana]);

  // Paginación en el navegador: con cientos de cotizaciones la tabla era eterna.
  const [paginaApartados, setPaginaApartados] = useState(1);
  useEffect(() => { setPaginaApartados(1); }, [filtroTexto, filtroCodigo, filtroBodega, filtroEmpresa, soloPendientesSalida, a.filtroEstado, pestana]);
  const hayFiltros = Boolean(filtroTexto || filtroCodigo || filtroBodega || filtroEmpresa || soloPendientesSalida || a.filtroEstado);
  function limpiarFiltros() {
    setFiltroTexto(""); setFiltroCodigo(""); setFiltroBodega(""); setFiltroEmpresa(""); setSoloPendientesSalida(false); a.setFiltroEstado("");
  }
  // Admin Inventario y el vendedor ven cada cotización en UNA fila aunque salga de varias
  // bodegas (en el backend es una parte por bodega, con el mismo número).
  // Las bodegas siguen viendo solo su parte.
  const gruposFiltrados = useMemo(() => {
    if (!veTodasLasBodegas) {
      // La bodega ve la cotización completa: su parte primero y, al lado, lo
      // que sale de otras bodegas (solo para mirar).
      return apartadosFiltrados.map((ap) => [ap, ...a.partesDeOtrasBodegas
        .filter((otra) => numeroSinEmpresa(otra.numeroCotizacion) === numeroSinEmpresa(ap.numeroCotizacion) && otra.empresa === ap.empresa)
        .sort((x, y) => x.id - y.id)]);
    }
    const porNumero = new Map<string, ApartadoDeLista[]>();
    for (const ap of apartadosFiltrados) {
      const clave = numeroSinEmpresa(ap.numeroCotizacion);
      const grupo = porNumero.get(clave);
      if (grupo) grupo.push(ap); else porNumero.set(clave, [ap]);
    }
    // La parte principal (la que se creó primero) va arriba.
    return [...porNumero.values()].map((grupo) => [...grupo].sort((x, y) => x.id - y.id));
  }, [apartadosFiltrados, veTodasLasBodegas, a.partesDeOtrasBodegas]);
  const totalPaginas = Math.max(1, Math.ceil(gruposFiltrados.length / APARTADOS_POR_PAGINA));
  const paginaSegura = Math.min(paginaApartados, totalPaginas);
  const gruposPagina = gruposFiltrados.slice((paginaSegura - 1) * APARTADOS_POR_PAGINA, paginaSegura * APARTADOS_POR_PAGINA);
  const paginacionApartados = { total: gruposFiltrados.length, pagina: paginaSegura, total_paginas: totalPaginas };
  function cambiarPagina(pagina: number) {
    setPaginaApartados(Math.min(Math.max(1, pagina), totalPaginas));
    setSalidaAbierta(null);
  }

  const [confirmacion, setConfirmacion] = useState<{
    titulo: string; mensaje: string; textoConfirmar: string; ejecutar: () => void;
  } | null>(null);

  // ---- Lo producido aquí que se entrega en otra bodega (ej. de Santander a Ricaurte) ----
  // "Copiar con otro NIT": la cotización que se creó en Siigo con el NIT equivocado.
  const [copiandoNit, setCopiandoNit] = useState<ApartadoDeLista | null>(null);
  const [nitNuevo, setNitNuevo] = useState("");
  const [clienteNuevo, setClienteNuevo] = useState("");
  const [errorCopia, setErrorCopia] = useState("");
  const [guardandoCopia, setGuardandoCopia] = useState(false);
  function abrirCopiaConNit(ap: ApartadoDeLista) {
    setCopiandoNit(ap); setNitNuevo(ap.clienteIdentificacion || ""); setClienteNuevo(ap.cliente || ""); setErrorCopia("");
  }
  async function confirmarCopiaConNit() {
    if (!copiandoNit || guardandoCopia) return;
    setGuardandoCopia(true);
    setErrorCopia("");
    try {
      const numero = await a.copiarConOtroNit(copiandoNit.id, nitNuevo, clienteNuevo);
      setMensajeInformativo(`Listo: quedó la ${numero} en Siigo con el NIT ${nitNuevo.trim()} y la ${copiandoNit.numeroCotizacion} quedó anulada aquí. Si le faltan productos, edítala. `
        + `Anula la ${copiandoNit.siigoNumero || copiandoNit.numeroCotizacion} en Siigo.`);
      setCopiandoNit(null);
    } catch (err) {
      setErrorCopia(err instanceof ErrorApi ? err.message : "No se pudo copiar. Revisa la conexión e intenta otra vez.");
    } finally {
      setGuardandoCopia(false);
    }
  }
  const [enviandoParte, setEnviandoParte] = useState<ApartadoDeLista | null>(null);
  const [destinoEnvio, setDestinoEnvio] = useState("");
  const [transportaEnvio, setTransportaEnvio] = useState("");
  const [errorEnvio, setErrorEnvio] = useState("");
  const [guardandoEnvio, setGuardandoEnvio] = useState(false);
  function imprimirDespacho(ap: ApartadoDeLista, destino?: string, transporta?: string) {
    const ventana = abrirVentanaImpresion();
    if (!ventana) return;
    imprimirDespachoProduccion(ventana, {
      numero: ap.numeroCotizacion, cliente: ap.cliente,
      origen: ap.envioEstado === "en_camino" ? ap.bodegaNombre : ap.bodegaNombre,
      destino: destino || ap.envioDestinoNombre || "", transporta: transporta ?? ap.envioTransporta ?? "",
      fecha: formatearFechaColombia(new Date().toISOString(), false),
      lineas: ap.items.map((it) => ({ descripcion: it.descripcion || it.productoDescripcion || it.codigoInterno || "", cantidad: cantidadLinea(it, almacen.unidadPorFamilia) })),
    });
  }
  async function confirmarEnvio() {
    if (!enviandoParte) return;
    if (!destinoEnvio) { setErrorEnvio("Escoge a qué bodega va."); return; }
    setGuardandoEnvio(true); setErrorEnvio("");
    try {
      const quedo = await api.patch<{ id: number }>(`/apartados/${enviandoParte.id}/enviar-a-bodega`, { bodega_destino_id: Number(destinoEnvio), transporta: transportaEnvio });
      const destino = almacen.bodegas.find((b) => String(b.id) === destinoEnvio)?.nombre || "";
      imprimirDespacho(enviandoParte, destino, transportaEnvio);
      // Si la cotización ya tenía su parte allá, lo enviado se unió a esa parte.
      setMensajeInformativo(quedo && quedo.id !== enviandoParte.id
        ? `Lo de la cotización ${enviandoParte.numeroCotizacion} va en camino a ${destino} y quedó dentro de su ${enviandoParte.numeroCotizacion} de ${destino}. ${destino} le da «Recibir» cuando llegue.`
        : `La cotización ${enviandoParte.numeroCotizacion} va en camino a ${destino}. ${destino} la recibe y le da la Salida.`);
      setEnviandoParte(null);
      await a.cargarApartados();
    } catch (err) {
      setErrorEnvio(err instanceof ErrorApi ? err.message : "No se pudo enviar.");
    } finally {
      setGuardandoEnvio(false);
    }
  }
  async function recibirEnvio(ap: ApartadoDeLista) {
    try {
      await api.patch(`/apartados/${ap.id}/recibir-envio`);
      setMensajeInformativo(ap.envioEstado === "en_camino"
        ? `Recibida la cotización ${ap.numeroCotizacion} de ${ap.bodegaNombre}.`
        : `Listo: llegó lo de la cotización ${ap.numeroCotizacion}.`);
      await a.cargarApartados();
    } catch (err) {
      setMensajeInformativo(err instanceof ErrorApi ? err.message : "No se pudo recibir.");
    }
  }

  // Al editar una cotización que también está en otra bodega (u otra empresa)
  // se le pueden quitar todas las líneas: se borra solo esta parte.
  // La cotización que se está editando (para saber cómo está en Siigo).
  const apartadoEditado = a.editandoId ? a.apartados.find((ap) => ap.id === a.editandoId) : undefined;
  const camposCliente = {
    formulario: a.formulario, nombreEmpresa: EMPRESAS[a.formulario.empresa] || a.formulario.empresa,
    vendedores: a.siigo.vendedores, centrosCosto: a.siigo.centrosCosto, cliente: a.siigo.cliente, consultarCliente: a.siigo.consultarCliente, actualizar: a.actualizarCampoSiigo,
    vendedorFijo: Boolean(apartadoEditado?.siigoId && apartadoEditado?.siigoVendedor),
  };
  const quitaEstaParte = Boolean(a.editandoId) && a.formulario.items.length === 0 && a.parteEditada.otrasPartes.length > 0;

  function guardarFormulario(evento: { preventDefault: () => void }) {
    evento.preventDefault();
    if (lineasQueSePasan.length) return;
    if (!quitaEstaParte) {
      a.crearApartado(evento);
      return;
    }
    setConfirmacion({
      titulo: `¿Quitar la cotización ${a.formulario.numeroCotizacion} de ${a.parteEditada.bodega}?`,
      mensaje: `La cotización ${a.formulario.numeroCotizacion} sigue activa en ${a.parteEditada.otrasPartes.join(", ")}. `
        + `Solo se borra la parte de ${a.parteEditada.bodega}: no queda como anulada y su material reservado queda libre.`,
      textoConfirmar: "Sí, quitar",
      ejecutar: () => a.crearApartado({ preventDefault: () => {} }),
    });
  }

  // "Iniciar Producción" solo puede navegar de verdad si quien hace clic es
  // jefe_planta (el único rol con acceso a /produccion) -- para
  // administrativo (que también ve Apartados) es informativo, ya que
  // RutaProtegida lo rechazaría si navegara ahí.
  function irAIniciarProduccion(numeroCotizacion: string) {
    if (sesion.rol === "jefe_planta") {
      navigate(`/produccion?cotizacion=${encodeURIComponent(numeroCotizacion)}`);
    } else {
      setMensajeInformativo("Esto lo debe iniciar Planta desde \"Registrar Producción\".");
    }
  }

  // Lo de una línea de la cotización: su descripción resaltada y sus avisos
  // (bodega, material de la otra empresa, cortar, con salida, faltan...).
  function datosDeLinea(it: ApartadoDeLista["items"][number], ap: ApartadoDeLista, parteDe?: Map<number, ApartadoDeLista>) {
    const activa = ESTADOS_CANCELABLES.includes(ap.estado);
    // Stock cargado del Excel: ya descontado, pero mientras la
    // cotización siga activa todavía hay que alistarlo y despacharlo.
    const parte = parteDe?.get(it.id);
    const stockPorAlistar = it.modalidad === "por_stock" && it.stockDescontado && !it.producidaEnNombre
      && (parte ? ESTADOS_CANCELABLES.includes(parte.estado) : activa);
    const lista = it.modalidad === "por_stock" ? it.stockDescontado && !stockPorAlistar : (it.metrosPendientes ?? 0) <= 0;
    // Con material del cliente el código lleva "MAQ<id>-": se muestra el de clasificación.
    const codigo = it.modalidad === "por_stock" ? "" : codigoReal(it.codigoInterno);
    // Solo la descripción (como en el otro aplicativo); sin ella, la cantidad y el código.
    const texto = it.descripcion || (it.modalidad === "por_stock" ? `${cantidadLinea(it, almacen.unidadPorFamilia)} ${it.productoDescripcion || `producto #${it.productoId}`}` : `${cantidadLinea(it, almacen.unidadPorFamilia)} ${codigo || ""}`);
    return {
      lista, codigo,
      descripcion: descripcionResaltada(texto, codigo ? colorDeCodigo(codigo) : "otro"),
      marcas: (
        <>
          {parte && (
            <span className="apartado-linea-bodega" title="De dónde sale">
              {parte.bodegaNombre}{parte.empresa !== ap.empresa ? ` · ${EMPRESAS[parte.empresa] || parte.empresa}` : ""}
            </span>
          )}
          {it.empresaMaterial && it.empresaMaterial !== (parte ?? ap).empresa && (
            <span className="etiqueta-otra-empresa" title={it.empresaMaterial === AMBAS_EMPRESAS
              ? "Planta usa rollos de las dos empresas; lo de la otra empresa queda como préstamo"
              : "El material sale de la otra empresa: queda como préstamo"}>
              Material de {nombreMaterial(it.empresaMaterial)}
            </span>
          )}
          {it.producidaEnNombre && (it.enCamino
            ? <span className="apartado-chip apartado-chip-envio" title="Lo produjo otra bodega y lo mandó para entregarlo desde aquí">🚚 En camino de {it.producidaEnNombre}</span>
            : <span className="apartado-chip apartado-chip-ok" title="Lo produjo otra bodega y ya llegó aquí">✓ Llegó de {it.producidaEnNombre}</span>)}
          {it.modalidad === "por_stock" && it.deSegunda && <span className="apartado-linea-cortar">DE SEGUNDA</span>}
          {it.modalidad === "por_stock" && it.hayFisico && !it.stockDescontado && (
            <span className="etiqueta-otra-empresa" title="El sistema no lo tenía; se confirmó que está en la bodega">
              Sin existencia en el sistema
            </span>
          )}
          {it.modalidad === "por_stock" && (it.medida || pideCorte(it.descripcion)) && (
            <span className="apartado-linea-cortar">CORTAR{it.medida ? ` a ${it.medida} m` : ""}</span>
          )}
          {stockPorAlistar
            ? <span className="apartado-linea-estado" title="El inventario ya lo descontó; falta alistarlo y despacharlo">stock ya descontado</span>
            : lista
            ? <span className="apartado-linea-estado" title="Ya tiene salida">✓ con salida</span>
            : it.modalidad === "por_rollo" && (it.metrosConsumidos ?? 0) > 0
              ? <span className="apartado-linea-estado">faltan {it.metrosPendientes} m</span>
              : null}
        </>
      ),
    };
  }

  // Hoja sin precios para imprimir: la cotización completa (todas sus partes
  // de esta fila), con la descripción de cada línea. Una línea de stock que
  // solo dice el código lleva el nombre del producto. La imprimen Admin
  // Inventario y los encargados de bodega (administrativo).
  const puedeImprimir = sesion.rol === "admin_inventario" || sesion.rol === "administrativo";
  async function imprimir(grupo: ApartadoDeLista[]) {
    const ventana = abrirVentanaImpresion();
    if (!ventana) {
      setMensajeInformativo("No se pudo preparar la hoja para imprimir. Recarga la página e intenta de nuevo.");
      return;
    }
    const ap = grupo[0];
    const variasBodegas = grupo.length > 1;
    const lineas = grupo.flatMap((parte) => parte.items.map((it) => ({ parte, it })))
      // En el orden guardado de la cotización (el que se acomodó con ↑ ↓); sin orden, por id.
      .sort((x, y) => ((x.it.orden ?? x.it.id) - (y.it.orden ?? y.it.id)) || x.it.id - y.it.id)
      .map(({ parte, it }) => {
        const codigo = it.productoCodigo || "";
        const soloCodigo = !it.descripcion || (codigo && it.descripcion.trim().toUpperCase() === codigo.toUpperCase());
        const descripcion = it.modalidad === "por_stock"
          ? (soloCodigo ? `${num(it.cantidad)} ${it.productoDescripcion || codigo}${codigo && it.productoDescripcion ? ` (${codigo})` : ""}` : it.descripcion)
          : it.descripcion || `${cantidadLinea(it, almacen.unidadPorFamilia)} ${it.codigoInterno || ""}`;
        const detalle = [
          it.rolloId ? `Rollo completo ${it.rolloReferencia || ""}`.trim() : "",
          variasBodegas ? `Sale de ${parte.bodegaNombre}` : "",
          it.modalidad === "por_stock" && it.medida ? `CORTAR a ${num(it.medida)} m` : "",
          it.modalidad === "por_stock" && it.deSegunda ? "DE SEGUNDA" : "",
        ].filter(Boolean).join(" · ");
        // La cantidad va aparte: muchas descripciones no la dicen (ej. "FIBRA DE VIDRIO ... DE 6").
        const cantidad = it.rolloId ? "1 rollo" : cantidadLinea(it, almacen.unidadPorFamilia);
        return { descripcion, detalle, cantidad };
      });
    let extra = { kilos: 0, lineas_sin_peso: 0, vendedor: "" };
    try {
      extra = (await api.get<typeof extra>(`/apartados/impresion?ids=${grupo.map((p) => p.id).join(",")}`)) || extra;
    } catch {
      // Sin kilos ni vendedor de Siigo: la hoja sale igual.
    }
    imprimirCotizacion(ventana, {
      numero: ap.trasladoA ? ap.numeroCotizacion : ap.siigoNumero || ap.numeroCotizacion,
      cotizacionSiigo: ap.trasladoA ? ap.siigoNumero || undefined : undefined,
      empresa: (EMPRESAS[ap.empresa] || ap.empresa || "").toUpperCase(),
      cliente: ap.cliente,
      fecha: formatearFechaColombia(ap.fechaCreacion, false),
      vendedor: extra.vendedor || ap.creadoPor,
      bodegas: grupo.map((p) => p.bodegaNombre).filter(Boolean).join(" + "),
      lineas, kilos: extra.kilos, lineasSinPeso: extra.lineas_sin_peso,
      trasladoA: ap.trasladoA || undefined,
      empresaSigla: ap.empresa,
    });
  }

  // Con "Filtrar por código", la línea que lo usa queda resaltada.
  function claseDeLinea(it: ApartadoDeLista["items"][number], lista: boolean): string | undefined {
    const clases = [lista && "apartado-linea-lista", lineaUsaCodigo(it, codigosBuscados) && "apartado-linea-coincide"].filter(Boolean);
    return clases.length ? clases.join(" ") : undefined;
  }

  // Todas las líneas de la cotización, de lado a lado debajo de su fila, en el
  // orden en que se escribieron: número, descripción, código, cantidad y avisos.
  // Subir/bajar una línea desde la tabla: guarda el orden de inmediato (no
  // toca cantidades ni stock). Lo hacen quienes pueden editar la cotización.
  const [ordenando, setOrdenando] = useState(false);
  // Línea que se está arrastrando y la fila sobre la que va (para marcarla).
  const [arrastrando, setArrastrando] = useState<{ apId: number; desde: number } | null>(null);
  const [sobreFila, setSobreFila] = useState<number | null>(null);
  // Lleva la línea de `desde` a `hasta` (flechas: un puesto; arrastrar: a cualquier puesto).
  async function moverLinea(ap: ApartadoDeLista, desde: number, hasta: number) {
    if (ordenando || desde === hasta || hasta < 0 || hasta >= ap.items.length) return;
    const ids = ap.items.map((it) => it.id);
    const [movida] = ids.splice(desde, 1);
    ids.splice(hasta, 0, movida);
    setOrdenando(true);
    a.ordenarLineasEnPantalla(ids);  // se mueve ya en pantalla; la tabla sigue abierta
    try {
      await api.put(`/apartados/${ap.id}/orden-lineas`, { item_ids: ids });
    } catch (error) {
      setMensajeInformativo(error instanceof Error ? error.message : "No se pudo cambiar el orden.");
      await a.cargarApartados();  // vuelve al orden guardado
    } finally {
      setOrdenando(false);
    }
  }

  function detalleDeLineas(ap: ApartadoDeLista, parteDe?: Map<number, ApartadoDeLista>) {
    const puedeOrdenar = a.puedeEditarApartados && !ap.trasladoA && ap.items.length > 1 && ESTADOS_CANCELABLES.includes(ap.estado);
    return (
      <div className="apartado-detalle">
        <div className="apartado-detalle-titulo">
          <strong>Cotización {ap.numeroCotizacion} · {ap.items.length} líneas</strong>
          <button type="button" className="apartado-ver-mas" onClick={() => alternarLineas(ap.id)}>Ocultar las líneas ▲</button>
        </div>
        <div className="apartado-detalle-contenedor">
          <table className="apartado-detalle-tabla">
            <thead>
              <tr>{puedeOrdenar && <th aria-label="Mover"></th>}<th>#</th><th>Descripción</th><th>Código</th><th>Cantidad</th><th>Avisos</th></tr>
            </thead>
            <tbody>
              {ap.items.map((it, posicion) => {
                const linea = datosDeLinea(it, ap, parteDe);
                return (
                  <tr key={it.id}
                    className={[claseDeLinea(it, linea.lista), arrastrando?.apId === ap.id && arrastrando.desde === posicion && "apartado-fila-arrastrada",
                      arrastrando?.apId === ap.id && sobreFila === posicion && arrastrando.desde !== posicion
                        && (arrastrando.desde < posicion ? "apartado-fila-soltar-abajo" : "apartado-fila-soltar-arriba")].filter(Boolean).join(" ") || undefined}
                    draggable={puedeOrdenar && !ordenando}
                    onDragStart={puedeOrdenar ? (e) => { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(it.id)); setArrastrando({ apId: ap.id, desde: posicion }); } : undefined}
                    onDragOver={puedeOrdenar ? (e) => { if (arrastrando?.apId !== ap.id) return; e.preventDefault(); if (sobreFila !== posicion) setSobreFila(posicion); } : undefined}
                    onDrop={puedeOrdenar ? (e) => { e.preventDefault(); if (arrastrando?.apId === ap.id) void moverLinea(ap, arrastrando.desde, posicion); setArrastrando(null); setSobreFila(null); } : undefined}
                    onDragEnd={puedeOrdenar ? () => { setArrastrando(null); setSobreFila(null); } : undefined}>
                    {puedeOrdenar && (
                      <td className="apartado-detalle-mover">
                        <span className="apartado-mover">
                          <span className="apartado-agarrar" title="Arrastra para mover" aria-hidden="true">⠿</span>
                          <button type="button" aria-label={`Subir línea ${posicion + 1}`} title="Subir"
                            disabled={ordenando || posicion === 0} onClick={() => moverLinea(ap, posicion, posicion - 1)}>↑</button>
                          <button type="button" aria-label={`Bajar línea ${posicion + 1}`} title="Bajar"
                            disabled={ordenando || posicion === ap.items.length - 1} onClick={() => moverLinea(ap, posicion, posicion + 1)}>↓</button>
                        </span>
                      </td>
                    )}
                    <td className="apartado-detalle-num">{posicion + 1}</td>
                    <td className="apartado-detalle-desc">{linea.descripcion}</td>
                    <td className="apartado-detalle-codigo">
                      {linea.codigo || (it.productoCodigo ? (
                        <>
                          {it.productoCodigo}
                          {it.productoDescripcion && <span className="apartado-detalle-producto">{it.productoDescripcion}</span>}
                        </>
                      ) : "Stock")}
                    </td>
                    <td className="apartado-detalle-cantidad">{cantidadLinea(it, almacen.unidadPorFamilia)}</td>
                    <td><div className="apartado-linea-cabeza">{linea.marcas}</div></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    );
  }

  // Lo de UNA parte de la cotización (una bodega): sus líneas, su estado y sus
  // botones. Admin Inventario ve la cotización completa en una sola fila, con
  // un bloque así por bodega (ver gruposFiltrados).
  // `parteDe` (solo cotización de varias bodegas): de qué parte es cada
  // línea, para ponerle su bodega al lado.
  function lineasDeParte(ap: ApartadoDeLista, parteDe?: Map<number, ApartadoDeLista>) {
    const itemsRollo = ap.items.filter((it) => it.modalidad === "por_rollo");
    const itemsStock = ap.items.filter((it) => it.modalidad === "por_stock");
    const rolloPendientes = itemsRollo.filter((it) => (it.metrosPendientes ?? 0) > 0).length;
    return (
      <>
      <ul className="apartado-lineas">
        {ap.items.filter((it, i) => i < LINEAS_VISIBLES || (!lineasExpandidas.has(ap.id) && lineaUsaCodigo(it, codigosBuscados))).map((it) => {
          const linea = datosDeLinea(it, ap, parteDe);
          return (
            <li key={it.id} className={claseDeLinea(it, linea.lista)}>
              <div className="apartado-linea-texto">{linea.descripcion}</div>
              <div className="apartado-linea-cabeza">{linea.marcas}</div>
            </li>
          );
        })}
      </ul>
      {ap.items.length > LINEAS_VISIBLES && (
        <button type="button" className="apartado-ver-mas" onClick={() => alternarLineas(ap.id)}>
          {lineasExpandidas.has(ap.id) ? "Ocultar las líneas ▲" : `Ver las ${ap.items.length} líneas ▼`}
        </button>
      )}
      <div className="apartado-chips">
        {ap.envioEstado === "en_camino" && (
          <span className="apartado-chip apartado-chip-envio" title={`Enviada por ${ap.envioEnviadoPor}${ap.envioTransporta ? ` · lleva: ${ap.envioTransporta}` : ""}`}>
            🚚 En camino de {ap.bodegaNombre} a {ap.envioDestinoNombre}
          </span>
        )}
        {ap.envioEstado === "recibido" && (
          <span className="apartado-chip apartado-chip-ok" title={`Recibida por ${ap.envioRecibidoPor}`}>
            ✓ Producida en {ap.envioOrigenNombre}, recibida aquí
          </span>
        )}
        {esperandoDecision.has(ap.id) && (
          <span className="apartado-chip apartado-chip-alerta" title={esperandoDecision.get(ap.id)}>
            ⚠ Esperando autorización de Admin Inventario
          </span>
        )}
        {ap.maquila && (
          <span className="apartado-chip apartado-chip-envio" title="El cliente trae el material; solo se le cobra la fabricación">
            🧱 Material del cliente
          </span>
        )}
        {itemsRollo.length > 0 && (
          <span className={`apartado-chip ${rolloPendientes ? "" : "apartado-chip-ok"}`}>
            Rollo {itemsRollo.length - rolloPendientes}/{itemsRollo.length}{rolloPendientes ? "" : " ✓"}
          </span>
        )}
        {itemsStock.length > 0 && (
          <span className={`apartado-chip ${ap.stockSeparadoConfirmado ? "apartado-chip-ok" : ""}`}>
            Stock {ap.stockSeparadoConfirmado ? "separado ✓" : "por separar"}
          </span>
        )}
      </div>
      {ap.faltantes.length > 0 && (
        <div className="apartado-faltantes">
          <strong>⏳ Esperando material</strong>
          <ul>
            {ap.faltantes.map((f) => <li key={f}>{f.replace(/^faltan /, "")}</li>)}
          </ul>
          {ap.faltantesEnCamino && <p>🚚 Ya viene en camino: puedes enviarla a producción y Planta la produce cuando llegue.</p>}
        </div>
      )}
      {ap.maquila && (
        <PanelMaterialCliente apartado={ap} puedeRegistrar={puedeRegistrarMaterialCliente(ap)} alCambiar={a.cargarApartados} />
      )}
      </>
    );
  }

  // Material del cliente: lo registra la bodega donde está la cotización, Admin Inventario o el vendedor.
  function puedeRegistrarMaterialCliente(ap: ApartadoDeLista) {
    return esAdminInventario || sesion.rol === "vendedor" || (sesion.rol === "administrativo" && ap.bodegaId === sesion.bodegaId);
  }

  function estadoDeParte(ap: ApartadoDeLista) {
    return (
      <>
      {ap.ordenInterna && ap.estado === "produccion_terminada"
        ? <span className="apartados-estado estado-produccion_terminada">Por convertir la lámina lisa</span>
        : porDarSalida(ap) && !CERRADAS.includes(ap.estado)
        ? <span className="apartados-estado estado-por_dar_salida">Por dar salida</span>
        : <span className={`apartados-estado estado-${ap.estado}`}>{ETIQUETAS_ESTADO[ap.estado] || ap.estado}</span>}
      </>
    );
  }

  // Ventas y maquilas necesitan aprobación antes de producción (las órdenes
  // internas y los traslados no). Se aprueba la cotización entera.
  const necesitaAprobacion = (ap: ApartadoDeLista) => !ap.ordenInterna && !ap.trasladoA;
  const partesDe = (numero: string) => [...a.apartados, ...a.partesDeOtrasBodegas]
    .filter((p) => p.numeroCotizacion === numero && p.estado !== "cancelado");
  const faltaAprobar = (ap: ApartadoDeLista) => necesitaAprobacion(ap) && !partesDe(ap.numeroCotizacion).some((p) => p.aprobadaPor);

  const faltaAutorizarDespacho = (ap: ApartadoDeLista) => necesitaAprobacion(ap)
    && !partesDe(ap.numeroCotizacion).some((p) => p.despachoAutorizadoPor);

  function accionesAprobacion(ap: ApartadoDeLista) {
    if (!a.puedeAprobar || !necesitaAprobacion(ap) || ap.estado === "cancelado") return null;
    const partes = partesDe(ap.numeroCotizacion);
    // Lista para salir: producción terminada, o solo espera sus rollos completos.
    const paraDespachar = partes.some((p) => p.estado === "produccion_terminada" || soloEsperaRollosCompletos(p));
    if (paraDespachar && !partes.some((p) => p.estado === "entregado")) {
      return faltaAutorizarDespacho(ap) ? (
        <button onClick={() => setConfirmacion({
          titulo: `¿Autoriza el despacho de ${ap.numeroCotizacion}?`,
          mensaje: "La bodega ya le podrá dar salida.",
          textoConfirmar: "Sí, autorizo despacho",
          ejecutar: () => a.autorizarDespacho(ap.id),
        })}>Autorizo despacho</button>
      ) : (
        <button onClick={() => setConfirmacion({
          titulo: `¿Quitar la autorización de despacho de ${ap.numeroCotizacion}?`,
          mensaje: "La bodega no le podrá dar salida hasta que la vuelvas a autorizar.",
          textoConfirmar: "Sí, quitar autorización",
          ejecutar: () => a.quitarAutorizacionDespacho(ap.id),
        })}>Quitar autorización de despacho</button>
      );
    }
    if (faltaAprobar(ap)) {
      if (!partes.some((p) => p.estado === "apartado")) return null;
      return (
        <button onClick={() => setConfirmacion({
          titulo: `¿${ap.numeroCotizacion} ya está aprobada?`,
          mensaje: "Queda lista para enviar a producción.",
          textoConfirmar: "Sí, está aprobada",
          ejecutar: () => a.aprobarCotizacion(ap.id),
        })}>¿Ya está aprobada?</button>
      );
    }
    if (!partes.every((p) => p.estado === "apartado")) return null;
    return (
      <button onClick={() => setConfirmacion({
        titulo: `¿Quitar la aprobación de ${ap.numeroCotizacion}?`,
        mensaje: "No se podrá enviar a producción hasta que la vuelvas a aprobar.",
        textoConfirmar: "Sí, quitar aprobación",
        ejecutar: () => a.quitarAprobacion(ap.id),
      })}>Quitar aprobación</button>
    );
  }

  function accionesDeParte(ap: ApartadoDeLista) {
    const enCamino = ap.items.filter((it) => it.enCamino);
    const recibirLineas = enCamino.length > 0 && ap.envioEstado !== "en_camino"
      && (esAdminInventario || (sesion.rol === "administrativo" && ap.bodegaId === sesion.bodegaId));
    const origenes = [...new Set(enCamino.map((it) => it.producidaEnNombre))].join(", ");
    return (
      <>
        {recibirLineas && (
          <button className="apartado-boton-recibir" onClick={() => setConfirmacion({
            titulo: `¿Llegó lo de ${origenes}?`,
            mensaje: `Confirma que llegó a ${ap.bodegaNombre} lo que produjo ${origenes} para la cotización ${ap.numeroCotizacion}: `
              + `${enCamino.map((it) => it.descripcion || it.productoDescripcion || it.codigoInterno).join("; ")}.`,
            textoConfirmar: "Sí, llegó",
            ejecutar: () => recibirEnvio(ap),
          })}>✓ Recibir lo de {origenes}</button>
        )}
        {accionesPropiasDeParte(ap)}
      </>
    );
  }

  function accionesPropiasDeParte(ap: ApartadoDeLista) {
    const itemsRollo = ap.items.filter((it) => it.modalidad === "por_rollo");
    // Lámina por producir o productos de stock por alistar (una
    // cotización solo de stock, ej. UPVC con corte, también va a Planta).
    const tieneProduccionPendiente = (ap.estado === "enviado_a_produccion" || ap.estado === "en_produccion")
      && !ap.salidaPendiente
      && (calcularSolicitudesPendientes([ap]).length > 0 || calcularStockParaAlistar([ap]).length > 0);
    // Lo producido en otra bodega que viene en camino: la que lo recibe le da
    // "Recibir" (y después la Salida); la que lo mandó ya no hace nada más.
    if (ap.envioEstado === "en_camino") {
      const esDestino = esAdminInventario || (sesion.rol === "administrativo" && ap.envioDestinoBodegaId === sesion.bodegaId);
      return (
        <>
          {esDestino && (
            <button className="apartado-boton-recibir" onClick={() => setConfirmacion({
              titulo: `¿Llegó la cotización ${ap.numeroCotizacion}?`,
              mensaje: `Confirma que recibiste lo que mandó ${ap.bodegaNombre}${ap.envioTransporta ? ` (lo trajo: ${ap.envioTransporta})` : ""}. Pasa a ${ap.envioDestinoNombre} y desde ahí le das la Salida al cliente.`,
              textoConfirmar: "Sí, llegó",
              ejecutar: () => recibirEnvio(ap),
            })}>✓ Recibir</button>
          )}
          {(esDestino || a.puedeMarcarEntregado || esAdminInventario) && (
            <button onClick={() => imprimirDespacho(ap)}>Imprimir despacho</button>
          )}
        </>
      );
    }
    // Traslado a una bodega sin inventario (San Gil): no va a Siigo. Si lleva
    // material por rollo (tejas por producir) pasa por Planta como una
    // cotización; cuando sale el camión se le da Salida y se descuenta todo.
    if (ap.trasladoA) {
      const porProducir = ap.items.some((it) => it.modalidad === "por_rollo" && !it.rolloId
        && (it.metrosRequeridos ?? 0) - (it.metrosConsumidos ?? 0) > 0.005);
      const enProduccion = ap.estado === "enviado_a_produccion" || ap.estado === "en_produccion";
      // La encargada de otra bodega que lo pidió solo lo ve: lo maneja la bodega de donde sale.
      if (sesion.rol === "administrativo" && ap.bodegaId !== sesion.bodegaId) {
        return <span className="rollos-texto-ayuda">Lo maneja {ap.bodegaNombre}</span>;
      }
      const puedeSalir = a.puedeCrearTraslado && (
        (ap.estado === "apartado" && !porProducir) || (enProduccion && ap.salidaPendiente) || ap.estado === "produccion_terminada");
      return (
        <>
          {/* Planta lo produce igual que una cotización: abre Registrar Producción con sus líneas. */}
          {tieneProduccionPendiente && !veTodasLasBodegas && (
            <button onClick={() => irAIniciarProduccion(ap.numeroCotizacion)}>
              {itemsRollo.some((it) => (it.metrosPendientes ?? 0) > 0) ? "Iniciar Producción" : "Alistar pedido"}
            </button>
          )}
          {a.puedeMarcarTerminado && !ap.salidaPendiente && enProduccion && (
            <button onClick={() => setConfirmacion({
              titulo: `¿Marcar como terminada la producción de ${ap.numeroCotizacion}?`,
              mensaje: "Se cierra la producción de este traslado y se descuenta el stock de sus productos apartados. No se puede deshacer.",
              textoConfirmar: "Sí, marcar terminada",
              ejecutar: () => a.marcarApartadoProduccionTerminada(ap.id),
            })}>Marcar producción terminada</button>
          )}
          {a.puedeEnviarAProduccion && ap.estado === "apartado" && porProducir && (
            <button
              title={ap.faltantes.length && !ap.faltantesEnCamino ? ap.faltantes.join("; ") : undefined}
              onClick={() => confirmarEnvioAProduccion(ap)}
            >Enviar a producción</button>
          )}
          {a.puedeQuitarDeProduccion && enProduccion && !ap.salidaPendiente && (
            <button onClick={() => setConfirmacion({
              titulo: `¿Quitar ${ap.numeroCotizacion} de producción?`,
              mensaje: "Vuelve a «Apartado» con su material reservado y Planta deja de verlo. Solo se puede si Planta todavía no ha registrado producción.",
              textoConfirmar: "Sí, quitar de producción",
              ejecutar: () => a.quitarVariosDeProduccion([ap.id]),
            })}>Quitar de producción</button>
          )}
          {puedeSalir && (
            <button onClick={() => setConfirmacion({
              titulo: `¿Ya salió el traslado ${ap.numeroCotizacion} a ${ap.trasladoA}?`,
              mensaje: `Se descuenta todo del inventario de ${ap.bodegaNombre}: los productos y los rollos completos (enteros); `
                + `lo producido ya se descontó en Planta. `
                + `No entra a ninguna otra bodega porque ${ap.trasladoA} no lleva inventario en el sistema. No se puede deshacer.`,
              textoConfirmar: "Sí, ya salió",
              ejecutar: () => a.darSalidaTraslado(ap.id),
            })}>Salida a {ap.trasladoA}</button>
          )}
          {a.puedeCrearTraslado && ap.estado === "apartado" && (
            <button className="inventario-boton-eliminar" onClick={() => setConfirmacion({
              titulo: `¿Anular el traslado ${ap.numeroCotizacion}?`,
              mensaje: "El material que tenía apartado queda libre otra vez.",
              textoConfirmar: "Sí, anular traslado",
              ejecutar: () => a.cancelarApartado(ap.id),
            })}>Anular</button>
          )}
        </>
      );
    }
    return (
      <>
      {esAdminInventario && (
        <button title="Las producciones de esta cotización, para revisarlas o imprimirlas"
          onClick={() => navigate(`/hoja-vida?cotizacion=${encodeURIComponent(ap.numeroCotizacion)}`)}>
          Ver hoja de vida
        </button>
      )}
      {esAdminInventario && ap.ordenInterna && ap.estado !== "cancelado"
        && ap.items.some((it) => it.tipoProducto === "lamina_lisa" && !it.convertirEn) && (
        <button title="La lámina lisa de esta orden queda lisa. Si la quieres convertir en caballetes o flanches, toca aquí" onClick={() => setConversionAbierta(ap)}>
          Convertir lámina lisa
        </button>
      )}
      {a.puedeEnviarAProduccion && ap.estado === "apartado" && (faltaAprobar(ap) ? (
        <button disabled>Falta aprobación</button>
      ) : (
        <button
          title={ap.faltantes.length ? (ap.faltantesEnCamino ? "El material que falta ya viene en camino"
            : ap.faltantes.join("; ")) : undefined}
          onClick={() => confirmarEnvioAProduccion(ap)}
        >Enviar a producción</button>
      ))}
      {a.puedeQuitarDeProduccion && (ap.estado === "enviado_a_produccion" || ap.estado === "en_produccion") && (
        <button onClick={() => setConfirmacion({
          titulo: `¿Quitar ${ap.numeroCotizacion} de producción?`,
          mensaje: "Vuelve a «Apartado» con su material reservado y Planta deja de verla. Solo se puede si Planta todavía no ha registrado producción de ella.",
          textoConfirmar: "Sí, quitar de producción",
          ejecutar: () => a.quitarVariosDeProduccion([ap.id]),
        })}>Quitar de producción</button>
      )}
      {a.puedeEditarApartados && ap.siigoPendiente && ESTADOS_CANCELABLES.includes(ap.estado) && (
        <button title={ap.siigoError} disabled={a.subiendoASiigo === ap.id} onClick={() => a.subirApartadoASiigo(ap.id)}>
          {a.subiendoASiigo === ap.id ? "Enviando a Siigo..." : ap.siigoId ? "Actualizar en Siigo" : "Subir a Siigo"}
        </button>
      )}
      {/* Ya entregada o terminada (no se puede editar): Admin Inventario vuelve a
          mandar a Siigo lo que tiene el programa, ej. después de corregir una
          línea. No toca el inventario. */}
      {esAdminInventario && ap.siigoId && !ap.trasladoA && !ap.ordenInterna
        && (ap.estado === "entregado" || ap.estado === "produccion_terminada") && (
        <button title={ap.siigoPendiente && ap.siigoError ? ap.siigoError : "Manda otra vez a Siigo las cantidades y valores que tiene el programa"}
          disabled={a.subiendoASiigo === ap.id}
          onClick={() => setConfirmacion({
            titulo: `¿Actualizar ${ap.numeroCotizacion} en Siigo?`,
            mensaje: "Siigo queda con las cantidades (kilos, centímetros o unidades) y valores que tiene el programa para esta cotización. No cambia nada del inventario.",
            textoConfirmar: "Sí, actualizar en Siigo",
            ejecutar: () => a.subirApartadoASiigo(ap.id),
          })}>
          {a.subiendoASiigo === ap.id ? "Enviando a Siigo..." : "Actualizar en Siigo"}
        </button>
      )}
      {a.puedeEditarApartados && (ap.siigoPendiente || ap.observaciones.includes("Separada de la cotización"))
        && !ap.siigoId && ap.estado !== "cancelado" && !ap.trasladoA && !ap.ordenInterna && (
        <button title="Si ya la hicieron a mano en Siigo: se enlaza con esa, sin crear otra" disabled={a.subiendoASiigo === ap.id}
          onClick={() => a.enlazarApartadoConSiigo(ap.id, ap.numeroCotizacion)}>Enlazar con una de Siigo</button>
      )}
      {a.puedeEditarApartados && ap.siigoId && ap.estado === "apartado" && !ap.ordenInterna && !ap.trasladoA
        && (sesion?.rol === "admin_inventario" || !ap.aprobadaPor) && (
        <button title="Crea una igual en Siigo (mismo NIT u otro) y anula esta" onClick={() => abrirCopiaConNit(ap)}>
          Copiar a una nueva
        </button>
      )}
      {(a.puedeCancelarApartados ? ESTADOS_CANCELABLES.includes(ap.estado) : esMiOrdenInterna(ap) && ap.estado === "apartado") && (
        <button className="inventario-boton-eliminar" onClick={() => setConfirmacion({
          titulo: `¿Anular el apartado ${ap.numeroCotizacion}?`,
          mensaje: (ap.estado === "apartado"
            ? "El material que tenía reservado queda libre para otras ventas."
            : "Ya fue enviado a producción. Al anularlo, el material que faltaba por producir queda libre para otras ventas y los productos de stock que ya se descontaron vuelven a la bodega. La lámina que ya se produjo NO vuelve al inventario.")
            + (ap.siigoId ? ` En Siigo NO se anula: después anula ${ap.siigoNumero} allá a mano.` : ""),
          textoConfirmar: "Sí, anular apartado",
          ejecutar: () => a.cancelarApartado(ap.id),
        })}>Anular</button>
      )}
      {/* Sin líneas = se unió a otra: no se elimina (así se sabe a dónde fueron). */}
      {a.puedeCancelarApartados && ap.estado === "cancelado" && ap.items.length > 0 && !ap.items.some((it) => it.tieneProduccionRegistrada) && (
        <button className="inventario-boton-eliminar" onClick={() => setConfirmacion({
          titulo: `¿Eliminar la cotización anulada ${ap.numeroCotizacion}?`,
          mensaje: "Se borra de la lista para siempre. No afecta el inventario: su material ya quedó libre al anularla.",
          textoConfirmar: "Sí, eliminar",
          ejecutar: () => a.eliminarApartado(ap.id),
        })}>Eliminar</button>
      )}
      {esAdminInventario && ESTADOS_CANCELABLES.includes(ap.estado) && !ap.ordenInterna && (
        <button onClick={() => { setSepararAbierta(null); setSalidaAbierta(ap.id); }}>Registrar salida</button>
      )}
      {!ap.ordenInterna && (ap.items.length > 1 || (ap.items[0]?.cantidad ?? 0) > 1)
        && ((esAdminInventario && (ESTADOS_CANCELABLES.includes(ap.estado) || ap.estado === "produccion_terminada"))
          || (a.puedeMarcarEntregado && ap.estado === "produccion_terminada" && !ap.ordenInterna)) && (
        <button onClick={() => { setSalidaAbierta(null); setSepararAbierta(ap.id); }}>Separar</button>
      )}
      {!ap.ordenInterna && candidatasParaUnir(ap).length > 0
        && ((esAdminInventario && (ESTADOS_CANCELABLES.includes(ap.estado) || ap.estado === "produccion_terminada"))
          || (a.puedeMarcarEntregado && ap.estado === "produccion_terminada")) && (
        <button onClick={() => { setSalidaAbierta(null); setSepararAbierta(null); setUnirAbierta(ap.id); }}>Unir</button>
      )}
      {tieneProduccionPendiente && !veTodasLasBodegas && (
        <button onClick={() => irAIniciarProduccion(ap.numeroCotizacion)}>
          {itemsRollo.some((it) => (it.metrosPendientes ?? 0) > 0) ? "Iniciar Producción" : "Alistar pedido"}
        </button>
      )}
      {a.puedeMarcarTerminado && !ap.salidaPendiente && (ap.estado === "enviado_a_produccion" || ap.estado === "en_produccion") && (
        <button onClick={() => setConfirmacion({
          titulo: `¿Marcar como terminada la producción de ${ap.numeroCotizacion}?`,
          mensaje: "Se cierra la producción de esta cotización y se descuenta el stock de sus productos apartados. No se puede deshacer.",
          textoConfirmar: "Sí, marcar terminada",
          ejecutar: () => a.marcarApartadoProduccionTerminada(ap.id),
        })}>Marcar producción terminada</button>
      )}
      {a.puedeMarcarEntregado && ((ap.estado === "produccion_terminada" && !ap.ordenInterna) || soloEsperaRollosCompletos(ap))
        && faltaAutorizarDespacho(ap) && <button disabled>Falta autorizar despacho</button>}
      {a.puedeMarcarEntregado && ((ap.estado === "produccion_terminada" && !ap.ordenInterna) || soloEsperaRollosCompletos(ap))
        && !faltaAutorizarDespacho(ap) && (
        <button onClick={() => setConfirmacion({
          titulo: `¿Dar salida a la cotización ${ap.numeroCotizacion}?`,
          mensaje: `Confirma que el pedido ya salió de la bodega y se entregó a ${ap.cliente || "el cliente"}. Queda como Entregado y no se puede deshacer.`
            + (soloEsperaRollosCompletos(ap) ? " Los rollos completos de la cotización salen enteros del inventario." : ""),
          textoConfirmar: "Sí, dar salida",
          ejecutar: () => a.marcarApartadoEntregado(ap.id),
        })}>Salida</button>
      )}
      {ap.estado === "produccion_terminada" && !ap.ordenInterna && !ap.items.some((it) => it.rolloId)
        && (esAdminInventario || (sesion.rol === "administrativo" && ap.bodegaId === sesion.bodegaId)) && (
        <button title="Se produjo aquí pero se entrega desde otra bodega: la otra la recibe y le da la Salida"
          onClick={() => { setEnviandoParte(ap); setDestinoEnvio(""); setTransportaEnvio(""); setErrorEnvio(""); }}>
          Enviar a otra bodega
        </button>
      )}
      </>
    );
  }

  // Botones de una cotización de varias bodegas: lo que se hace a toda la
  // cotización va en un solo botón; lo que es de una bodega (Registrar salida,
  // Separar) pregunta de cuál.
  const [eligiendoBodega, setEligiendoBodega] = useState<{ accion: "salida" | "separar"; numero: string } | null>(null);
  function accionesDeCotizacion(grupo: ApartadoDeLista[]) {
    const numero = grupo[0].numeroCotizacion;
    const activas = grupo.filter((parte) => ESTADOS_CANCELABLES.includes(parte.estado));
    const porEnviar = grupo.filter((parte) => parte.estado === "apartado");
    const esperando = porEnviar.flatMap((parte) => parte.faltantesEnCamino ? [] : parte.faltantes);
    const conSalida = activas.filter((parte) => !parte.ordenInterna);
    const primeraActiva = activas[0];
    const separables = grupo.filter((parte) => !parte.ordenInterna && (parte.items.length > 1 || (parte.items[0]?.cantidad ?? 0) > 1)
      && (ESTADOS_CANCELABLES.includes(parte.estado) || parte.estado === "produccion_terminada"));
    const eliminables = grupo.filter((parte) => parte.estado === "cancelado" && parte.items.length > 0
      && !parte.items.some((it) => it.tieneProduccionRegistrada));
    const elegir = (accion: "salida" | "separar", partes: ApartadoDeLista[]) => {
      if (partes.length === 1) {
        if (accion === "salida") { setSepararAbierta(null); setSalidaAbierta(partes[0].id); }
        else { setSalidaAbierta(null); setSepararAbierta(partes[0].id); }
        setEligiendoBodega(null);
      } else {
        setEligiendoBodega(eligiendoBodega?.accion === accion && eligiendoBodega.numero === numero ? null : { accion, numero });
      }
    };
    const enProduccion = grupo.filter((parte) => parte.estado === "enviado_a_produccion" || parte.estado === "en_produccion");
    const opciones = eligiendoBodega?.numero === numero
      ? (eligiendoBodega.accion === "salida" ? activas : separables)
      : [];
    return (
      <>
      {a.puedeEnviarAProduccion && porEnviar.length > 0 && faltaAprobar(porEnviar[0]) && (
        <button disabled>Falta aprobación</button>
      )}
      {a.puedeEnviarAProduccion && porEnviar.length > 0 && !faltaAprobar(porEnviar[0]) && (
        <button
          title={esperando.length ? esperando.join("; ") : undefined}
          onClick={() => setConfirmacion({
            titulo: `¿Enviar ${numero} a producción?`,
            mensaje: `Planta verá esta cotización como pendiente de producir (${porEnviar.map((p) => p.bodegaNombre).join(" y ")}).`,
            textoConfirmar: "Sí, enviar a producción",
            ejecutar: () => a.enviarVariosAProduccion(porEnviar.map((p) => p.id)),
          })}
        >Enviar a producción</button>
      )}
      {esAdminInventario && (
        <button title="Las producciones de esta cotización, para revisarlas o imprimirlas"
          onClick={() => navigate(`/hoja-vida?cotizacion=${encodeURIComponent(numero)}`)}>
          Ver hoja de vida
        </button>
      )}
      {a.puedeQuitarDeProduccion && enProduccion.length > 0 && (
        <button onClick={() => setConfirmacion({
          titulo: `¿Quitar ${numero} de producción?`,
          mensaje: `Vuelve a «Apartado» con su material reservado (${enProduccion.map((p) => p.bodegaNombre).join(" y ")}) y Planta deja de verla. `
            + "Solo se puede si Planta todavía no ha registrado producción de ella.",
          textoConfirmar: "Sí, quitar de producción",
          ejecutar: () => a.quitarVariosDeProduccion(enProduccion.map((p) => p.id)),
        })}>Quitar de producción</button>
      )}
      {/* Siigo: la cotización es una sola allá (todas sus partes van juntas). */}
      {a.puedeEditarApartados && primeraActiva && primeraActiva.siigoPendiente && !primeraActiva.ordenInterna && !primeraActiva.trasladoA && (
        <button title={primeraActiva.siigoError} disabled={a.subiendoASiigo === primeraActiva.id} onClick={() => a.subirApartadoASiigo(primeraActiva.id)}>
          {a.subiendoASiigo === primeraActiva.id ? "Enviando a Siigo..." : primeraActiva.siigoId ? "Actualizar en Siigo" : "Subir a Siigo"}
        </button>
      )}
      {a.puedeEditarApartados && primeraActiva && !primeraActiva.siigoId && !primeraActiva.ordenInterna && !primeraActiva.trasladoA
        && (primeraActiva.siigoPendiente || primeraActiva.observaciones.includes("Separada de la cotización")) && (
        <button title="Si ya la hicieron a mano en Siigo: se enlaza con esa, sin crear otra" disabled={a.subiendoASiigo === primeraActiva.id}
          onClick={() => a.enlazarApartadoConSiigo(primeraActiva.id, numero)}>Enlazar con una de Siigo</button>
      )}
      {a.puedeEditarApartados && primeraActiva && primeraActiva.siigoId && !primeraActiva.ordenInterna && !primeraActiva.trasladoA
        && activas.length === grupo.length && grupo.every((parte) => parte.estado === "apartado")
        && (sesion?.rol === "admin_inventario" || !grupo.some((parte) => parte.aprobadaPor)) && (
        <button title="Crea una igual en Siigo (mismo NIT u otro) y anula esta" onClick={() => abrirCopiaConNit(primeraActiva)}>
          Copiar a una nueva
        </button>
      )}
      {a.puedeCancelarApartados && activas.length > 0 && (
        <button className="inventario-boton-eliminar" onClick={() => setConfirmacion({
          titulo: `¿Anular la cotización ${numero}?`,
          mensaje: `Se anula completa (${activas.map((p) => p.bodegaNombre).join(" y ")}). El material que tenía reservado queda libre para otras ventas. `
            + "Los productos de stock que ya se descontaron vuelven a la bodega; la lámina que ya se produjo NO vuelve al inventario."
            + (activas.some((p) => p.siigoId) ? ` En Siigo NO se anula: después anula ${activas.find((p) => p.siigoId)?.siigoNumero} allá a mano.` : ""),
          textoConfirmar: "Sí, anular cotización",
          ejecutar: () => a.cancelarVarios(activas.map((p) => p.id)),
        })}>Anular</button>
      )}
      {a.puedeCancelarApartados && eliminables.length === grupo.length && (
        <button className="inventario-boton-eliminar" onClick={() => setConfirmacion({
          titulo: `¿Eliminar la cotización anulada ${numero}?`,
          mensaje: "Se borra de la lista para siempre. No afecta el inventario: su material ya quedó libre al anularla.",
          textoConfirmar: "Sí, eliminar",
          ejecutar: () => a.eliminarVarios(eliminables.map((p) => p.id)),
        })}>Eliminar</button>
      )}
      {esAdminInventario && conSalida.length > 0 && (
        <button onClick={() => elegir("salida", conSalida)}>Registrar salida</button>
      )}
      {esAdminInventario && separables.length > 0 && (
        <button onClick={() => elegir("separar", separables)}>Separar</button>
      )}
      {opciones.length > 0 && (
        <div className="apartado-elegir-bodega">
          <span>¿De qué bodega?</span>
          {opciones.map((parte) => (
            <button key={parte.id} type="button" onClick={() => elegir(eligiendoBodega!.accion, [parte])}>{parte.bodegaNombre}</button>
          ))}
        </div>
      )}
      </>
    );
  }

  function abrirEdicion(partes: ApartadoDeLista[]) {
    setSalidaAbierta(null);
    a.abrirEdicionApartado(partes[0], partes.slice(1));
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  return (
    <div className="layout-con-sidebar">
      <BarraLateral sesion={sesion} onCerrarSesion={onCerrarSesion} notificaciones={notificaciones} />

      <div className="layout-contenido">
        <div className="inventario-page">
          {/* Título a la izquierda; acciones a la derecha, con UNA
              principal (la que más se usa según el rol) y las demás en contorno. */}
          <div className="pagina-cabecera">
            <div className="pagina-cabecera-texto">
              <h1 className="inventario-titulo">Apartados</h1>
            </div>
            {(a.puedeCrearApartados || a.puedeCrearOrdenInterna || a.puedeCrearTraslado) && !a.mostrarFormularioApartado && !mostrarImportar && (
              <div className="pagina-acciones">
                {esAdminInventario && (
                  <button className="boton-terciario" onClick={() => setMostrarImportar(true)}>
                    <IconoSubir /> Cargar desde Excel
                  </button>
                )}
                {a.puedeCrearOrdenInterna && (
                  <button className="boton-secundario" onClick={() => a.abrirFormularioApartado(true)}>
                    + Orden interna
                  </button>
                )}
                {a.puedeCrearTraslado && (
                  <button className={a.puedeCrearApartados ? "boton-secundario" : "inventario-boton"}
                    onClick={() => a.abrirFormularioApartado(false, "San Gil")}>
                    + Traslado a San Gil
                  </button>
                )}
                {a.puedeCrearApartados && (
                  <button className="boton-secundario" onClick={() => a.abrirFormularioApartado(false, "", true)}
                    title="El cliente trae su material y solo se le cobra la fabricación">
                    + Maquila
                  </button>
                )}
                {a.puedeCrearApartados && (
                  <button className="inventario-boton" onClick={() => a.abrirFormularioApartado()}>
                    + Nuevo apartado
                  </button>
                )}
              </div>
            )}
          </div>

          {a.errorAccionApartado && <p className="inventario-error">{a.errorAccionApartado}</p>}
          {a.avisoSiigo && (
            <p className={a.avisoSiigo.tipo === "ok" ? "siigo-aviso" : "siigo-aviso siigo-aviso-pendiente"} role="status">
              {a.avisoSiigo.texto}{" "}
              <button type="button" className="inventario-boton-cancelar" onClick={() => a.setAvisoSiigo(null)}>Cerrar</button>
            </p>
          )}

          {a.mostrarFormularioApartado && (
            <form className="inventario-form apartado-form" onSubmit={guardarFormulario} noValidate>
              <h2 className="inventario-form-subtitulo">
                {a.formulario.trasladoA ? (a.editandoId ? `Editar traslado ${a.formulario.numeroCotizacion}` : `Nuevo traslado a ${a.formulario.trasladoA || "otra bodega"}`) : a.formulario.ordenInterna
                  ? (a.editandoId ? `Editar orden ${a.formulario.numeroCotizacion}` : "Nueva orden de producción interna")
                  : a.formulario.maquila ? (a.editandoId ? `Editar maquila ${a.formulario.numeroCotizacion}` : "Nueva maquila")
                  : a.editandoId ? `Editar cotización ${a.formulario.numeroCotizacion}` : "Nuevo apartado"}
              </h2>

              <h3 className="apartado-form-seccion"><span className="apartado-form-paso">1</span> Datos {a.formulario.trasladoA ? "del traslado" : `de la ${a.formulario.ordenInterna ? "orden" : "cotización"}`}</h3>
              {!a.formulario.ordenInterna && !a.formulario.trasladoA && (
                <AvisoSiigoCotizacion
                  nombreEmpresa={EMPRESAS[a.formulario.empresa] || a.formulario.empresa} empresaConectada={a.siigo.empresaConectada}
                  enSiigo={a.siigo.enSiigo} editando={Boolean(a.editandoId)}
                  numeroEnSiigo={apartadoEditado?.siigoNumero ?? ""} pendiente={Boolean(apartadoEditado?.siigoPendiente)}
                  motivo={apartadoEditado?.siigoError ?? ""}
                />
              )}
              <div className="inventario-form-grid apartado-form-datos">
                <div>
                  <label>{a.formulario.trasladoA ? "El material es de *" : "Esta cotización es de *"}</label>
                  <select value={a.formulario.empresa} onChange={(e) => a.actualizarCampoApartado("empresa", e.target.value)}>
                    <option value="">Elige la empresa...</option>
                    {Object.entries(EMPRESAS).map(([sigla, nombre]) => (
                      <option key={sigla} value={sigla}>{nombre}</option>
                    ))}
                  </select>
                </div>
                {a.formulario.trasladoA && (
                  <div>
                    <label htmlFor="traslado-destino">Va para la bodega *</label>
                    <input id="traslado-destino" value={a.formulario.trasladoA}
                      onChange={(e) => a.actualizarCampoApartado("trasladoA", e.target.value || " ")} />
                  </div>
                )}
                {a.formulario.trasladoA && !a.editandoId && (
                  <CampoCotizacionSiigoTraslado empresa={a.formulario.empresa} numero={a.formulario.siigoNumeroTraslado}
                    alCambiar={(valor) => a.actualizarCampoApartado("siigoNumeroTraslado", valor)} />
                )}
                {/* La que va a Siigo no lleva número aquí: lo pone Siigo. Un traslado lleva el suyo ("TR-0001"). */}
                {!a.siigo.enSiigo && !a.formulario.trasladoA && (
                  <div>
                    <label>Número de cotización *</label>
                    <input
                      placeholder={a.formulario.empresa ? "Ej. 3953" : "Se pone solo al elegir la empresa"}
                      value={a.formulario.numeroCotizacion}
                      onChange={(e) => a.actualizarCampoApartado("numeroCotizacion", e.target.value)}
                    />
                  </div>
                )}
                {a.siigo.enSiigo && <CampoSiigoCliente campo="nit" {...camposCliente} />}
                {!a.formulario.ordenInterna && !a.formulario.trasladoA && (
                  <div>
                    <label>Cliente</label>
                    <input
                      value={a.formulario.cliente}
                      placeholder={a.siigo.enSiigo ? "Sale de Siigo al escribir la cédula/NIT" : undefined}
                      onChange={(e) => a.actualizarCampoApartado("cliente", e.target.value)}
                    />
                  </div>
                )}
                {a.siigo.enSiigo && <CampoSiigoCliente campo="vendedor" {...camposCliente} />}
                {a.siigo.enSiigo && <CampoSiigoCliente campo="centro" {...camposCliente} />}
                {a.siigo.enSiigo && (
                  <div>
                    <label htmlFor="tipo-cliente">Tipo de cliente{a.editandoId ? "" : " *"}</label>
                    <select id="tipo-cliente" value={a.formulario.tipoCliente}
                      onChange={(e) => a.actualizarCampoSiigo("tipoCliente", e.target.value)}>
                      <option value="">Elige...</option>
                      {TIPOS_CLIENTE.map((t) => <option key={t.valor} value={t.valor}>{t.etiqueta}</option>)}
                    </select>
                  </div>
                )}
              </div>

              <h3 className="apartado-form-seccion">
                <span className="apartado-form-paso">2</span> Productos
                <span className="apartado-form-contador">{a.formulario.items.filter((i) => !esStockEnVezDeProducir(i)).length}</span>
              </h3>
              {a.formulario.items.map((item, indice) => esStockEnVezDeProducir(item) ? null : (
                <Fragment key={indice}>
                {a.formulario.items.slice(0, indice).some((i) => !esStockEnVezDeProducir(i)) && (
                  <button type="button" className="apartado-insertar" onClick={() => a.insertarItemApartado(indice)}>
                    + Insertar producto aquí
                  </button>
                )}
                <div className="apartado-item">
                  <div className="apartado-item-cabecera">
                  <span className="apartado-item-numero">Producto {a.formulario.items.slice(0, indice + 1).filter((i) => !esStockEnVezDeProducir(i)).length}</span>
                  {a.formulario.items.filter((i) => !esStockEnVezDeProducir(i)).length > 1 && (() => {
                    const numero = a.formulario.items.slice(0, indice + 1).filter((i) => !esStockEnVezDeProducir(i)).length;
                    const total = a.formulario.items.filter((i) => !esStockEnVezDeProducir(i)).length;
                    return (
                      <span className="apartado-mover">
                        <button type="button" aria-label={`Subir producto ${numero}`} title="Subir"
                          disabled={numero === 1} onClick={() => a.moverItemApartado(indice, -1)}>↑</button>
                        <button type="button" aria-label={`Bajar producto ${numero}`} title="Bajar"
                          disabled={numero === total} onClick={() => a.moverItemApartado(indice, 1)}>↓</button>
                      </span>
                    );
                  })()}
                  {item.id && (item.metrosConsumidos || item.stockDescontado) ? (
                    <p className="apartado-linea-con-salida">
                      ✓ Esta línea ya tiene salida{item.stockDescontado ? " (stock descontado)" : `: ${item.metrosConsumidos} m`}.
                      {item.stockDescontado ? " No se puede cambiar." : " Puedes subirla, pero no quitarla ni bajarla de lo que ya salió."}
                      {item.bodegaId && ` Sale de ${almacen.bodegas.find((b) => String(b.id) === String(item.bodegaId))?.nombre || "otra bodega"}.`}
                      {item.stockDescontado && esAdminInventario && (
                        <button type="button" className="apartado-linea-devolver" onClick={() => setConfirmacion({
                          titulo: "¿Devolver esta línea a la bodega?",
                          mensaje: `Úsalo solo si esas unidades NO salieron de la bodega (por ejemplo, vino del Excel y no había stock). `
                            + `Vuelven ${item.cantidad} al stock del producto, queda la entrada en el historial y la línea se puede cambiar (por ejemplo, a fabricación).`,
                          textoConfirmar: "Sí, devolver a la bodega",
                          ejecutar: () => a.devolverLineaABodega(indice),
                        })}>Devolver a la bodega</button>
                      )}
                    </p>
                  ) : null}
                  {a.formulario.maquila && (
                    <span className="etiqueta-otra-empresa" title="No se aparta nada de nuestro inventario">Material del cliente</span>
                  )}
                  {!(item.metrosConsumidos || item.stockDescontado) && (
                    <div className="apartado-linea-cabecera">
                      {/* Con material del cliente no se elige empresa: el material es de él. */}
                      {!a.formulario.maquila && <select
                        aria-label="Empresa de la que sale el material de este producto"
                        className={`apartados-select ${item.empresa ? "apartados-select-activo" : ""}`}
                        value={item.empresa || a.formulario.empresa}
                        disabled={!a.formulario.empresa}
                        onChange={(e) => a.cambiarEmpresaItem(indice, e.target.value)}
                      >
                        {!a.formulario.empresa && <option value="">Material de...</option>}
                        {Object.entries(EMPRESAS).map(([sigla, nombre]) => (
                          <option key={sigla} value={sigla}>Material de {nombre}</option>
                        ))}
                        {/* Solo lámina por producir: un producto o un rollo completo es de una sola empresa. */}
                        {item.modalidad === "por_rollo" && (
                          <option value={AMBAS_EMPRESAS}>Material de las dos empresas</option>
                        )}
                      </select>}
                      {a.formulario.maquila ? null : item.empresa === AMBAS_EMPRESAS ? (
                        <span className="etiqueta-otra-empresa" title="Planta puede usar rollos de las dos empresas; lo que salga de rollos de la otra empresa queda como préstamo">
                          Material de las dos empresas
                        </span>
                      ) : item.empresa && item.empresa !== a.formulario.empresa && (
                        <span className="etiqueta-otra-empresa" title="Sigue siendo la misma cotización: lo que salga de esta línea queda como préstamo">
                          Préstamo de {EMPRESAS[item.empresa] || item.empresa}
                        </span>
                      )}
                      {(a.formulario.trasladoA || !a.bodegaFija) && <select
                        aria-label="Bodega de donde sale este producto"
                        title="Si las líneas salen de varias bodegas, al guardar la cotización queda repartida (mismo número)."
                        className="apartados-select apartados-select-activo"
                        value={item.bodegaId || ""}
                        onChange={(e) => a.cambiarBodegaItem(indice, e.target.value)}
                      >
                        <option value="">Sale de la bodega...</option>
                        {almacen.bodegas.map((b) => (
                          <option key={b.id} value={b.id}>Sale de {b.nombre}</option>
                        ))}
                      </select>}
                    </div>
                  )}
                  {(a.formulario.items.length > 1 || a.parteEditada.otrasPartes.length > 0) && !(item.metrosConsumidos || item.stockDescontado) && (
                    <button type="button" className="apartado-item-quitar" onClick={() => a.quitarItemApartado(indice)}
                      aria-label={`Quitar el producto ${indice + 1}`}>
                      Quitar
                    </button>
                  )}
                  </div>
                  <div className="inventario-form-grid apartado-item-campos">
                  {a.formulario.ordenInterna && !item.id && (
                    <div className="u-fila-completa">
                      <label>Qué hace esta línea</label>
                      <div className="apartado-tipos" role="group" aria-label="Qué hace esta línea">
                        <button type="button" className={`apartado-tipo-boton ${item.modalidad === "por_rollo" ? "apartado-tipo-activo" : ""}`}
                          onClick={() => a.cambiarModalidadItem(indice, "por_rollo")}>
                          Producir del rollo
                        </button>
                        <button type="button" className={`apartado-tipo-boton ${item.modalidad === "por_stock" ? "apartado-tipo-activo" : ""}`}
                          onClick={() => a.cambiarModalidadItem(indice, "por_stock")}>
                          Tiras desarrollo 40 → caballetes
                        </button>
                      </div>
                    </div>
                  )}
                  <div className={item.id || a.formulario.ordenInterna || a.formulario.maquila ? "u-fila-completa u-oculto" : "u-fila-completa"}>
                    <label>Tipo de material</label>
                    <div className="apartado-tipos" role="group" aria-label="Tipo de material">
                      <button
                        type="button"
                        className={`apartado-tipo-boton ${item.modalidad === "por_rollo" ? "apartado-tipo-activo" : ""}`}
                        onClick={() => a.cambiarModalidadItem(indice, "por_rollo")}
                      >
                        Material por rollo
                      </button>
                      <button
                        type="button"
                        className={`apartado-tipo-boton ${item.modalidad === "por_stock" ? "apartado-tipo-activo" : ""}`}
                        onClick={() => a.cambiarModalidadItem(indice, "por_stock")}
                      >
                        Producto de stock
                      </button>
                      <button
                        type="button"
                        className={`apartado-tipo-boton ${item.modalidad === "rollo_completo" ? "apartado-tipo-activo" : ""}`}
                        onClick={() => a.cambiarModalidadItem(indice, "rollo_completo")}
                      >
                        Rollo completo
                      </button>
                    </div>
                  </div>

                  {item.modalidad === "por_rollo" ? (
                    <div className="apartado-campo-codigo">
                      <label>Código de clasificación *</label>
                      <input
                        placeholder="Ej. LA50170,27"
                        readOnly={Boolean(item.id && item.metrosConsumidos)}
                        title={item.id && item.metrosConsumidos ? "Esta línea ya tiene salida: el código no se puede cambiar." : undefined}
                        value={item.codigoInterno}
                        onChange={(e) => a.actualizarItemApartado(indice, "codigoInterno", e.target.value.toUpperCase())}
                        onBlur={(e) => a.consultarDisponibilidadItem(indice, e.target.value.toUpperCase())}
                      />
                      {disponibilidadItems[indice]?.sinBodega && (
                        <p className="inventario-error u-solo-arriba-025">
                          Elige primero la bodega para ver el material disponible.
                        </p>
                      )}
                      {disponibilidadItems[indice]?.cargando && (
                        <p className="inventario-carga-ayuda u-solo-arriba-025">
                          Consultando material disponible...
                        </p>
                      )}
                      {disponibilidadItems[indice]?.error && (
                        <p className="inventario-error u-solo-arriba-025">
                          No se pudo consultar el material disponible.
                        </p>
                      )}
                      {disponibilidadItems[indice]?.datos && !avisoOtraBodega(item, indice) && disponibilidadDelCodigo(item, disponibilidadItems[indice].datos)}
                      {excesoPorLinea[indice] && (
                        <p className="inventario-error apartado-aviso-texto">
                          Con esta línea, la cotización pide <strong>{num(excesoPorLinea[indice].pedido)} m</strong> de {excesoPorLinea[indice].codigo},
                          pero entre las dos empresas y todas las bodegas solo hay <strong>{num(excesoPorLinea[indice].hay)} m disponibles</strong>.
                          Faltan {num(excesoPorLinea[indice].pedido - excesoPorLinea[indice].hay)} m: baja la cantidad o quita la línea.
                        </p>
                      )}
                      {avisoOtraBodega(item, indice)}
                      {(a.stockHecho[indice] || []).map((opcion) => {
                        const p = opcion.producto as { id: number; codigo: string; descripcion: string; empresa?: string };
                        const pedidos = Number(String(item.cantidad).replace(",", ".")) || 0;
                        const pieza = item.tipoProducto === "flanche" ? "flanches" : "caballetes";
                        return (
                          <div key={p.id} className="apartado-stock-hecho">
                            <span>
                              Ya hay <strong>{num(opcion.disponible)} {pieza} hechos</strong> de esto en la bodega ({p.codigo}{p.empresa ? ` · ${EMPRESAS[p.empresa] || p.empresa}` : ""}).
                            </span>
                            {opcion.disponible + 0.005 >= pedidos && pedidos > 0 ? (
                              <button type="button" onClick={() => a.usarStockHecho(indice, opcion)}>
                                Sacar los {num(pedidos)} de stock en vez de fabricar
                              </button>
                            ) : pedidos > 0 ? <small>No alcanzan para los {num(pedidos)}.</small> : null}
                          </div>
                        );
                      })}
                    </div>
                  ) : item.modalidad === "rollo_completo" ? (
                    <ElegirRolloCompleto
                      rollos={a.rollosParaApartar[item.bodegaId || a.formulario.bodegaId]}
                      rolloId={item.rolloId} rolloResumen={item.rolloResumen}
                      ocupados={a.formulario.items.filter((_, i) => i !== indice).map((it) => it.rolloId).filter((id): id is number => Boolean(id))}
                      fijo={Boolean(item.id)}
                      sinBodega={!(item.bodegaId || a.formulario.bodegaId)}
                      alElegir={(rollo) => a.seleccionarRolloCompleto(indice, rollo, rollo ? descripcionRolloCompleto(rollo) : "")}
                      alReintentar={() => a.cargarRollosParaApartar(item.bodegaId || a.formulario.bodegaId, true)}
                    />
                  ) : (
                    <div className="apartado-campo-ancho">
                      <label>Producto *</label>
                      {item.productoId ? (
                        <div className="inventario-carga-ayuda apartado-ayuda-cabecera">
                          <span>{item.productoCodigo && <strong>{item.productoCodigo} — </strong>}{item.productoDescripcion}</span>
                          {!(item.id && item.stockDescontado) && (
                            <button type="button" className="inventario-boton-cancelar" onClick={() => a.cambiarModalidadItem(indice, "por_stock")}>
                              Cambiar
                            </button>
                          )}
                        </div>
                      ) : (
                        <>
                          <input
                            placeholder={!(item.bodegaId || a.formulario.bodegaId) ? "Elige primero la bodega de este producto"
                              : !a.formulario.empresa ? "Elige primero la empresa" : "Buscar por código o descripción..."}
                            disabled={!(item.bodegaId || a.formulario.bodegaId) || !a.formulario.empresa}
                            value={item.busquedaProducto}
                            onChange={(e) => a.buscarProductoParaItem(indice, e.target.value)}
                          />
                          {(() => {
                            // El producto no existe: se crea primero en Inventario (no desde la cotización).
                            const texto = item.busquedaProducto.trim();
                            const resultados = a.resultadosBusquedaProducto[indice] as Record<string, unknown>[] | undefined;
                            const yaExiste = resultados?.some((p) => String(p.codigo ?? "").toUpperCase() === texto.toUpperCase());
                            if (texto.length < 2 || !resultados || resultados.length > 0 || yaExiste) return null;
                            return (
                              <p className="inventario-error u-solo-arriba-025">
                                Ese producto no está en el inventario. Créalo primero en Inventario y luego vuelve a la cotización.
                              </p>
                            );
                          })()}
                          {a.resultadosBusquedaProducto[indice]?.length > 0 && (
                            <div className="inventario-tabla-contenedor apartado-resultados">
                              {a.resultadosBusquedaProducto[indice].map((p: Record<string, any>) => {
                                // Sin stock en el sistema: solo se puede escoger el de ESTA bodega
                                // (no se deja guardar: hay que darle entrada primero).
                                const sinStock = (p.disponible_empresa ?? 1) <= 0;
                                const deEstaBodega = p.bodega_id === Number(item.bodegaId || a.formulario.bodegaId);
                                return (
                                <button
                                  type="button"
                                  key={p.id}
                                  className={`inventario-resultado-busqueda apartado-resultado${!sinStock ? "" : deEstaBodega ? " apartado-resultado-sin-stock" : " apartado-resultado-agotado"}`}
                                  disabled={sinStock && !deEstaBodega}
                                  title={sinStock ? (deEstaBodega ? "Sin stock en el sistema: dale entrada primero" : "No hay de este producto sin prometer en toda la empresa") : undefined}
                                  onClick={() => a.seleccionarProductoParaItem(indice, p)}
                                >
                                  <strong>{p.codigo}</strong> — {p.descripcion} · {EMPRESAS[p.empresa] || p.empresa || "sin empresa"} (stock: {p.stock})
                                  {p.disponible_empresa != null && (
                                    <em className={p.disponible_empresa > 0 ? "apartado-resultado-nota" : "apartado-resultado-nota u-rojo"}>
                                      {p.disponible_empresa > 0
                                        ? `Disponible en toda la empresa: ${p.disponible_empresa}`
                                        : deEstaBodega
                                          ? "Sin stock en el sistema: dale entrada primero"
                                          : "Sin stock disponible en la empresa: no se puede apartar"}
                                    </em>
                                  )}
                                  {!deEstaBodega && (
                                    <em className="apartado-resultado-aviso">
                                      Está en {almacen.bodegas.find((b) => b.id === p.bodega_id)?.nombre || "otra bodega"}: se pide con un traslado.
                                    </em>
                                  )}
                                </button>
                                );
                              })}
                            </div>
                          )}
                        </>
                      )}
                      {disponibilidadItems[indice]?.cargando && (
                        <p className="inventario-carga-ayuda u-solo-arriba-025">
                          Consultando disponibilidad...
                        </p>
                      )}
                      {disponibilidadItems[indice]?.error && (
                        <p className="inventario-error u-solo-arriba-025">
                          No se pudo consultar la disponibilidad de ese producto.
                        </p>
                      )}
                      {disponibilidadItems[indice]?.datos && item.modalidad === "por_stock" && (
                        <p className="inventario-carga-ayuda u-solo-arriba-025">
                          Esta bodega tiene <strong>{num(Math.max(disponibilidadItems[indice].datos.cantidadDisponible ?? 0, 0))}{enMetros(item) ? " m" : ""} disponibles</strong>
                          {" "}de este producto (hay {num(disponibilidadItems[indice].datos.stock)}{enMetros(item) ? " m" : ""} y {num(disponibilidadItems[indice].datos.cantidadReservada)}{enMetros(item) ? " m" : ""} ya
                          están reservados para otras cotizaciones).
                          {disponibilidadItems[indice].datos.disponibleEmpresa != null && (
                            <>
                              <br />
                              Sumando todas las bodegas de la empresa hay <strong>{num(disponibilidadItems[indice].datos.disponibleEmpresa)}{enMetros(item) ? " m" : ""}</strong> disponibles
                              {disponibilidadItems[indice].datos.enOtrasBodegas && <> (también en {disponibilidadItems[indice].datos.enOtrasBodegas})</>}.
                            </>
                          )}
                        </p>
                      )}
                      {/* Ya no se aparta lo que el sistema no tiene: la casilla solo queda
                          en líneas viejas que la tenían (se puede quitar, no poner). */}
                      {item.modalidad === "por_stock" && item.productoId && !item.stockDescontado && item.id && item.hayFisicoOriginal && (
                        <label className="apartado-aviso-otra-bodega apartado-otra-bodega-opcion">
                          <input type="checkbox" checked={Boolean(item.hayFisico)}
                            onChange={(e) => a.actualizarItemApartado(indice, "hayFisico", e.target.checked)} />
                          <span>
                            <strong>Sí están en la bodega.</strong> Esta línea se apartó antes sin que el sistema tuviera el
                            producto. Si la desmarcas, ya no se puede volver a marcar.
                          </span>
                        </label>
                      )}
                      {item.modalidad === "por_stock" && item.productoId && !item.stockDescontado && !item.hayFisico
                        && ((item.productoSegunda ?? 0) > 0 || item.deSegunda) && (
                        <label className="apartado-aviso-otra-bodega apartado-otra-bodega-opcion">
                          <input type="checkbox" checked={Boolean(item.deSegunda)}
                            onChange={(e) => a.actualizarItemApartado(indice, "deSegunda", e.target.checked)} />
                          <span><strong>De segunda</strong> (hay {num(item.productoSegunda ?? 0)} de segunda)</span>
                        </label>
                      )}
                      {item.modalidad === "por_stock" && item.productoId && !item.stockDescontado && !item.hayFisico
                        && (disponibilidadItems[indice]?.datos?.cantidadDisponible ?? Infinity) + 0.005 < (Number(item.cantidad) || 1) && (
                        <p className="inventario-error u-solo-arriba-025">
                          Esta bodega solo tiene {num(Math.max(disponibilidadItems[indice]?.datos?.cantidadDisponible ?? 0, 0))} disponibles
                          de este producto: no alcanza. Dale entrada en Inventario o escoge otra bodega.
                        </p>
                      )}
                      {item.modalidad === "por_stock" && !item.hayFisico && avisoOtraBodega(item, indice)}
                    </div>
                  )}

                  {item.modalidad !== "rollo_completo" && (
                    <div>
                      <label>{enMetros(item) ? "Metros *" : "Cantidad *"}</label>
                      <input
                        type="number" min="0" step={enMetros(item) ? "any" : esPorcelanato(item.productoFamilia) ? "0.5" : "1"}
                        value={item.cantidad}
                        onChange={(e) => a.actualizarItemApartado(indice, "cantidad", e.target.value)}
                      />
                      {item.modalidad === "por_stock" && esPorcelanato(item.productoFamilia) && Number(item.cantidad) > 0 && (
                        <small className="apartado-equivalencia">= {textoCajas(Number(item.cantidad), item.productoMetrosPorUnidad)}</small>
                      )}
                      {enMetros(item) && Number(item.cantidad) > 0 && (
                        <small className="apartado-equivalencia">
                          = {num(Math.round((Number(item.cantidad) / 3) * 100) / 100)} {(item.productoFamilia || "").toUpperCase().includes("FLANCHE") ? "flanches" : "caballetes"} de 3 m
                        </small>
                      )}
                    </div>
                  )}
                  {item.modalidad === "por_rollo" && (
                    <div>
                      <label>Medida (m por unidad) *</label>
                      <input
                        type="number" min="0" step="0.01"
                        value={item.medida}
                        onChange={(e) => a.actualizarItemApartado(indice, "medida", e.target.value)}
                      />
                    </div>
                  )}
                  {item.modalidad === "por_rollo" && (
                    <div>
                      <label>Tipo</label>
                      <select
                        aria-label="Tipo de producto de la línea"
                        value={item.tipoProducto}
                        disabled={Boolean(item.metrosConsumidos)}
                        onChange={(e) => a.actualizarItemApartado(indice, "tipoProducto", e.target.value)}
                      >
                        <option value="">Teja / lámina</option>
                        <option value="caballete">Caballete</option>
                        <option value="flanche">Flanche (5 por corte)</option>
                        {(a.formulario.ordenInterna || a.formulario.trasladoA || (a.formulario.maquila && item.tipoProducto === "lamina_lisa")) && <option value="lamina_lisa">{a.formulario.ordenInterna ? "Lámina lisa (para convertir)" : "Lámina lisa"}</option>}
                      </select>
                    </div>
                  )}
                  {item.modalidad === "por_rollo" && tipoConDesarrollo(item) && (
                    <div>
                      <label>Desarrollo *</label>
                      <div className="apartado-desarrollo">
                        {DESARROLLOS[tipoConDesarrollo(item)].opciones.map((d) => (
                          <button key={d} type="button"
                            className={Number(desarrolloEnTexto(item.descripcion)) === Number(d) ? "apartado-desarrollo-activo" : ""}
                            onClick={() => a.actualizarItemApartado(indice, "descripcion", conDesarrollo(item.descripcion, d, tipoConDesarrollo(item)))}>{d}</button>
                        ))}
                        {DESARROLLOS[tipoConDesarrollo(item)].otro && (
                          <input type="number" min="1" step="1" placeholder="Otro" aria-label="Desarrollo"
                            value={desarrolloEnTexto(item.descripcion)}
                            onChange={(e) => a.actualizarItemApartado(indice, "descripcion", conDesarrollo(item.descripcion, e.target.value, tipoConDesarrollo(item)))} />
                        )}
                      </div>
                      {problemaDesarrollo(item) && Number(desarrolloEnTexto(item.descripcion)) > 0 && (
                        <p className="inventario-error u-solo-arriba-025">{problemaDesarrollo(item)}</p>
                      )}
                    </div>
                  )}
                  {(esTejaGuiada(item, a.formulario) || (a.formulario.maquila && item.tipoProducto === "lamina_lisa")) && (
                    <div>
                      <label>Modelo de teja *</label>
                      <select
                        aria-label="Modelo de la teja"
                        value={item.tipoProducto === "lamina_lisa" ? "lamina_lisa" : item.modeloTeja || ""}
                        onChange={(e) => {
                          // En maquila, «Lámina lisa» va en el modelo: la línea pasa a ser de lámina lisa (sin modelo).
                          if (e.target.value === "lamina_lisa") {
                            a.actualizarItemApartado(indice, "tipoProducto", "lamina_lisa");
                            a.actualizarItemApartado(indice, "descripcion",
                              `${item.cantidad || ""} LAMINAS LISAS DE ${String(item.medida || "").replace(".", ",")} MTS`.trim());
                            return;
                          }
                          if (item.tipoProducto === "lamina_lisa") a.actualizarItemApartado(indice, "tipoProducto", "");
                          a.actualizarItemApartado(indice, "modeloTeja", e.target.value);
                        }}
                      >
                        <option value="">Elige…</option>
                        {MODELOS_TEJA_COTIZACION.map((m) => <option key={m} value={m}>{m.charAt(0) + m.slice(1).toLowerCase()}</option>)}
                        {a.formulario.maquila && <option value="lamina_lisa">Lámina lisa</option>}
                      </select>
                    </div>
                  )}
                  {item.modalidad === "por_rollo" && item.tipoProducto === "lamina_lisa" && !a.formulario.ordenInterna && Number(item.cantidad) > 0 && Number(item.medida) > 0 && (
                    <p className="inventario-carga-ayuda u-fila-completa-sin-margen">
                      Se apartan <strong>{metrosDeLinea(Number(item.cantidad), Number(item.medida)).metros} m de lámina</strong>: {item.cantidad} láminas
                      lisas de {item.medida} m. Van lisas, sin convertir.
                    </p>
                  )}
                  {item.modalidad === "por_rollo" && item.tipoProducto === "lamina_lisa" && a.formulario.ordenInterna && (
                    <>
                      <div>
                        <label>Se convierte en</label>
                        <select
                          aria-label="En qué se convierte la lámina lisa"
                          value={item.convertirEn || "caballete"}
                          disabled={Boolean(item.id && item.laminasConvertidas)}
                          onChange={(e) => a.actualizarItemApartado(indice, "convertirEn", e.target.value)}
                        >
                          <option value="caballete">Caballetes (3 por lámina)</option>
                          <option value="flanche">Flanches (5 por lámina)</option>
                          <option value="desarrollo40">Lámina lisa desarrollo 40 (3 tiras por lámina)</option>
                          <option value="lisa">No se convierte (queda lámina lisa)</option>
                        </select>
                      </div>
                      {item.convertirEn !== "lisa" && <div>
                        <label>Bodega que la convierte</label>
                        <select
                          aria-label="Bodega que convierte la lámina lisa"
                          value={item.bodegaConversionId || ""}
                          onChange={(e) => a.actualizarItemApartado(indice, "bodegaConversionId", e.target.value)}
                        >
                          <option value="">La misma que la produce</option>
                          {almacen.bodegas.map((b) => <option key={b.id} value={b.id}>{b.nombre}</option>)}
                        </select>
                      </div>}
                      {Number(item.cantidad) > 0 && Number(item.medida) > 0 && item.convertirEn === "lisa" && (
                        <p className="inventario-carga-ayuda u-fila-completa-sin-margen">
                          Se apartan <strong>{metrosDeLinea(Number(item.cantidad), Number(item.medida)).metros} m de lámina</strong>: quedan {item.cantidad} láminas
                          lisas de {item.medida} m en el inventario, sin convertir.
                        </p>
                      )}
                      {Number(item.cantidad) > 0 && Number(item.medida) > 0 && item.convertirEn !== "lisa" && (
                        <p className="inventario-carga-ayuda u-fila-completa-sin-margen">
                          Se apartan <strong>{metrosDeLinea(Number(item.cantidad), Number(item.medida)).metros} m de lámina</strong>: {item.cantidad} láminas
                          de {item.medida} m = {Number(item.cantidad) * ((item.convertirEn || "caballete") === "flanche" ? 5 : 3)}{" "}
                          {item.convertirEn === "desarrollo40"
                            ? "tiras de lámina lisa desarrollo 40 (cortadas como caballete, sin doblar; después se pueden convertir en caballetes)"
                            : (item.convertirEn || "caballete") === "flanche" ? "flanches" : "caballetes"}.
                        </p>
                      )}
                    </>
                  )}
                  {item.modalidad === "por_rollo" && !item.tipoProducto && esColonial(item.descripcion) && Number(item.cantidad) > 0 && Number(item.medida) > 0 && (
                    <p className="inventario-carga-ayuda u-fila-completa-sin-margen">
                      Teja colonial: se apartan <strong>{String(metrosDeLinea(Number(item.cantidad), Number(item.medida), "", item.descripcion).metros).replace(".", ",")} m de lámina</strong>{" "}
                      ({item.cantidad} × {String(item.medida).replace(".", ",")} m + 6 %). En Siigo va por {String(Math.round(Number(item.cantidad) * Number(item.medida) * 100) / 100).replace(".", ",")} m.
                    </p>
                  )}
                  {item.modalidad === "por_rollo" && item.tipoProducto && item.tipoProducto !== "lamina_lisa" && Number(item.cantidad) > 0 && Number(item.medida) > 0 && (() => {
                    const { metros, cortes, sobrantes } = metrosDeLinea(Number(item.cantidad), Number(item.medida), item.tipoProducto, item.descripcion);
                    return (
                      <p className="inventario-carga-ayuda u-fila-completa-sin-margen">
                        Se apartan <strong>{metros} m de lámina</strong>: {cortes} corte{cortes === 1 ? "" : "s"} de {item.medida} m
                        {sobrantes > 0 && <> · sobra{sobrantes === 1 ? "" : "n"} {sobrantes} {item.tipoProducto}{sobrantes === 1 ? "" : "s"} que queda{sobrantes === 1 ? "" : "n"} como stock</>}.
                      </p>
                    );
                  })()}
                  {item.modalidad === "por_stock" && (
                    <div>
                      <label>Cortar a (m) — opcional</label>
                      <input
                        type="number" min="0" step="0.01"
                        placeholder="Sin corte"
                        value={item.medida}
                        disabled={Boolean(item.id && item.stockDescontado)}
                        onChange={(e) => a.actualizarItemApartado(indice, "medida", e.target.value)}
                      />
                    </div>
                  )}
                  {item.modalidad === "por_stock" && tipoConDesarrollo(item) && (
                    <div>
                      <label>Desarrollo *</label>
                      <div className="apartado-desarrollo">
                        {DESARROLLOS[tipoConDesarrollo(item)].opciones.map((d) => (
                          <button key={d} type="button"
                            className={Number(desarrolloEnTexto(item.descripcion)) === Number(d) ? "apartado-desarrollo-activo" : ""}
                            onClick={() => a.actualizarItemApartado(indice, "descripcion", conDesarrollo(item.descripcion, d, tipoConDesarrollo(item)))}>{d}</button>
                        ))}
                        {DESARROLLOS[tipoConDesarrollo(item)].otro && (
                          <input type="number" min="1" step="1" placeholder="Otro" aria-label="Desarrollo"
                            value={desarrolloEnTexto(item.descripcion)}
                            onChange={(e) => a.actualizarItemApartado(indice, "descripcion", conDesarrollo(item.descripcion, e.target.value, tipoConDesarrollo(item)))} />
                        )}
                      </div>
                      {problemaDesarrollo(item) && Number(desarrolloEnTexto(item.descripcion)) > 0 && (
                        <p className="inventario-error u-solo-arriba-025">{problemaDesarrollo(item)}</p>
                      )}
                    </div>
                  )}
                  {a.siigo.enSiigo && (<>
                    <CamposSiigoLinea
                      indice={indice} item={item} unidad={a.siigo.unidadDe(item)} productos={a.siigo.productos[indice]}
                      puedeIncluirse={item.modalidad === "por_stock"}
                      factor={factorDelValor(a.formulario.tipoCliente, a.siigo.impuestos?.iva)}
                      buscarProducto={a.siigo.buscarProducto} cerrarBusquedaProducto={a.siigo.cerrarBusquedaProducto}
                      actualizar={(campo, valor) => a.actualizarItemApartado(indice, campo, valor)}
                    />
                    {(() => {
                      const r = a.revisionPrecio(indice);
                      return r?.bajo && r.porUnidad != null ? (
                        <p className="siigo-estado siigo-mal">
                          Por debajo de la lista: va en {pesosEnteros(r.porUnidad)} {NOMBRE_UNIDAD_PRECIO[r.unidad] || ""}; la lista es {pesosEnteros(r.minimo ?? 0)}.
                        </p>
                      ) : null;
                    })()}
                  </>)}
                  {esTejaGuiada(item, a.formulario) ? (
                  <div className="u-fila-completa">
                    <label>Detalle</label>
                    <input
                      type="text"
                      placeholder="Ej. CAL 30 AZUL"
                      value={item.detalleTeja || ""}
                      onChange={(e) => a.actualizarItemApartado(indice, "detalleTeja", e.target.value)}
                    />
                    {cantidadEnDetalle(item.detalleTeja || "") && (
                      <p className="inventario-error u-solo-arriba-025">
                        Quita «{cantidadEnDetalle(item.detalleTeja || "")}»: la cantidad y la medida van en sus campos.
                      </p>
                    )}
                    {modeloQueNoCuadra(item.modeloTeja || "", item.codigoInterno) && (
                      <p className="inventario-error u-solo-arriba-025">{modeloQueNoCuadra(item.modeloTeja || "", item.codigoInterno)}</p>
                    )}
                    <p className="apartado-descripcion-armada"><strong>Descripción:</strong> {item.descripcion || "—"}</p>
                    {calibreQueNoCuadra(item.codigoInterno, item.descripcion) && (
                      <p className="inventario-error u-solo-arriba-025">
                        {calibreQueNoCuadra(item.codigoInterno, item.descripcion)}
                      </p>
                    )}
                  </div>
                  ) : item.modalidad === "por_stock" && item.productoId ? (
                  <div className="u-fila-completa">
                    <p className="apartado-descripcion-armada"><strong>Descripción:</strong> {item.descripcion || item.productoDescripcion || item.productoCodigo || "—"}</p>
                  </div>
                  ) : (
                  <div className="u-fila-completa">
                    <label>Descripción{a.siigo.enSiigo && item.modalidad === "por_rollo" ? " *" : ""}</label>
                    {/* Ancha y de dos renglones: las descripciones de las cotizaciones son largas. */}
                    <textarea
                      className="apartado-descripcion-linea"
                      rows={2}
                      placeholder={a.siigo.enSiigo
                        ? (item.modalidad === "por_rollo" ? "Ej. 10 TEJAS DE 5 MTS ARQUITECTONICA CAL 30 (0,27) AZUL"
                          : "Lo que se pidió, como sale en Siigo. Si la dejas vacía se arma sola (ej. 100 TEJAS DE 5 MTS - código)")
                        : "Ej. Teja de 6 metros"}
                      value={item.descripcion}
                      onChange={(e) => a.actualizarItemApartado(indice, "descripcion", e.target.value)}
                    />
                    {item.modalidad === "por_rollo" && calibreQueNoCuadra(item.codigoInterno, item.descripcion) && (
                      <p className="inventario-error u-solo-arriba-025">
                        {calibreQueNoCuadra(item.codigoInterno, item.descripcion)}
                      </p>
                    )}
                  </div>
                  )}
                  </div>
                </div>
                </Fragment>
              ))}
              <button type="button" className="apartado-agregar" onClick={a.agregarItemApartado}>
                + Agregar producto
              </button>

              <h3 className="apartado-form-seccion"><span className="apartado-form-paso">3</span> Observaciones <span className="apartado-form-opcional">(opcional)</span></h3>
              <div className="inventario-form-grid">
                <div className="u-fila-completa">
                  <textarea
                    rows={3}
                    aria-label="Observaciones"
                    placeholder="Ej. el cliente recoge el viernes"
                    value={a.formulario.observaciones}
                    onChange={(e) => a.actualizarCampoApartado("observaciones", e.target.value)}
                  />
                </div>
              </div>

              {ofrecerMaterialEnCamino && (
                <p className="inventario-carga-ayuda u-vertical-075">
                  <strong>Alguna línea no tiene suficiente material en su bodega.</strong>
                </p>
              )}

              {quitaEstaParte && (
                <p className="apartado-error-lista">
                  Quitaste todas las líneas: al guardar se quita la cotización {a.formulario.numeroCotizacion} de{" "}
                  <strong>{a.parteEditada.bodega}</strong>. Sigue activa en <strong>{a.parteEditada.otrasPartes.join(", ")}</strong>.
                </p>
              )}

              {a.siigo.enSiigo && <ImpuestosSiigo formulario={a.formulario} porcentajes={a.siigo.impuestos} actualizar={a.actualizarCampoSiigo} />}
              {a.siigo.enSiigo && <ResumenSiigo formulario={a.formulario} porcentajes={a.siigo.impuestos} />}

              {lineasQueSePasan.length > 0 && (
                <p className="inventario-error">
                  No alcanza el material: revisa la línea {lineasQueSePasan.join(", ")} (baja la cantidad o quítala) para poder guardar.
                </p>
              )}

              <div className="inventario-form-botones apartado-form-pie">
                {/* Junto al botón (la barra queda fija abajo): si no, el motivo quedaba al final del formulario, fuera de la vista. */}
                {a.errorFormularioApartado && <p className="inventario-error apartado-form-pie-error" role="alert">{a.errorFormularioApartado}</p>}
                <div className="apartado-form-resumen">{resumenDelFormulario()}</div>
                <button type="submit" className="inventario-boton" disabled={a.guardandoApartado || lineasQueSePasan.length > 0}>
                  {a.guardandoApartado ? (a.siigo.enSiigo ? "Guardando y pasando a Siigo..." : "Guardando...")
                    : quitaEstaParte ? `Quitar de ${a.parteEditada.bodega}`
                    : a.siigo.enSiigo ? (apartadoEditado?.siigoId ? "Guardar y actualizar en Siigo" : "Guardar y subir a Siigo")
                    : a.editandoId ? "Guardar cambios" : a.formulario.trasladoA ? "Crear traslado" : a.formulario.ordenInterna ? "Crear orden" : "Crear apartado"}
                </button>
                <button type="button" className="inventario-boton-cancelar" onClick={a.cerrarFormularioApartado}>
                  Cancelar
                </button>
              </div>
            </form>
          )}

          {mostrarImportar && (
            <PanelImportarCotizaciones alTerminar={a.cargarApartados} alCerrar={() => setMostrarImportar(false)} />
          )}

          {/* Planta convierte aquí la lámina lisa de las órdenes internas que le tocan (solo sale si hay). */}
          {sesion?.rol === "jefe_planta" && !a.mostrarFormularioApartado && <PanelConvertirLaminaLisa />}

          {esAdminInventario && !a.mostrarFormularioApartado && (
            <PanelAlertasImportacion
              alAbrirVenta={(venta) => { a.abrirVentaRolloCompleto(venta); window.scrollTo({ top: 0, behavior: "smooth" }); }}
              alCambiar={() => { a.cargarApartados(); cargarEsperandoDecision(); }}
            />
          )}

          {!a.mostrarFormularioApartado && (
            <>
              <div className="inventario-pestanas apartados-pestanas">
                {(Object.entries(PESTANAS) as [Pestana, string][]).map(([clave, nombre]) => (
                  <button
                    key={clave}
                    type="button"
                    className={`inventario-pestana-boton ${pestana === clave ? "inventario-pestana-activa" : ""}`}
                    onClick={() => cambiarPestana(clave)}
                  >
                    {nombre}
                  </button>
                ))}
              </div>
              <div className="apartados-filtros">
                <div className="inventario-buscador apartados-buscador">
                  <input
                    type="text"
                    placeholder="Buscar cotización o cliente..."
                    value={filtroTexto}
                    onChange={(e) => setFiltroTexto(e.target.value)}
                  />
                </div>
                <div className={`inventario-buscador apartados-buscador apartados-buscador-codigo${filtroCodigo ? " activo" : ""}`}>
                  <input
                    type="text"
                    placeholder="Filtrar por código (ej. LR30020,27)..."
                    aria-label="Filtrar por código de producto; varios códigos separados por espacio"
                    title="Varios códigos separados por espacio: LR30020,27 LA50170,25"
                    value={filtroCodigo}
                    onChange={(e) => setFiltroCodigo(e.target.value)}
                  />
                </div>
                {pestana === "cotizaciones" && (
                  <select
                    className={`apartados-select ${a.filtroEstado ? `apartados-select-activo estado-${a.filtroEstado}` : ""}`}
                    value={a.filtroEstado} onChange={(e) => a.setFiltroEstado(e.target.value)} aria-label="Estado"
                  >
                    <option value="">Todos los estados</option>
                    {Object.entries(ETIQUETAS_ESTADO).filter(([valor]) => !Object.values(ESTADO_DE_PESTANA).includes(valor) && valor !== "produccion_terminada").map(([valor, etiqueta]) => (
                      <option key={valor} value={valor}>{etiqueta}</option>
                    ))}
                  </select>
                )}
                {veTodasLasBodegas && (
                  <select
                    className={`apartados-select ${filtroBodega ? "apartados-select-activo" : ""}`}
                    value={filtroBodega} onChange={(e) => setFiltroBodega(e.target.value)} aria-label="Bodega"
                  >
                    <option value="">Todas las bodegas</option>
                    {almacen.bodegas.map((b) => <option key={b.id} value={b.id}>{b.nombre}</option>)}
                  </select>
                )}
                <select
                  className={`apartados-select ${filtroEmpresa ? `apartados-select-activo empresa-${filtroEmpresa}` : ""}`}
                  value={filtroEmpresa} onChange={(e) => setFiltroEmpresa(e.target.value)} aria-label="Empresa"
                >
                  <option value="">Todas las empresas</option>
                  {Object.entries(EMPRESAS).map(([sigla, nombre]) => <option key={sigla} value={sigla}>{nombre}</option>)}
                </select>
                {pestana === "cotizaciones" && <label className={`apartados-select apartados-check ${soloPendientesSalida ? "apartados-select-activo" : ""}`}>
                  <input type="checkbox" checked={soloPendientesSalida}
                    onChange={(e) => setSoloPendientesSalida(e.target.checked)} />
                  Solo pendientes de salida
                </label>}
                {hayFiltros && (
                  <button type="button" className="apartados-limpiar" onClick={limpiarFiltros}>Limpiar filtros</button>
                )}
                <button type="button" className="apartados-limpiar" onClick={() => void descargarExcel()} disabled={descargando || a.cargandoApartados}
                  title="Todas las cotizaciones (falta por producir, pendientes por dar salida y entregadas), diciendo en qué pestaña está cada una">
                  {descargando ? "Descargando..." : "Descargar Excel"}
                </button>
              </div>
              {!a.cargandoApartados && (
                <p className="inventario-carga-ayuda u-solo-abajo-050">
                  {pestana === "pendientes_salida"
                    ? `${apartadosFiltrados.length} ${apartadosFiltrados.length === 1 ? "cotización" : "cotizaciones"} por dar salida.`
                    : pestana === "entregadas"
                    ? `${apartadosFiltrados.length} ${apartadosFiltrados.length === 1 ? "cotización entregada" : "cotizaciones entregadas"} al cliente.`
                    : pestana === "canceladas"
                    ? `${apartadosFiltrados.length} ${apartadosFiltrados.length === 1 ? "cotización anulada" : "cotizaciones anuladas"}.`
                    : `Mostrando ${apartadosFiltrados.length} cotizaciones sin entregar`
                      + `${a.filtroEstado ? ` en estado "${ETIQUETAS_ESTADO[a.filtroEstado] || a.filtroEstado}"` : ""}.`}
                </p>
              )}
              {!a.cargandoApartados && codigosBuscados.length > 0 && pestana === "cotizaciones" && (
                <div className="apartados-falta-producir" role="status">
                  {faltaPorProducir.length === 0 ? (
                    <p className="u-sin-margen">Nada de <strong>{filtroCodigo.trim().toUpperCase()}</strong> por producir: todo lo apartado ya se produjo.</p>
                  ) : (
                    <>
                      <p className="u-solo-abajo-040">
                        <strong>Falta por producir de {filtroCodigo.trim().toUpperCase()}:</strong>{" "}
                        {formatoMetros(faltaPorProducir.reduce((suma, g) => suma + g.metros, 0))} m en total
                      </p>
                      <table className="apartados-falta-tabla">
                        <thead><tr><th>Código</th><th>Bodega</th><th className="num">Metros</th><th>Cotizaciones</th></tr></thead>
                        <tbody>
                          {faltaPorProducir.map((g) => (
                            <tr key={`${g.codigo}|${g.bodega}`}>
                              <td><strong>{g.codigo}</strong></td>
                              <td>{g.bodega}</td>
                              <td className="num">{formatoMetros(g.metros)} m{g.rollos ? ` (${g.rollos} rollo${g.rollos === 1 ? "" : "s"} completo${g.rollos === 1 ? "" : "s"})` : ""}</td>
                              <td>{g.cotizaciones.join(", ")}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </>
                  )}
                </div>
              )}

              {a.cargandoApartados ? (
                <p className="inventario-cargando">Cargando apartados...</p>
              ) : (
                <div className="inventario-tabla-contenedor">
                  <table className="inventario-tabla apartados-tabla">
                    <thead>
                      <tr>
                        {veTodasLasBodegas && <th className="ap-col-bodega">Bodega</th>}
                        <th className="ap-col-cotizacion">Cotización</th>
                        <th className="ap-col-empresa">Empresa</th>
                        <th className="ap-col-cliente">Cliente</th>
                        <th className="ap-col-productos">Productos</th>
                        <th className="ap-col-estado">Estado</th>
                        <th className="ap-col-fecha">Creado</th>
                        <th className="ap-col-acciones">Acciones</th>
                      </tr>
                    </thead>
                    <tbody>
                      {apartadosFiltrados.length === 0 ? (
                        <tr>
                          <td colSpan={veTodasLasBodegas ? 8 : 7} className="inventario-vacio">
                            {pestana !== "cotizaciones" && !hayFiltros
                              ? `Todavía no hay cotizaciones ${pestana}.`
                              : a.apartados.length === 0 ? "No hay apartados registrados." : "Ninguna cotización coincide con los filtros."}
                          </td>
                        </tr>
                      ) : (
                        gruposPagina.map((grupo) => {
                          const ap = grupo[0];
                          const variasBodegas = grupo.length > 1;
                          const nombresGrupo = new Set(grupo.flatMap((parte) => [parte.bodegaNombre, `${parte.numeroCotizacion} (${parte.bodegaNombre})`]));
                          // Otras partes que NO están en esta fila (otra pestaña, o "3811-AR").
                          const otrasFuera = [...new Set(grupo.flatMap((parte) => parte.otrasPartes))].filter((o) => !nombresGrupo.has(o));
                          // Editar abre la cotización completa: todas sus partes activas,
                          // también las que un filtro deja fuera de la lista.
                          // Varias bodegas: todas las líneas juntas, como una sola cotización.
                          const parteDeLinea = new Map(grupo.flatMap((parte) => parte.items.map((it) => [it.id, parte] as const)));
                          const unida: ApartadoDeLista = {
                            ...ap,
                            // En el orden guardado de la cotización (sin orden, por id), no parte por parte.
                            items: grupo.flatMap((parte) => parte.items).sort((x, y) => ((x.orden ?? x.id) - (y.orden ?? y.id)) || x.id - y.id),
                            faltantes: grupo.flatMap((parte) => parte.faltantes.map((f) => `${parte.bodegaNombre}: ${f.replace(/^faltan /, "")}`)),
                            stockSeparadoConfirmado: grupo.every((parte) => parte.stockSeparadoConfirmado || !parte.items.some((it) => it.modalidad === "por_stock")),
                          };
                          const estadosIguales = grupo.every((parte) => parte.estado === ap.estado && porDarSalida(parte) === porDarSalida(ap));
                          const partesActivas = a.apartados
                            .filter((otra) => numeroSinEmpresa(otra.numeroCotizacion) === numeroSinEmpresa(ap.numeroCotizacion) && ESTADOS_CANCELABLES.includes(otra.estado))
                            .sort((x, y) => x.id - y.id);
                          return (
                          <Fragment key={ap.id}>
                          <tr className={variasBodegas ? "apartado-fila-varias" : undefined}>
                            {veTodasLasBodegas && (
                              <td className="ap-col-bodega" data-etiqueta={variasBodegas ? "Bodegas" : "Bodega"}>
                                {grupo.map((parte) => parte.bodegaNombre || "—").join(" + ")}
                              </td>
                            )}
                            <td className="ap-col-cotizacion">
                              {ap.numeroCotizacion}
                              {ap.siigoPendiente ? (
                                <span className="siigo-etiqueta siigo-etiqueta-pendiente" title={ap.siigoError}>
                                  {ap.siigoId ? "Siigo sin actualizar" : "Pendiente de Siigo"}
                                </span>
                              ) : ap.trasladoA && ap.siigoNumero ? (
                                <VerCotizacionSiigoTraslado empresa={ap.empresa} numero={ap.siigoNumero} />
                              ) : ap.siigoNumero && (
                                <span className="siigo-etiqueta" title={ap.siigoTotal != null ? `Total en Siigo: ${ap.siigoTotal.toLocaleString("es-CO", { style: "currency", currency: "COP" })}` : undefined}>
                                  Siigo {ap.siigoNumero}
                                </span>
                              )}
                              {ap.ordenInterna && (
                                <span className="apartado-nota-fuerte">Orden interna</span>
                              )}
                              {variasBodegas && (
                                <span className="apartado-nota-suave">Sale de {grupo.length} bodegas</span>
                              )}
                              {otrasFuera.length > 0 && (
                                <span className="apartado-nota-suave" title="Otras partes activas de esta misma cotización">
                                  También en: {otrasFuera.join(", ")}
                                </span>
                              )}
                            </td>
                            <td className="ap-col-empresa" data-etiqueta="Empresa">{EMPRESAS[ap.empresa] || ap.empresa || "—"}</td>
                            <td className="ap-col-cliente">{ap.cliente || "—"}</td>
                            <td className="ap-col-productos apartado-col-productos">
                              {variasBodegas ? lineasDeParte(unida, parteDeLinea) : lineasDeParte(ap)}
                            </td>
                            <td className="ap-col-estado">
                              {!variasBodegas || estadosIguales
                                ? estadoDeParte(ap)
                                : grupo.map((parte) => (
                                  <div key={parte.id} className="apartado-estado-bodega">
                                    <span>{parte.bodegaNombre}</span>
                                    {estadoDeParte(parte)}
                                  </div>
                                ))}
                            </td>
                            <td className="ap-col-fecha u-sin-partir" data-etiqueta="Creado">{formatearFechaColombia(ap.fechaCreacion, false)}</td>
                            <td className="inventario-acciones ap-col-acciones">
                              {/* Ya aprobada o enviada a producción (cualquiera de sus partes) solo la corrige Admin Inventario. */}
                              {a.puedeEditarApartados && !ap.trasladoA && partesActivas.length > 0 && (esAdminInventario
                                || (partesActivas.every((parte) => parte.estado === "apartado") && !grupo.some((parte) => parte.aprobadaPor))) && (
                                <button onClick={() => abrirEdicion(partesActivas)}>Editar</button>
                              )}
                              {/* La jefe de bodega: sus órdenes internas, mientras no se envíen a producción. */}
                              {!a.puedeEditarApartados && esMiOrdenInterna(ap) && ap.estado === "apartado" && (
                                <button onClick={() => abrirEdicion([ap])}>Editar</button>
                              )}
                                              {ap.trasladoA && ap.estado !== "cancelado"
                                && (esAdminInventario || (sesion.rol === "administrativo" && (ap.bodegaId === sesion.bodegaId || ap.creadoPor === sesion.correo))) && (
                                <button title="La cotización que se hizo directo en Siigo para este traslado" onClick={() => setSiigoTraslado(ap)}>
                                  {ap.siigoNumero ? "Cambiar cotización Siigo" : "Conectar con Siigo"}
                                </button>
                              )}
                              {/* Traslado a San Gil: mientras no se haya enviado a producción ni tenga salida. */}
                              {ap.trasladoA && ap.estado === "apartado"
                                && (esAdminInventario || (sesion.rol === "administrativo" && (ap.bodegaId === sesion.bodegaId || ap.creadoPor === sesion.correo))) && (
                                // Admin Inventario, o la encargada que lo creó, lo abre completo: todas
                                // las partes que siguen apartadas (la encargada, las que creó ella o las de su bodega).
                                <button onClick={() => abrirEdicion(esAdminInventario || ap.creadoPor === sesion.correo
                                  // (En la pantalla de una bodega, lo de otras bodegas va en partesDeOtrasBodegas.)
                                  ? [ap, ...[...a.apartados, ...a.partesDeOtrasBodegas].filter((otra) => otra.id !== ap.id && otra.trasladoA
                                      && otra.numeroCotizacion === ap.numeroCotizacion && otra.estado === "apartado"
                                      && (esAdminInventario || otra.creadoPor === sesion.correo || otra.bodegaId === sesion.bodegaId))]
                                  : [ap])}>Editar</button>
                              )}
                              {puedeImprimir && grupo.some((parte) => parte.items.length > 0) && (
                                <button onClick={() => imprimir(veTodasLasBodegas ? grupo : [ap])}
                                  title={veTodasLasBodegas ? "Hoja sin precios: solo la descripción de cada línea" : `Hoja sin precios: solo lo que sale de ${ap.bodegaNombre}`}>
                                  Imprimir
                                </button>
                              )}
                              {accionesAprobacion(ap)}
                              {/* La bodega solo actúa sobre su parte (la primera del grupo). */}
                              {variasBodegas && veTodasLasBodegas ? accionesDeCotizacion(grupo) : accionesDeParte(ap)}
                            </td>
                          </tr>
                          {lineasExpandidas.has(ap.id) && (variasBodegas ? unida : ap).items.length > LINEAS_VISIBLES && (
                            <tr className="apartado-fila-detalle">
                              <td colSpan={veTodasLasBodegas ? 8 : 7}>
                                {variasBodegas ? detalleDeLineas(unida, parteDeLinea) : detalleDeLineas(ap)}
                              </td>
                            </tr>
                          )}
                          </Fragment>
                          );
                        })
                      )}
                    </tbody>
                  </table>
                </div>
              )}
              {!a.cargandoApartados && (
                <Paginacion paginacion={paginacionApartados} alCambiarPagina={cambiarPagina} etiqueta="cotizaciones" />
              )}
            </>
          )}
        </div>
      </div>
      {salidaAbierta !== null && a.apartados.some((ap) => ap.id === salidaAbierta) && (
        <PanelRegistrarSalida
          apartado={a.apartados.find((ap) => ap.id === salidaAbierta)!}
          alTerminar={() => { setSalidaAbierta(null); a.cargarApartados(); }}
          alCerrar={cerrarSalida}
        />
      )}
      {separarAbierta !== null && a.apartados.some((ap) => ap.id === separarAbierta) && (
        <PanelSepararCotizacion
          apartado={a.apartados.find((ap) => ap.id === separarAbierta)!}
          alTerminar={(numeroNueva) => {
            setSepararAbierta(null);
            setMensajeInformativo(`Listo: las líneas que el cliente no se lleva quedaron en la cotización ${numeroNueva}.`);
            a.cargarApartados();
          }}
          alCerrar={cerrarSeparar}
        />
      )}
      {unirAbierta !== null && a.apartados.some((ap) => ap.id === unirAbierta) && (() => {
        const destino = a.apartados.find((ap) => ap.id === unirAbierta)!;
        return (
          <PanelUnirCotizacion
            apartado={destino}
            candidatas={candidatasParaUnir(destino)}
            alTerminar={(numeroUnida) => {
              setUnirAbierta(null);
              setMensajeInformativo(`Listo: la cotización ${numeroUnida} quedó unida a la ${destino.numeroCotizacion} (y quedó anulada con una nota).`);
              a.cargarApartados();
            }}
            alCerrar={cerrarUnir}
          />
        );
      })()}
      {mensajeInformativo && (
        <ModalConfirmacion
          mensaje={mensajeInformativo}
          textoConfirmar="Entendido"
          onConfirmar={() => setMensajeInformativo("")}
        />
      )}
      {siigoTraslado && (
        <ModalConectarSiigoTraslado traslado={siigoTraslado} alCerrar={() => setSiigoTraslado(null)}
          alGuardar={async (numero) => {
            const error = await a.conectarSiigoTraslado(siigoTraslado.id, numero);
            if (!error) setSiigoTraslado(null);
            return error;
          }} />
      )}
      {conversionAbierta && (
        <ModalDefinirConversion
          orden={conversionAbierta} bodegaOrden={conversionAbierta.bodegaId} bodegas={almacen.bodegas}
          lineas={conversionAbierta.items.filter((it) => it.tipoProducto === "lamina_lisa")}
          alCerrar={() => setConversionAbierta(null)}
          alGuardar={async () => {
            setConversionAbierta(null);
            await a.cargarApartados();
            setMensajeInformativo("Listo: la lámina lisa ya dice en qué se convierte. Si la convierte otra bodega, mándale las láminas con un traslado.");
          }}
        />
      )}
      {copiandoNit && (
        <div className="rollos-modal-fondo" onClick={() => !guardandoCopia && setCopiandoNit(null)}>
          <div className="rollos-modal" role="dialog" aria-modal="true" aria-labelledby="copiar-nit-titulo" onClick={(e) => e.stopPropagation()}>
            <h3 id="copiar-nit-titulo">Copiar la {copiandoNit.numeroCotizacion}</h3>
            <p className="rollos-texto-ayuda">
              Se crea en Siigo una cotización igual (mismas líneas, precios e impuestos), con el mismo NIT u otro; Siigo le da su número.
              La <strong>{copiandoNit.numeroCotizacion}</strong> queda <strong>anulada</strong> aquí y su material pasa a la nueva.
              Después anula la {copiandoNit.siigoNumero || copiandoNit.numeroCotizacion} en Siigo.
            </p>
            <label>
              NIT o cédula *
              <input value={nitNuevo} inputMode="numeric" maxLength={20} placeholder="Ej. 901497262" autoFocus
                onChange={(e) => setNitNuevo(e.target.value)} />
            </label>
            <label>
              Nombre del cliente
              <input value={clienteNuevo} maxLength={150} onChange={(e) => setClienteNuevo(e.target.value)} />
            </label>
            {errorCopia && <p className="rollos-error" role="alert">{errorCopia}</p>}
            <div className="rollos-modal-acciones">
              <button type="button" className="rollos-boton-secundario" disabled={guardandoCopia} onClick={() => setCopiandoNit(null)}>Cancelar</button>
              <button type="button" className="rollos-boton-primario" disabled={guardandoCopia || !nitNuevo.trim()} onClick={confirmarCopiaConNit}>
                {guardandoCopia ? "Creando en Siigo..." : "Crear la nueva en Siigo"}
              </button>
            </div>
          </div>
        </div>
      )}
      {enviandoParte && (
        <div className="rollos-modal-fondo" onClick={() => setEnviandoParte(null)}>
          <div className="rollos-modal" role="dialog" aria-modal="true" aria-labelledby="enviar-parte-titulo" onClick={(e) => e.stopPropagation()}>
            <h3 id="enviar-parte-titulo">Enviar la cotización {enviandoParte.numeroCotizacion} a otra bodega</h3>
            <p className="rollos-texto-ayuda">
              Se produjo en <strong>{enviandoParte.bodegaNombre}</strong>. Queda <strong>en camino</strong> hasta que la otra bodega la
              reciba; esa bodega es la que le da la <strong>Salida</strong> al cliente. Al enviar se imprime la hoja de despacho para firmar.
            </p>
            <label>
              ¿A qué bodega va? *
              <select value={destinoEnvio} onChange={(e) => setDestinoEnvio(e.target.value)}>
                <option value="">Escoge la bodega</option>
                {almacen.bodegas.filter((b) => b.id !== enviandoParte.bodegaId).map((b) => <option key={b.id} value={b.id}>{b.nombre}</option>)}
              </select>
            </label>
            <label>
              ¿Quién lo lleva? (opcional)
              <input value={transportaEnvio} maxLength={150} placeholder="Ej. Carlos · camión ABC-123" onChange={(e) => setTransportaEnvio(e.target.value)} />
            </label>
            {errorEnvio && <p className="rollos-error" role="alert">{errorEnvio}</p>}
            <div className="rollos-modal-acciones">
              <button type="button" className="rollos-boton-secundario" onClick={() => setEnviandoParte(null)}>Cancelar</button>
              <button type="button" className="rollos-boton-primario" disabled={guardandoEnvio || !destinoEnvio} onClick={confirmarEnvio}>
                {guardandoEnvio ? "Enviando..." : "Enviar e imprimir despacho"}
              </button>
            </div>
          </div>
        </div>
      )}
      {confirmacion && (
        <ModalConfirmacion
          titulo={confirmacion.titulo}
          mensaje={confirmacion.mensaje}
          textoCancelar="No, volver"
          textoConfirmar={confirmacion.textoConfirmar}
          onCancelar={() => setConfirmacion(null)}
          onConfirmar={() => {
            // Se cierra antes de ejecutar: un segundo clic ya no encuentra el
            // botón, así que la acción no se manda dos veces.
            const { ejecutar } = confirmacion;
            setConfirmacion(null);
            ejecutar();
          }}
        />
      )}
    </div>
  );
}

export default ApartadosPage;
