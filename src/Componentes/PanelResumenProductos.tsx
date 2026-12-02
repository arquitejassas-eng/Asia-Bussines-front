import { useState } from "react";
import CeldaApartado from "./CeldaApartado";
import { FAMILIA_TEJA, normalizarFamilia, type GrupoFamilia } from "../Utils/agrupacionProductos";
import { calibrePantalla, longitudDesdeCodigo } from "../Utils/teja";
import type { ProductoResumen } from "./AdminInventario";
import { DetalleEmpresaCelda, TotalesEmpresaTarjeta } from "./CantidadesPorEmpresa";
import { NOMBRE_CORTO_EMPRESA, siglasEnOrden } from "../Utils/empresas";

type Bodega = { id: number; nombre: string };

/** Resumen de productos de toda la empresa en tarjetas, agrupados igual que
 * el inventario de cada bodega (PanelProductosInventario: por familia, las
 * tejas por modelo, caballetes/flanches por medida). Al abrir una tarjeta se
 * ve cada código con lo que hay en cada bodega y el total de la empresa. */
export default function PanelResumenProductos({ grupos, bodegas, unidadPorFamilia, busqueda, alGuardarNota }: {
  grupos: GrupoFamilia<ProductoResumen>[]; bodegas: Bodega[];
  unidadPorFamilia?: Record<string, string>; busqueda: string;
  // Solo Admin Inventario: nota de un código en una bodega (ej. "2 dañadas").
  alGuardarNota?: (bodegaId: number, codigo: string, nota: string) => Promise<void>;
}) {
  const [abiertos, setAbiertos] = useState<Record<string, boolean>>({});
  const [editandoNota, setEditandoNota] = useState<{ bodegaId: number; codigo: string; texto: string } | null>(null);
  const [guardandoNota, setGuardandoNota] = useState(false);
  const [errorNota, setErrorNota] = useState("");

  async function guardarNota() {
    if (!editandoNota || !alGuardarNota) return;
    setGuardandoNota(true);
    setErrorNota("");
    try {
      await alGuardarNota(editandoNota.bodegaId, editandoNota.codigo, editandoNota.texto);
      setEditandoNota(null);
    } catch (err) {
      setErrorNota(err instanceof Error ? err.message : "No se pudo guardar la nota.");
    } finally {
      setGuardandoNota(false);
    }
  }

  if (grupos.length === 0) {
    return (
      <section className="inventario-tarjeta">
        <p className="inventario-vacio">{busqueda ? "Sin resultados para tu búsqueda." : "Sin datos."}</p>
      </section>
    );
  }

  return (
    <>
      {grupos.map((grupo) => {
        // Abierta sola si es la única (ej. al buscar un código).
        const abierto = abiertos[grupo.clave] ?? grupos.length === 1;
        const esTeja = normalizarFamilia(grupo.familia) === FAMILIA_TEJA;
        const esConversion = grupo.tipoGrupo === "conversion";
        const unidad = unidadPorFamilia?.[grupo.familia] || "";
        const total = Math.round(grupo.productos.reduce((s, p) => s + (Number(p.total) || 0), 0) * 100) / 100;
        const porBodega = (id: number) =>
          Math.round(grupo.productos.reduce((s, p) => s + (Number(p.porBodega[id]) || 0), 0) * 100) / 100;
        // Una columna por empresa que tenga algo en esta tarjeta.
        const siglas = siglasEnOrden(grupo.productos.flatMap((p) => Object.keys(p.porEmpresa)));
        const totalesEmpresa = Object.fromEntries(siglas.map((sigla) => [sigla,
          Math.round(grupo.productos.reduce((s, p) => s + (p.porEmpresa[sigla]?.fisico || 0), 0) * 100) / 100]));
        return (
          <section key={grupo.clave} className="inventario-tarjeta resumen-productos-grupo">
            <button className="inventario-grupo-header" onClick={() => setAbiertos((a) => ({ ...a, [grupo.clave]: !abierto }))}>
              <div className="inventario-grupo-info">
                <span className="inventario-grupo-familia">
                  {grupo.familia}
                  {esTeja && (grupo.referenciaGrupo ? ` ${grupo.referenciaGrupo}` : " (sin modelo)")}
                  {esConversion && (grupo.descripcion || grupo.calibre) && (
                    <span style={{ fontWeight: 400 }}>{" — "}{[grupo.descripcion, grupo.calibre].filter(Boolean).join(" ")}</span>
                  )}
                </span>
                <span className="resumen-productos-bodegas">
                  {bodegas.filter((b) => porBodega(b.id)).map((b) => `${b.nombre} ${porBodega(b.id)}`).join(" · ") || "Sin existencias"}
                </span>
              </div>
              {grupo.longitud != null && (
                <div className="inventario-grupo-cantidad">
                  <span className="numero">{grupo.longitud} {esConversion ? "m²/caja" : "m"}</span>
                  <span>medida</span>
                </div>
              )}
              <div className="inventario-grupo-cantidad">
                <span className="numero">{grupo.productos.length}</span>
                <span>código{grupo.productos.length === 1 ? "" : "s"}</span>
              </div>
              <TotalesEmpresaTarjeta totales={totalesEmpresa} />
              <div className="inventario-grupo-cantidad">
                <span className="numero">{total}</span>
                <span>{esConversion ? "cajas" : unidad || "total empresa"}</span>
              </div>
              <span className="inventario-grupo-flecha">{abierto ? "▲" : "▼"}</span>
            </button>

            {abierto && (
              <div className="inventario-tabla-contenedor inventario-tabla-fija">
                <table className="inventario-tabla resumen-productos-tabla">
                  <thead>
                    <tr>
                      <th>Código</th>
                      {esTeja && <th>Modelo</th>}
                      <th>Descripción</th>
                      <th>Calibre</th>
                      {esTeja && <th>Longitud</th>}
                      <th>Unidad</th>
                      {bodegas.map((b) => <th key={b.id}>{b.nombre}</th>)}
                      {siglas.map((sigla) => <th key={sigla}>{NOMBRE_CORTO_EMPRESA[sigla] ?? sigla}</th>)}
                      <th>Total empresa</th>
                    </tr>
                  </thead>
                  <tbody>
                    {grupo.productos.map((f) => (
                      <tr key={f.codigo}>
                        <td className="resumen-productos-codigo">{f.codigo}</td>
                        {esTeja && <td data-etiqueta="Modelo">{f.referencia || "—"}</td>}
                        <td data-etiqueta="Descripción">{f.descripcion || "—"}</td>
                        <td data-etiqueta="Calibre">{calibrePantalla(f.calibre) || "—"}</td>
                        {esTeja && (
                          <td data-etiqueta="Longitud">
                            {f.metrosPorUnidad != null ? `${f.metrosPorUnidad} m` : longitudDesdeCodigo(f.codigo) != null ? `${longitudDesdeCodigo(f.codigo)} m` : "—"}
                          </td>
                        )}
                        <td data-etiqueta="Unidad">{unidadPorFamilia?.[f.familia] || "—"}</td>
                        {bodegas.map((b) => (
                          <td key={b.id} data-etiqueta={b.nombre}>
                            {f.porBodega[b.id] ?? 0}
                            <DetalleEmpresaCelda porEmpresa={f.porBodegaEmpresa[b.id]} />
                            <CeldaApartado reservado={f.reservadoPorBodega[b.id]} libre={f.librePorBodega[b.id]} unidad="" />
                            {editandoNota?.bodegaId === b.id && editandoNota.codigo === f.codigo ? (
                              <form className="resumen-nota-form" onSubmit={(e) => { e.preventDefault(); guardarNota(); }}>
                                <input autoFocus maxLength={255} value={editandoNota.texto} disabled={guardandoNota}
                                  placeholder="Nota" aria-label={`Nota de ${f.codigo} en ${b.nombre}`}
                                  onChange={(e) => setEditandoNota({ ...editandoNota, texto: e.target.value })}
                                  onKeyDown={(e) => { if (e.key === "Escape") setEditandoNota(null); }} />
                                <button type="submit" disabled={guardandoNota}>Guardar</button>
                                <button type="button" disabled={guardandoNota} onClick={() => setEditandoNota(null)}>Cancelar</button>
                                {errorNota && <span className="resumen-nota-error">{errorNota}</span>}
                              </form>
                            ) : (
                              <>
                                {f.notaPorBodega[b.id] && <span className="resumen-nota">{f.notaPorBodega[b.id]}</span>}
                                {alGuardarNota && (
                                  <button type="button" className="resumen-nota-boton"
                                    title={f.notaPorBodega[b.id] ? "Cambiar nota" : "Agregar nota"}
                                    aria-label={`${f.notaPorBodega[b.id] ? "Cambiar" : "Agregar"} nota de ${f.codigo} en ${b.nombre}`}
                                    onClick={() => { setErrorNota(""); setEditandoNota({ bodegaId: b.id, codigo: f.codigo, texto: f.notaPorBodega[b.id] || "" }); }}>
                                    ✎
                                  </button>
                                )}
                              </>
                            )}
                          </td>
                        ))}
                        {siglas.map((sigla) => {
                          const m = f.porEmpresa[sigla];
                          return (
                            <td key={sigla} data-etiqueta={NOMBRE_CORTO_EMPRESA[sigla] ?? sigla}>
                              {m ? (
                                <>
                                  <strong style={{ color: m.fisico < 0 ? "#b3261e" : undefined }}>{m.fisico}</strong>
                                  <CeldaApartado reservado={m.reservado} libre={m.libre} unidad="" />
                                </>
                              ) : "—"}
                            </td>
                          );
                        })}
                        <td data-etiqueta="Total empresa">
                          <strong>{f.total}</strong>
                          <CeldaApartado reservado={f.reservadoTotal} libre={f.libreTotal} unidad="" />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        );
      })}
    </>
  );
}
