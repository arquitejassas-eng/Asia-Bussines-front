import { useState } from "react";
import { formatearFechaColombia } from "../Utils/fechas";
import { EMPRESAS } from "../Utils/empresas";
import type { TrasladoRollo } from "./AvisosTrasladosRollos";

const numero = new Intl.NumberFormat("es-CO", { maximumFractionDigits: 2 });

// Etiqueta corta del paso (el detalle va en la línea de la ruta).
const PASO: Record<TrasladoRollo["estado"], string> = {
  pendiente: "Falta aceptarlo",
  aceptada: "Por despachar",
  despachada: "En camino",
};

function IconoTraslado() {
  return (
    <svg className="traslados-icono" viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false">
      <path d="M4 8h13l-3.5-3.5M20 16H7l3.5 3.5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

// El color de la tarjeta agrupada: el paso más atrasado de sus pedidos.
function pasoDelGrupo(grupo: TrasladoRollo[]): TrasladoRollo["estado"] {
  return (["pendiente", "aceptada", "despachada"] as const).find((paso) => grupo.some((t) => t.estado === paso)) ?? "despachada";
}

/** Aviso de Inventario total: lo que una bodega le pidió a otra (rollos y
 * productos) y todavía no llega, con cuánto y para qué. Tocar un rollo
 * filtra el resumen por su código. */
export default function PanelTrasladosRollos({ traslados, verCodigo }: {
  traslados: TrasladoRollo[]; verCodigo: (codigo: string) => void;
}) {
  const [abierto, setAbierto] = useState(true);
  if (traslados.length === 0) return null;
  const cuantos = (estado: TrasladoRollo["estado"]) => traslados.filter((t) => t.estado === estado).length;
  const resumen = (["pendiente", "aceptada", "despachada"] as const)
    .filter((estado) => cuantos(estado) > 0)
    .map((estado) => ({ estado, texto: `${cuantos(estado)} ${PASO[estado].toLowerCase()}` }));

  // Los pedidos del mismo producto (misma empresa y ruta) van en una sola
  // tarjeta con el total; los rollos, uno por uno (cada rollo es único).
  const grupos: TrasladoRollo[][] = [];
  const grupoDe = new Map<string, TrasladoRollo[]>();
  for (const t of traslados) {
    if (t.rolloId != null) { grupos.push([t]); continue; }
    const clave = [t.codigo, t.empresa, t.desde, t.hacia].join("|");
    const grupo = grupoDe.get(clave);
    if (grupo) grupo.push(t);
    else { const nuevo = [t]; grupoDe.set(clave, nuevo); grupos.push(nuevo); }
  }

  return (
    <section className="traslados" aria-labelledby="traslados-titulo">
      <header className="traslados-cabeza">
        <div className="traslados-cabeza-texto">
          <h2 id="traslados-titulo" className="traslados-titulo">
            <IconoTraslado />
            Pedidos entre bodegas
            <span className="traslados-cuenta" role="status" aria-label={`${traslados.length} pedidos en traslado`}>{traslados.length}</span>
          </h2>
          <ul className="traslados-resumen" aria-label="Por paso">
            {resumen.map((r) => <li key={r.estado} className={`traslados-paso paso-${r.estado}`}>{r.texto}</li>)}
          </ul>
        </div>
        <button type="button" className="traslados-alternar" aria-expanded={abierto} aria-controls="traslados-lista"
          onClick={() => setAbierto((a) => !a)}>
          {abierto ? "Ocultar" : "Ver pedidos"}
        </button>
      </header>

      {abierto && (
        <>
          <ul id="traslados-lista" className="traslados-lista">
            {grupos.map((g) => g.length === 1 ? (
              <li key={g[0].id}>
                <button type="button" className={`traslados-item paso-${g[0].estado}`}
                  onClick={() => { if (g[0].rolloId != null) verCodigo(g[0].codigo); }}
                  aria-label={`${g[0].rolloId != null ? "Rollo" : "Producto"} ${g[0].referencia}, ${PASO[g[0].estado]}, de ${g[0].desde} a ${g[0].hacia}`}>
                  <span className="traslados-item-ref">{g[0].referencia}</span>
                  <span className={`traslados-paso paso-${g[0].estado}`}>{PASO[g[0].estado]}</span>
                  <span className="traslados-ruta">
                    {g[0].desde} <span aria-hidden="true">→</span> <strong>{g[0].hacia}</strong>
                  </span>
                  <span className="traslados-datos">
                    {g[0].rolloId != null ? <span>{g[0].codigo}</span> : g[0].descripcion && <span>{g[0].descripcion}</span>}
                    <span>{EMPRESAS[g[0].empresa] || g[0].empresa || "Sin empresa"}</span>
                    <strong>{g[0].rolloId != null ? `${numero.format(g[0].metros)} m` : `${numero.format(g[0].cantidad)} und`}</strong>
                    {g[0].kilos != null && <span>{numero.format(g[0].kilos)} kg</span>}
                    {g[0].tipo === "prestamo" && <span>Préstamo</span>}
                    {g[0].cotizacion && <span>Cotización {g[0].cotizacion}</span>}
                  </span>
                  {g[0].motivo && <span className="traslados-motivo">{g[0].motivo}</span>}
                  <span className="traslados-fecha">Pedido {g[0].fecha ? formatearFechaColombia(g[0].fecha) : ""}</span>
                </button>
              </li>
            ) : (
              <li key={g.map((t) => t.id).join("-")}>
                <div className={`traslados-item traslados-grupo paso-${pasoDelGrupo(g)}`}>
                  <span className="traslados-item-ref">{g[0].referencia}</span>
                  <span className={`traslados-paso paso-${pasoDelGrupo(g)}`}>{PASO[pasoDelGrupo(g)]}</span>
                  <span className="traslados-ruta">
                    {g[0].desde} <span aria-hidden="true">→</span> <strong>{g[0].hacia}</strong>
                  </span>
                  <span className="traslados-datos">
                    {g[0].descripcion && <span>{g[0].descripcion}</span>}
                    <span>{EMPRESAS[g[0].empresa] || g[0].empresa || "Sin empresa"}</span>
                    <strong>{numero.format(g.reduce((suma, t) => suma + t.cantidad, 0))} und</strong>
                    <span>{g.length} pedidos</span>
                  </span>
                  <ul className="traslados-pedidos">
                    {g.map((t) => (
                      <li key={t.id}>
                        <strong>{numero.format(t.cantidad)} und</strong>
                        <span className={`traslados-paso paso-${t.estado}`}>{PASO[t.estado]}</span>
                        {t.tipo === "prestamo" && <span>Préstamo</span>}
                        {t.cotizacion && <span>Cotización {t.cotizacion}</span>}
                        {t.motivo && <em>{t.motivo}</em>}
                        <span className="traslados-pedidos-fecha">Pedido {t.fecha ? formatearFechaColombia(t.fecha) : ""}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
