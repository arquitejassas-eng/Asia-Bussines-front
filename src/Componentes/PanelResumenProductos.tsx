import { useState } from "react";
import CeldaApartado from "./CeldaApartado";
import NotaEditable from "./NotaEditable";
import { FAMILIA_TEJA, normalizarFamilia, type GrupoFamilia } from "../Utils/agrupacionProductos";
import { calibrePantalla, longitudDesdeCodigo } from "../Utils/teja";
import type { ProductoResumen } from "./AdminInventario";
import type { ProductoParaPedir } from "./ModalPedirProducto";
import { DetalleEmpresaCelda, TotalesEmpresaTarjeta } from "./CantidadesPorEmpresa";
import { NOMBRE_CORTO_EMPRESA, siglasEnOrden } from "../Utils/empresas";

type Bodega = { id: number; nombre: string };

// Porcelanato: m² que hay (cajas × m² por caja).
const metrosCuadrados = (cantidad: number, m2PorCaja: number | null) =>
  m2PorCaja ? Math.round(cantidad * m2PorCaja * 100) / 100 : 0;
const m2 = (n: number) => `${n.toLocaleString("es-CO", { maximumFractionDigits: 2 })} m²`;

/** Resumen de productos de toda la empresa en tarjetas, agrupados igual que
 * el inventario de cada bodega (PanelProductosInventario: por familia, las
 * tejas por modelo, caballetes/flanches por medida). Al abrir una tarjeta se
 * ve cada código con lo que hay en cada bodega y el total de la empresa. */
export default function PanelResumenProductos({ grupos, bodegas, unidadPorFamilia, busqueda, alGuardarNota, alPedir }: {
  grupos: GrupoFamilia<ProductoResumen>[]; bodegas: Bodega[];
  unidadPorFamilia?: Record<string, string>; busqueda: string;
  // Solo Admin Inventario: nota de un código en una bodega (ej. "2 dañadas").
  alGuardarNota?: (bodegaId: number, codigo: string, nota: string) => Promise<void>;
  // Admin Inventario: pedir este producto de esa bodega para otra.
  alPedir?: (producto: ProductoParaPedir) => void;
}) {
  const [abiertos, setAbiertos] = useState<Record<string, boolean>>({});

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
        // Saldo de porcelanato guardado por tableta (0,72 m² por unidad).
        const porTableta = esConversion && grupo.longitud != null && grupo.longitud < 1;
        const unidad = unidadPorFamilia?.[grupo.familia] || "";
        const total = Math.round(grupo.productos.reduce((s, p) => s + (Number(p.total) || 0), 0) * 100) / 100;
        const totalM2 = esConversion
          ? Math.round(grupo.productos.reduce((s, p) => s + metrosCuadrados(Number(p.total) || 0, p.metrosPorUnidad), 0) * 100) / 100 : 0;
        const porBodega = (id: number) =>
          Math.round(grupo.productos.reduce((s, p) => s + (Number(p.porBodega[id]) || 0), 0) * 100) / 100;
        // Una columna por empresa que tenga algo en esta tarjeta.
        const siglas = siglasEnOrden(grupo.productos.flatMap((p) => Object.keys(p.porEmpresa)));
        const totalSegunda = Math.round(grupo.productos.reduce((s, p) => s + (Number(p.segundaTotal) || 0), 0) * 100) / 100;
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
                    <span className="u-letra-normal">{" — "}{[grupo.descripcion, grupo.calibre].filter(Boolean).join(" ")}</span>
                  )}
                </span>
                <span className="resumen-productos-bodegas">
                  {bodegas.filter((b) => porBodega(b.id)).map((b) => `${b.nombre} ${porBodega(b.id)}`).join(" · ") || "Sin existencias"}
                </span>
              </div>
              {grupo.longitud != null && (
                <div className="inventario-grupo-cantidad">
                  <span className="numero">{grupo.longitud} {porTableta ? "m²/tableta" : esConversion ? "m²/caja" : "m"}</span>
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
                <span>{porTableta ? "tabletas" : esConversion ? "cajas" : unidad || "total empresa"}</span>
              </div>
              {totalSegunda > 0 && (
                <div className="inventario-grupo-cantidad resumen-productos-segunda">
                  <span className="numero">{totalSegunda}</span>
                  <span>de segunda</span>
                </div>
              )}
              {esConversion && (
                <div className="inventario-grupo-cantidad">
                  <span className="numero">{m2(totalM2)}</span>
                  <span>total</span>
                </div>
              )}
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
                            {(f.segundaPorBodega[b.id] ?? 0) > 0 && <small className="inventario-de-segunda">{f.segundaPorBodega[b.id]} de segunda</small>}
                            {f.enCaminoPorBodega[b.id] && <small className="inventario-en-camino">+{f.enCaminoPorBodega[b.id]} (en camino)</small>}
                            <DetalleEmpresaCelda porEmpresa={f.porBodegaEmpresa[b.id]} />
                            <CeldaApartado reservado={f.reservadoPorBodega[b.id]} libre={f.librePorBodega[b.id]} unidad="" />
                            <NotaEditable nota={f.notaPorBodega[b.id] || ""} etiqueta={`${f.codigo} en ${b.nombre}`}
                              alGuardar={alGuardarNota && ((nota) => alGuardarNota(b.id, f.codigo, nota))} />
                            {alPedir && (f.porBodega[b.id] ?? 0) > 0 && (
                              <button type="button" className="resumen-productos-pedir"
                                aria-label={`Pedir ${f.codigo} de ${b.nombre} para otra bodega`}
                                onClick={() => alPedir({ codigo: f.codigo, descripcion: f.descripcion, bodegaId: b.id,
                                  porEmpresa: f.porBodegaEmpresa[b.id] || { "": Number(f.porBodega[b.id]) || 0 } })}>
                                Pedir
                              </button>
                            )}
                          </td>
                        ))}
                        {siglas.map((sigla) => {
                          const m = f.porEmpresa[sigla];
                          return (
                            <td key={sigla} data-etiqueta={NOMBRE_CORTO_EMPRESA[sigla] ?? sigla}>
                              {m ? (
                                <>
                                  <strong className={m.fisico < 0 ? "u-rojo" : undefined}>{m.fisico}</strong>
                                  <CeldaApartado reservado={m.reservado} libre={m.libre} unidad="" />
                                </>
                              ) : "—"}
                            </td>
                          );
                        })}
                        <td data-etiqueta="Total empresa">
                          <strong>{f.total}</strong>
                          {f.segundaTotal > 0 && <small className="inventario-de-segunda">{f.segundaTotal} de segunda</small>}
                          {esConversion && f.metrosPorUnidad != null && (
                            <span className="resumen-productos-m2">{m2(metrosCuadrados(Number(f.total) || 0, f.metrosPorUnidad))}</span>
                          )}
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
