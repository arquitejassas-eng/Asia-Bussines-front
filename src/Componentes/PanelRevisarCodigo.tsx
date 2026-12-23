import { Fragment, useState } from "react";
import "../Style/Inventario.css";
import { api, ErrorApi } from "./Api";
import { formatearFechaColombia } from "../Utils/fechas";
import { NOMBRE_CORTO_EMPRESA } from "../Utils/empresas";

type FilaRevision = {
  id: number; fecha: string; tipo: string; motivo: string; cotizacion: string; empresa: string; bodega: string;
  cantidad: number; efecto: number; saldos: Record<string, number>; usuario: string; observaciones: string; alertas: string[];
  es_ajuste: boolean; confirmacion: "" | "si" | "no"; confirmado_por: string; fecha_confirmado: string | null;
};
type Revision = {
  codigo: string; descripcion: string; bodega: string; todas: boolean; empresas: string[];
  stock_hoy: Record<string, number>; inicial: Record<string, number>; movimientos: FilaRevision[];
};

const numero = new Intl.NumberFormat("es-CO", { maximumFractionDigits: 2 });
const TODAS = "todas";
const empresaCorta = (sigla: string) => NOMBRE_CORTO_EMPRESA[sigla] ?? sigla;

const MOTIVOS: Record<string, string> = {
  apartado_stock: "Salida cotización", cancelacion_apartado: "Anulación de cotización", solicitud: "Traslado",
  ajuste: "Ajuste", ajuste_inventario: "Ajuste de inventario", correccion_empresa: "Corrección de empresa",
  produccion_excedente: "Producción a stock", venta: "Venta", merma: "Merma", uso_interno: "Uso interno",
  produccion: "Uso en producción", compra_proveedor: "Compra a proveedor", devolucion: "Devolución",
  codigo_asignado: "Código asignado", traslado_sin_inventario: "Traslado a San Gil", tumbilo: "Tumbilo de rollo terminado",
  recepcion_proveedor: "Llegó del proveedor", intercambio_externo: "Salida externa", envio_admin_inventario: "Envío de Admin Inventario",
  conversion_lamina_lisa: "Conversión de lámina lisa", devolucion_prestamo: "Devolución de préstamo", devolucion_a_bodega: "Devolución a la bodega",
  correccion_referencia: "Corrección de referencia", ajuste_metros: "Ajuste de metros", conteo_fisico: "Conteo físico", prestamo: "Préstamo",
  merma_devuelta: "Merma que todavía servía",
};
/** Qué pasó, en una frase: «Salió con la cotización 4489», «Asia le compró a Arquitejas (cot. 4489)». */
function quePaso(f: FilaRevision, empresas: string[]) {
  const cot = f.cotizacion ? ` ${f.cotizacion}` : "";
  const enCot = f.cotizacion ? ` (cot. ${f.cotizacion})` : "";
  switch (f.motivo) {
    case "solicitud": return /despachado/i.test(f.observaciones) ? "Salió en un traslado" : "Llegó en un traslado";
    case "apartado_stock": return f.efecto < 0 ? `Salió con la cotización${cot}` : `Volvió de la cotización${cot}`;
    case "cancelacion_apartado": return `Volvió: anularon la cotización${cot}`;
    case "produccion_excedente": return `Sobró de la producción${enCot}`;
    case "compra_otra_empresa": {
      const otra = empresas.find((e) => e && e !== f.empresa);
      return f.efecto > 0
        ? `${empresaCorta(f.empresa)} le compró a ${otra ? empresaCorta(otra) : "la otra empresa"}${enCot}`
        : `${empresaCorta(f.empresa)} le vendió a ${otra ? empresaCorta(otra) : "la otra empresa"}${enCot}`;
    }
  }
  return (MOTIVOS[f.motivo] || f.motivo.replace(/_/g, " ") || f.tipo) + enCot;
}

/** Admin Inventario: historial de un código en una bodega con el saldo de cada
 * empresa, lo que parece error y la diferencia contra el conteo físico. */
export default function PanelRevisarCodigo({ bodegas }: { bodegas: { id: number; nombre: string }[] }) {
  const [codigo, setCodigo] = useState("");
  const [bodegaId, setBodegaId] = useState("");
  const [revision, setRevision] = useState<Revision | null>(null);
  const [conteo, setConteo] = useState<Record<string, string>>({});
  const [soloAvisos, setSoloAvisos] = useState(false);
  const [error, setError] = useState("");
  const [cargando, setCargando] = useState(false);
  // «¿Fuiste tú?» de los ajustes: cuál se está respondiendo, cuál se reabrió con «Cambiar».
  const [respondiendo, setRespondiendo] = useState<number | null>(null);
  const [cambiando, setCambiando] = useState<number | null>(null);

  async function cargar(conservar: boolean) {
    const texto = encodeURIComponent((revision?.codigo && conservar ? revision.codigo : codigo).trim());
    const datos = await api.get(`/admin-inventario/revisar-codigo?codigo=${texto}${bodegaId === TODAS ? "" : `&bodega_id=${bodegaId}`}`);
    setRevision(datos as Revision);
    if (!conservar) { setConteo({}); setSoloAvisos(false); }
  }

  async function responder(f: FilaRevision, respuesta: "si" | "no") {
    setRespondiendo(f.id); setError("");
    try {
      await api.post(`/admin-inventario/movimientos/${f.id}/fuiste-tu`, { respuesta });
      await cargar(true);
      setCambiando(null);
    } catch (e) {
      setError(e instanceof ErrorApi || e instanceof Error ? e.message : "No se pudo guardar la respuesta.");
    } finally {
      setRespondiendo(null);
    }
  }

  async function revisar(evento: { preventDefault: () => void }) {
    evento.preventDefault();
    if (!codigo.trim() || !bodegaId) { setError("Escribe el código y elige la bodega."); return; }
    setCargando(true); setError("");
    try {
      await cargar(false);
    } catch (e) {
      setRevision(null);
      setError(e instanceof ErrorApi || e instanceof Error ? e.message : "No se pudo revisar el código.");
    } finally {
      setCargando(false);
    }
  }

  const r = revision;
  const variasEmpresas = r ? r.empresas.length > 1 : false;
  const columnas = r ? 7 + r.empresas.length + (variasEmpresas ? 1 : 0) + (r.todas ? 1 : 0) : 0;
  const sumar = (saldos: Record<string, number>) => r ? r.empresas.reduce((s, e) => s + (saldos[e] || 0), 0) : 0;
  const avisos = r ? r.movimientos.filter((f) => f.alertas.length).length : 0;
  const filas = r ? r.movimientos.filter((f) => f.efecto !== 0 && (!soloAvisos || f.alertas.length)) : [];
  const totalHoy = r ? r.empresas.reduce((s, e) => s + (r.stock_hoy[e] || 0), 0) : 0;
  const conteoTotal = r && Object.values(conteo).some((v) => v.trim() !== "")
    ? r.empresas.reduce((s, e) => s + (Number((conteo[e] || "").replace(",", ".")) || 0), 0) : null;

  return (
    <section className="revisar-codigo">
      <div className="seccion-cabecera"><div><h2>Revisar código</h2></div></div>
      <form className="revisar-codigo-form" onSubmit={revisar} noValidate>
        <input value={codigo} onChange={(e) => setCodigo(e.target.value.toUpperCase())} placeholder="Código (ej. FVA6T)"
          aria-label="Código" autoComplete="off" spellCheck={false} />
        <select value={bodegaId} onChange={(e) => setBodegaId(e.target.value)} aria-label="Bodega">
          <option value="">Bodega</option>
          <option value={TODAS}>Todas</option>
          {bodegas.map((b) => <option key={b.id} value={b.id}>{b.nombre}</option>)}
        </select>
        <button type="submit" className="inventario-boton" disabled={cargando}>{cargando ? "Revisando..." : "Revisar"}</button>
      </form>
      {error && <p className="sincodigo-error" role="alert">{error}</p>}

      {r && (
        <>
          <p className="revisar-codigo-titulo"><strong>{r.codigo}</strong> {r.descripcion} · {r.bodega}</p>
          <div className="inventario-tabla-contenedor">
            <table className="inventario-tabla revisar-codigo-resumen">
              <thead>
                <tr><th>Empresa</th><th>Antes del primer movimiento</th><th>Hoy en la app</th><th>Conteo físico</th><th>Diferencia</th></tr>
              </thead>
              <tbody>
                {r.empresas.map((e) => {
                  const fisico = (conteo[e] || "").trim();
                  const dif = fisico === "" ? null : (Number(fisico.replace(",", ".")) || 0) - (r.stock_hoy[e] || 0);
                  return (
                    <tr key={e || "sin"}>
                      <td>{empresaCorta(e)}</td>
                      <td className={(r.inicial[e] || 0) < 0 ? "revisar-codigo-mal" : ""}>{numero.format(r.inicial[e] || 0)}</td>
                      <td>{numero.format(r.stock_hoy[e] || 0)}</td>
                      <td><input className="revisar-codigo-conteo" inputMode="decimal" value={conteo[e] || ""} aria-label={`Conteo físico ${empresaCorta(e)}`}
                        onChange={(ev) => setConteo((c) => ({ ...c, [e]: ev.target.value }))} /></td>
                      <td className={dif ? "revisar-codigo-mal" : ""}>
                        {dif === null ? "" : dif === 0 ? "Cuadra" : dif < 0 ? `Sobran ${numero.format(-dif)} en la app` : `Faltan ${numero.format(dif)} en la app`}
                      </td>
                    </tr>
                  );
                })}
                <tr className="revisar-codigo-total">
                  <td>Total</td>
                  <td>{numero.format(r.empresas.reduce((s, e) => s + (r.inicial[e] || 0), 0))}</td>
                  <td>{numero.format(totalHoy)}</td>
                  <td>{conteoTotal === null ? "" : numero.format(conteoTotal)}</td>
                  <td className={conteoTotal !== null && conteoTotal !== totalHoy ? "revisar-codigo-mal" : ""}>
                    {conteoTotal === null ? "" : conteoTotal === totalHoy ? "Cuadra"
                      : conteoTotal < totalHoy ? `Sobran ${numero.format(totalHoy - conteoTotal)} en la app` : `Faltan ${numero.format(conteoTotal - totalHoy)} en la app`}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <div className="revisar-codigo-barra">
            <span className={avisos ? "revisar-codigo-mal" : ""}>{avisos === 0 ? "Sin avisos" : `${avisos} ${avisos === 1 ? "aviso" : "avisos"}`}</span>
            {avisos > 0 && (
              <label><input type="checkbox" checked={soloAvisos} onChange={(e) => setSoloAvisos(e.target.checked)} /> Solo los que tienen aviso</label>
            )}
          </div>
          <div className="inventario-tabla-contenedor">
            <table className="inventario-tabla revisar-codigo-tabla">
              <thead>
                <tr>
                  <th>Fecha</th><th>Qué pasó</th>{r.todas && <th>Bodega</th>}<th>Empresa</th>
                  <th className="revisar-codigo-num">Entró</th><th className="revisar-codigo-num">Salió</th>
                  {r.empresas.map((e) => <th key={e || "sin"} className="revisar-codigo-num">Quedó {empresaCorta(e)}</th>)}
                  {variasEmpresas && <th className="revisar-codigo-num">Quedó total</th>}
                  <th>Quién</th><th>Observaciones</th>
                </tr>
              </thead>
              <tbody>
                {!soloAvisos && (
                  <tr className="revisar-codigo-inicial">
                    <td></td><td>Saldo inicial</td>{r.todas && <td></td>}<td></td><td></td><td></td>
                    {r.empresas.map((e) => (
                      <td key={e || "sin"} className={`revisar-codigo-num${(r.inicial[e] || 0) < 0 ? " revisar-codigo-mal" : ""}`}>{numero.format(r.inicial[e] || 0)}</td>
                    ))}
                    {variasEmpresas && <td className="revisar-codigo-num">{numero.format(sumar(r.inicial))}</td>}
                    <td></td><td></td>
                  </tr>
                )}
                {filas.map((f) => (
                  <Fragment key={f.id}>
                    <tr className={f.alertas.length ? "revisar-codigo-fila-aviso" : ""}>
                      <td>{formatearFechaColombia(f.fecha)}</td>
                      <td>{quePaso(f, r.empresas)}</td>
                      {r.todas && <td>{f.bodega}</td>}
                      <td>{empresaCorta(f.empresa)}</td>
                      <td className="revisar-codigo-num revisar-codigo-mas">{f.efecto > 0 ? numero.format(f.efecto) : ""}</td>
                      <td className="revisar-codigo-num revisar-codigo-menos">{f.efecto < 0 ? numero.format(-f.efecto) : ""}</td>
                      {r.empresas.map((e) => (
                        <td key={e || "sin"} className={["revisar-codigo-num",
                          e === f.empresa ? "revisar-codigo-cambio" : "revisar-codigo-quieto",
                          (f.saldos[e] || 0) < 0 ? "revisar-codigo-mal" : ""].join(" ")}>{numero.format(f.saldos[e] || 0)}</td>
                      ))}
                      {variasEmpresas && <td className="revisar-codigo-num">{numero.format(sumar(f.saldos))}</td>}
                      <td>{f.usuario}</td>
                      <td className="revisar-codigo-obs">{f.observaciones}</td>
                    </tr>
                    {(f.alertas.length > 0 || f.confirmacion) && (() => {
                      const preguntar = f.es_ajuste && (!f.confirmacion || cambiando === f.id);
                      const quien = f.confirmacion ? ` · respondió ${f.confirmado_por}${f.fecha_confirmado ? ` el ${formatearFechaColombia(f.fecha_confirmado, false)}` : ""}` : "";
                      return (
                        <tr className={f.alertas.length ? "revisar-codigo-fila-aviso" : "revisar-codigo-fila-ok"}>
                          <td colSpan={columnas} className={f.alertas.length ? "revisar-codigo-aviso" : "revisar-codigo-ok"}>
                            {f.alertas.length > 0 ? `⚠ ${f.alertas.join(" · ")}` : "✓ Sí fue Admin Inventario"}{quien}
                            {preguntar ? (
                              <span className="revisar-codigo-fuiste">
                                <strong>¿Fuiste tú?</strong>
                                <button type="button" className="revisar-codigo-si" disabled={respondiendo === f.id} onClick={() => responder(f, "si")}>Sí</button>
                                <button type="button" className="revisar-codigo-no" disabled={respondiendo === f.id} onClick={() => responder(f, "no")}>No</button>
                              </span>
                            ) : f.es_ajuste && (
                              <button type="button" className="revisar-codigo-cambiar" onClick={() => setCambiando(f.id)}>Cambiar</button>
                            )}
                          </td>
                        </tr>
                      );
                    })()}
                  </Fragment>
                ))}
                {filas.length === 0 && (
                  <tr><td colSpan={columnas}>Sin movimientos.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
