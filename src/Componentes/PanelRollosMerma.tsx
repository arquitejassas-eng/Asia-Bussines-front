import { useState } from "react";
import { claseColorMaterial } from "../Utils/colorRollo";
import { nombreEmpresa } from "../Utils/empresas";
import { formatearCalibre } from "../Utils/calibre";
import { formatearFechaColombia } from "../Utils/fechas";
import { kilosDelRollo } from "../Utils/kilos";
import { consumidosSinMerma, kilosMermaFormulado, kilosMermaSticker, mermaFormulado, redondearMetros, type GrupoMerma, type RolloMerma } from "./Merma";

const metros = (n: number) => `${redondearMetros(n).toLocaleString("es-CO")} m`;

/** Rollos finalizados agrupados por código, mismas tarjetas que Rollos
 * almacenados (PanelAgrupacionRollos), pero con la merma y los metros de más
 * en vez de los metros disponibles. En celular cada rollo es una tarjeta. */
export default function PanelRollosMerma({ grupos, nombreBodega, abrirHistorial }: {
  grupos: GrupoMerma[]; nombreBodega: (id: number | null) => string; abrirHistorial: (rollo: RolloMerma) => void;
}) {
  const [abiertos, setAbiertos] = useState<Record<string, boolean>>({});

  if (grupos.length === 0) {
    return <section className="rollos-tarjeta"><p className="rollos-vacio">No hay rollos finalizados que coincidan.</p></section>;
  }

  return (
    <>
      {grupos.map((grupo) => {
        const abierto = !!abiertos[grupo.codigoInterno];
        const color = claseColorMaterial(grupo.colorMaterial);
        return (
          <section key={grupo.codigoInterno} className={`rollos-tarjeta rollos-grupo merma-grupo rollos-color-${color}`}>
            <button className="rollos-grupo-header"
              onClick={() => setAbiertos((a) => ({ ...a, [grupo.codigoInterno]: !a[grupo.codigoInterno] }))}>
              <div className="rollos-grupo-info">
                <span className="rollos-grupo-codigo">{grupo.codigoInterno}</span>
                <span className="rollos-grupo-detalle">
                  <span className={`rollos-color-etiqueta color-${color}`}>
                    <span className="rollos-color-muestra" aria-hidden="true" />{grupo.colorMaterial || "Sin color"}
                  </span>
                  <span>Calibre {formatearCalibre(grupo.calibre)}</span>
                </span>
              </div>
              <div className="rollos-grupo-cantidad">
                <span className="numero">{grupo.rollos.length}</span><span>rollo{grupo.rollos.length === 1 ? "" : "s"}</span>
              </div>
              <div className="rollos-grupo-cantidad">
                <span className="numero">{redondearMetros(grupo.merma).toLocaleString("es-CO")}</span><span>m de merma</span>
              </div>
              {grupo.sobrante > 0 && (
                <div className="rollos-grupo-cantidad">
                  <span className="numero">{redondearMetros(grupo.sobrante).toLocaleString("es-CO")}</span><span>m de más</span>
                </div>
              )}
              <span className="rollos-grupo-flecha">{abierto ? "▲" : "▼"}</span>
            </button>

            {abierto && (
              <div className="inventario-tabla-contenedor">
                <table className="rollos-tabla merma-tabla">
                  <thead>
                    <tr>
                      <th>Referencia</th><th>Bodega</th><th>Empresa</th><th>Kilos</th>
                      <th>Metros formulados</th><th>Merma formulado</th><th>Kilos merma formulado</th>
                      <th>Metros sticker</th><th>Consumidos</th><th>Merma sticker</th><th>Kilos merma sticker</th><th>Metros de más</th><th>Ingreso</th><th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {grupo.rollos.map((r) => {
                      const kilos = kilosDelRollo(r.pesoNeto);
                      return (
                        <tr key={r.id}>
                          <td className="merma-ref">{r.identificadorRollo}</td>
                          <td data-etiqueta="Bodega">{nombreBodega(r.bodegaId)}</td>
                          <td data-etiqueta="Empresa">{nombreEmpresa(r.empresa)}</td>
                          <td data-etiqueta="Kilos">{kilos != null ? `${kilos.toLocaleString("es-CO")} kg` : "—"}</td>
                          <td data-etiqueta="Metros formulados">{r.metrosPorPeso != null ? `${Math.round(r.metrosPorPeso).toLocaleString("es-CO")} m` : "—"}</td>
                          <td data-etiqueta="Merma formulado">{mermaFormulado(r) != null ? metros(mermaFormulado(r)!) : "—"}</td>
                          <td data-etiqueta="Kilos merma formulado">{kilosMermaFormulado(r) != null ? `${kilosMermaFormulado(r)!.toLocaleString("es-CO")} kg` : "—"}</td>
                          <td data-etiqueta="Metros sticker">{r.metrosProveedor ?? "—"}</td>
                          <td data-etiqueta="Consumidos">{consumidosSinMerma(r).toLocaleString("es-CO")}</td>
                          <td data-etiqueta="Merma sticker">
                            <strong>{r.mermaMetros ? metros(r.mermaMetros) : "—"}</strong>
                            {r.mermaRevision && <small className="merma-revisada">✓ {r.mermaRevision}</small>}
                          </td>
                          <td data-etiqueta="Kilos merma sticker">{kilosMermaSticker(r) != null ? `${kilosMermaSticker(r)!.toLocaleString("es-CO")} kg` : "—"}</td>
                          <td data-etiqueta="Metros de más">{r.sobranteMetros ? metros(r.sobranteMetros) : "—"}</td>
                          <td data-etiqueta="Ingreso">{formatearFechaColombia(r.fechaIngreso, false)}</td>
                          <td>
                            <button type="button" className="rollos-boton-secundario" onClick={() => abrirHistorial(r)}>
                              Ver historial
                            </button>
                          </td>
                        </tr>
                      );
                    })}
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
