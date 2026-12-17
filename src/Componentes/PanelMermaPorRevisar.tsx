import { useState } from "react";
import { api, ErrorApi } from "./Api";
import { nombreEmpresa } from "../Utils/empresas";
import { formatearFechaColombia } from "../Utils/fechas";
import { kilosDelRollo } from "../Utils/kilos";
import type { RolloPorRevisar } from "./AvisosMerma";

const metros = (n: number) => `${n.toLocaleString("es-CO", { maximumFractionDigits: 2 })} m`;

/** Alerta de la página Merma: rollos que terminaron con más de 25 m de merma.
 * Salen de aquí cuando Admin Inventario los marca como revisados. */
export default function PanelMermaPorRevisar({ rollos, nombreBodega, abrirHistorial, alCambiar }: {
  rollos: RolloPorRevisar[]; nombreBodega: (id: number | null) => string;
  abrirHistorial: (rollo: RolloPorRevisar) => void; alCambiar: () => Promise<unknown>;
}) {
  // El rollo abierto y qué se le va a hacer: solo revisarlo, o devolverle la merma porque todavía sirve.
  const [abierto, setAbierto] = useState<{ id: number; accion: "revisar" | "devolver" } | null>(null);
  const [nota, setNota] = useState("");
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState("");

  if (rollos.length === 0) return null;

  function abrir(rollo: RolloPorRevisar, accion: "revisar" | "devolver") {
    setAbierto({ id: rollo.id, accion }); setNota(""); setError("");
  }

  async function guardar(evento: { preventDefault: () => void }, rollo: RolloPorRevisar) {
    evento.preventDefault();
    setGuardando(true); setError("");
    try {
      await api.post(`/rollos/${rollo.id}/${abierto?.accion === "devolver" ? "devolver-merma" : "merma-revisada"}`, { nota });
      setAbierto(null);
      await alCambiar();
    } catch (err) {
      setError(err instanceof ErrorApi ? err.message : "No se pudo guardar la revisión.");
    } finally {
      setGuardando(false);
    }
  }

  return (
    <section className="merma-alerta" aria-label="Rollos por revisar">
      <h2>⚠ {rollos.length} rollo{rollos.length === 1 ? "" : "s"} por revisar: más de 25 m de merma</h2>
      <ul>
        {rollos.map((r) => {
          const kilos = kilosDelRollo(r.pesoNeto);
          return (
            <li key={r.id}>
              <div className="merma-alerta-datos">
                <p>
                  <strong>{r.identificadorRollo}</strong> · {r.codigoInterno} · {nombreBodega(r.bodegaId)} · {nombreEmpresa(r.empresa)}
                  {kilos != null && ` · ${kilos.toLocaleString("es-CO")} kg`}
                </p>
                <p>
                  <strong className="merma-alerta-metros">{metros(r.mermaMetros || 0)} de merma</strong>
                  {r.metrosProveedor > 0 && ` de ${metros(r.metrosProveedor)} que traía`}
                </p>
                <p className="merma-alerta-detalle">
                  {r.fechaMerma && formatearFechaColombia(r.fechaMerma)}{r.terminadoPor && ` · Lo terminó ${r.terminadoPor}`}
                </p>
                {r.observacionMerma && <p className="merma-alerta-detalle">«{r.observacionMerma}»</p>}
              </div>
              {abierto?.id === r.id ? (
                <form className="merma-alerta-acciones" onSubmit={(e) => guardar(e, r)}>
                  <input type="text" autoFocus maxLength={255} aria-label="Qué pasó con el rollo" placeholder="¿Qué pasó? (opcional)"
                    value={nota} onChange={(e) => setNota(e.target.value)} />
                  <button type="submit" className="inventario-boton" disabled={guardando}>{guardando ? "Guardando…" : abierto.accion === "devolver" ? `Devolver ${metros(r.mermaMetros || 0)} al rollo` : "Guardar"}</button>
                  <button type="button" className="rollos-boton-secundario" disabled={guardando} onClick={() => setAbierto(null)}>Cancelar</button>
                  {error && <p className="inventario-error">{error}</p>}
                </form>
              ) : (
                <div className="merma-alerta-acciones">
                  <button type="button" className="rollos-boton-secundario" onClick={() => abrirHistorial(r)}>Ver historial</button>
                  <button type="button" className="rollos-boton-secundario" disabled={guardando} onClick={() => abrir(r, "devolver")}>Todavía sirve</button>
                  <button type="button" className="inventario-boton" disabled={guardando} onClick={() => abrir(r, "revisar")}>Marcar revisado</button>
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
