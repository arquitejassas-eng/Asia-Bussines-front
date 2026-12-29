import ESTILOS from "../Style/ImprimirCotizacion.css?raw";
import { cerrarImpresion, ventanaParaImprimirEnLaPagina } from "./imprimirTraslados";
// Hoja para imprimir una cotización SIN precios: encabezado (número, empresa,
// cliente, fecha, vendedor, bodega) y la descripción de cada línea. Se abre en
// una ventana aparte y se manda a imprimir.

export type LineaParaImprimir = { descripcion: string; detalle?: string; cantidad?: string };
export type CotizacionParaImprimir = {
  numero: string; empresa: string; cliente: string; fecha: string; vendedor: string; bodegas: string;
  lineas: LineaParaImprimir[]; kilos: number; lineasSinPeso: number;
  // Traslado a una bodega sin inventario (San Gil): la hoja va con el camión,
  // dice para dónde va y lleva firmas de quien despacha, el conductor y quien recibe.
  trasladoA?: string;
  // Traslado: la cotización hecha directo en Siigo para ese material.
  cotizacionSiigo?: string;
  // Sigla de la empresa ("AR" / "ABG"): escoge el sello de entrega que va al final.
  empresaSigla?: string;
};

// El sello de entrega de cada empresa, como el de caucho: quien recibe lo llena y firma.
// Asia: el ícono sacado del sello de caucho y el nombre en letra (la foto lo dejaba borroso).
const SELLOS: Record<string, { nombre: string; campos: string[]; logo?: string; icono?: string }> = {
  AR: { nombre: "Arqui Tejas", logo: "/logo-arquitejas.jpg", campos: ["Fecha", "Hora", "Cédula", "Celular", "Nombre", "Placa"] },
  ABG: { nombre: "Asia Business Group S.A.S.", icono: "/logo-asia-icono.png", campos: ["Fecha", "Hora", "Cédula", "Celular", "Nombre", "Placa"] },
};

// El sello lleva los logos de las dos empresas, sea cual sea la cotización.
const LOGOS_DOS_EMPRESAS = [
  `<img src="${window.location.origin}${SELLOS.AR.logo}" alt="Arqui Tejas">`,
  `<span class="sello-marca"><img src="${window.location.origin}${SELLOS.ABG.icono}" alt=""><span>ASIA<br>BUSINESS<br>GROUP S.A.S.</span></span>`,
].join("");

function selloDeEntrega(sigla: string | undefined): string {
  const sello = SELLOS[sigla || ""];
  if (!sello) return "";
  const campos = sello.campos.map((c) => `<div class="campo"><span>${c.toUpperCase()}:</span><i></i></div>`).join("");
  return `<div class="sello">
  <div class="sello-empresa">${LOGOS_DOS_EMPRESAS}</div>
  ${campos}
  <div class="sello-pie">
    <div class="sello-check"><b></b><span>SE ENTREGA COMPLETO<br>Y EN BUEN ESTADO</span></div>
    <div class="sello-firma">FIRMA</div>
  </div>
</div>`;
}

const escapar = (texto: string) =>
  texto.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

/** Se abre al hacer clic (si se abre después de esperar al servidor, el
 * navegador la bloquea como ventana emergente) y luego se llena. */
/** Dónde se arma la hoja para imprimir: un marco invisible dentro de la
 * misma página (ver imprimirTraslados.ventanaParaImprimirEnLaPagina). Antes
 * era otra ventana que podía quedar detrás y congelar la app mientras
 * esperaba la impresión. */
export function abrirVentanaImpresion() {
  return ventanaParaImprimirEnLaPagina();
}

export function imprimirCotizacion(ventana: Window, c: CotizacionParaImprimir) {
  ventana.document.open();
  const kilos = c.kilos > 0
    ? `<p class="kilos">Total kilos: <strong>${c.kilos.toLocaleString("es-CO", { maximumFractionDigits: 2 })} kg</strong>`
      + (c.lineasSinPeso ? ` <span>(sin contar ${c.lineasSinPeso} línea${c.lineasSinPeso === 1 ? "" : "s"} de lámina sin peso)</span>` : "") + "</p>"
    : "";
  const filas = c.lineas.map((l, i) => `
    <tr><td class="num">${i + 1}</td><td>${escapar(l.descripcion)}${l.detalle ? `<div class="detalle">${escapar(l.detalle)}</div>` : ""}</td><td class="cantidad">${escapar(l.cantidad || "")}</td></tr>`).join("");
  const dato = (etiqueta: string, valor: string) => valor ? `<div><span>${etiqueta}:</span> ${escapar(valor)}</div>` : "";
  const tipo = c.trasladoA ? "Traslado" : "Cotización";
  const datos = c.trasladoA
    ? `${dato("Sale de", c.bodegas)}${dato("Va para", c.trasladoA)}${c.cotizacionSiigo ? dato("Cotización Siigo", c.cotizacionSiigo) : ""}${dato("Fecha", c.fecha)}${dato("Creado por", c.vendedor)}`
    : `${dato("Cliente", c.cliente)}${dato("Fecha", c.fecha)}${dato("Vendedor", c.vendedor)}${dato(c.bodegas.includes("+") ? "Bodegas" : "Bodega", c.bodegas)}`;
  const firmas = c.trasladoA
    ? `<div class="firmas"><div>Despachó</div><div>Conductor / placa</div><div>Recibió en ${escapar(c.trasladoA)}</div></div>` : "";
  ventana.document.write(`<!doctype html><html lang="es"><head><meta charset="utf-8">
<title>${tipo} ${escapar(c.numero)}</title>
<style>${ESTILOS}</style></head><body>
<header><h1>${escapar(c.empresa)}</h1><div class="numero">${tipo} ${escapar(c.numero)}</div></header>
<div class="datos">
  ${datos}
</div>
<table><thead><tr><th class="num">#</th><th>Descripción</th><th class="cantidad">Cantidad</th></tr></thead><tbody>${filas}</tbody></table>
${kilos}
${firmas}
${c.trasladoA ? "" : selloDeEntrega(c.empresaSigla)}
</body></html>`);
  ventana.document.close();
  ventana.focus();
  // Espera a que se dibuje antes de abrir el cuadro de impresión (una sola vez).
  let impreso = false;
  const imprimir = () => {
    if (impreso || ventana.closed) return;
    impreso = true;
    ventana.print();
    // Dentro de la página: el marco se quita cuando se cierra el cuadro de impresión.
    if (ventana.frameElement) setTimeout(() => cerrarImpresion(ventana), 1000);
  };
  ventana.onload = imprimir;
  // Si hay logo, espera a que cargue (hasta 3 s) para que salga en el papel.
  const inicio = Date.now();
  const cuandoCarguenImagenes = () => {
    const pendientes = Array.from(ventana.document.images).some((img) => !img.complete);
    if (pendientes && Date.now() - inicio < 3000) setTimeout(cuandoCarguenImagenes, 150);
    else imprimir();
  };
  setTimeout(cuandoCarguenImagenes, 400);
}
