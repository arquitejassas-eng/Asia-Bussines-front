import { useCallback, useEffect, useState } from "react";
import { api, ErrorApi } from "./Api";
import ModalConfirmacion from "./ModalConfirmacion";
import { EMPRESAS } from "../Utils/empresas";
import { formatearFechaColombia } from "../Utils/fechas";

type RolloControlado = { id: number; referencia: string; bodega: string; bodega_id: number; empresa: string; metros: number; importacion: string; vendido: boolean };
type RolloOtraBodega = { id: number; referencia: string; metros: number };
type OtraBodega = { bodega: string; bodega_id: number; empresa: string; metros: number; rollos?: RolloOtraBodega[] };
export type AlertaImportacion = {
  id: number; apartado_id: number | null; numero_cotizacion: string; cliente: string; empresa_cotizacion: string;
  bodega_id: number | null; bodega: string; codigo: string; descripcion: string; empresa_linea: string;
  metros_requeridos: number; metros_en_bodega: number; metros_faltantes: number;
  importaciones: { clave: string; nombre: string }[];
  opciones: { otras_bodegas?: OtraBodega[]; rollos_controlados?: RolloControlado[] };
  estado: string; fecha_creacion: string; decidida_por: string; fecha_decision: string | null; nota: string;
};
export type DatosVenta = {
  rollo_id: number; referencia: string; codigo: string; metros: number; bodega_id: number;
  empresa_vende: string; empresa_compra: string; cliente: string; numero_cotizacion: string;
};

const ESTADOS: Record<string, { texto: string; clase: string }> = {
  pendiente: { texto: "Pendiente de decisión", clase: "u-rojo" },
  autorizada: { texto: "Autorizada", clase: "u-verde" },
  anulada: { texto: "Cotización anulada", clase: "u-gris" },
  resuelta: { texto: "Ya no hace falta", clase: "u-verde" },
};
const m = (n: number) => `${n.toLocaleString("es-CO", { maximumFractionDigits: 2 })} m`;
const empresa = (sigla: string) => EMPRESAS[sigla] || sigla || "—";

/** Admin Inventario: cotizaciones a las que les falta material en su bodega
 * y hay de una importación que solo se vende en rollo completo. Decide:
 * autorizar con otro material, vender el rollo completo o anular. Las importaciones
 * se marcan en Recepción y Verificación. */
export default function PanelAlertasImportacion({ alAbrirVenta, alCambiar }: {
  alAbrirVenta: (datos: DatosVenta) => void;
  alCambiar: () => void;
}) {
  const [alertas, setAlertas] = useState<AlertaImportacion[]>([]);
  const [verHistorial, setVerHistorial] = useState(false);
  const [error, setError] = useState("");
  const [aviso, setAviso] = useState("");
  const [ocupado, setOcupado] = useState(false);
  const [autorizando, setAutorizando] = useState<AlertaImportacion | null>(null);
  // Alertas con la lista de rollos de importación abierta (cerrada por defecto).
  const [abiertas, setAbiertas] = useState<Set<number>>(new Set());
  const alternar = (id: number) => setAbiertas((prev) => {
    const n = new Set(prev);
    if (n.has(id)) n.delete(id); else n.add(id);
    return n;
  });
  const [confirmar, setConfirmar] = useState<{ titulo: string; mensaje: string; texto: string; ejecutar: () => Promise<void> } | null>(null);

  const cargar = useCallback(async () => {
    try {
      const a = await api.get<AlertaImportacion[]>(`/importaciones-controladas/alertas${verHistorial ? "?todas=true" : ""}`);
      setAlertas(a || []);
    } catch (err) {
      setError(err instanceof ErrorApi ? err.message : "No se pudieron cargar las alertas de importaciones.");
    }
  }, [verHistorial]);
  useEffect(() => { cargar(); }, [cargar]);

  async function ejecutar(accion: () => Promise<unknown>) {
    setOcupado(true);
    setError("");
    try {
      await accion();
      await cargar();
      alCambiar();
    } catch (err) {
      setError(err instanceof ErrorApi ? err.message : "No se pudo hacer.");
    } finally {
      setOcupado(false);
    }
  }

  async function vender(alerta: AlertaImportacion, rollo: RolloControlado) {
    setError("");
    try {
      const datos = await api.post<DatosVenta>(`/importaciones-controladas/alertas/${alerta.id}/vender`, { rollo_id: rollo.id });
      if (datos) alAbrirVenta(datos);
    } catch (err) {
      setError(err instanceof ErrorApi ? err.message : "No se pudo preparar la venta.");
    }
  }

  const pendientes = alertas.filter((a) => a.estado === "pendiente");
  if (!alertas.length && !verHistorial) return null;

  return (
    <section className={pendientes.length ? "alerta-imp alerta-imp-pendiente" : "alerta-imp"}>
      <div className="alerta-imp-cabecera">
        <strong className={pendientes.length ? "u-rojo" : undefined}
          title="Rollos de importaciones que solo se venden completos: no se les sacan metros. Mientras decides, la cotización no puede ir a producción. Las importaciones se marcan en Recepción y Verificación.">
          {pendientes.length ? `⚠ ${pendientes.length} cotizaci${pendientes.length === 1 ? "ón necesita" : "ones necesitan"} tu autorización` : "Alertas de importaciones"}
        </strong>
        <label className="apartados-check alerta-imp-ver-decididas">
          <input type="checkbox" checked={verHistorial} onChange={(e) => setVerHistorial(e.target.checked)} /> Ver decididas
        </label>
      </div>
      {error && <p className="inventario-error alerta-imp-fila">{error}</p>}
      {aviso && <p className="alerta-imp-fila u-verde">✔ {aviso}</p>}

      {alertas.length === 0 ? (
        <p className="alerta-imp-fila">{verHistorial ? "Todavía no hay alertas." : "Nada pendiente."}</p>
      ) : alertas.map((a) => {
        const estado = ESTADOS[a.estado] || { texto: a.estado, clase: "u-gris" };
        const rollos = a.opciones.rollos_controlados || [];
        const otras = a.opciones.otras_bodegas || [];
        // Los rollos de importación que todavía se pueden vender (los ya vendidos no se listan).
        const libres = rollos.filter((r) => !r.vendido);
        const compra = a.empresa_linea && EMPRESAS[a.empresa_linea] ? a.empresa_linea : a.empresa_cotizacion;
        const pendiente = a.estado === "pendiente";
        return (
          <div key={a.id} className="alerta-imp-cotizacion">
            <p className="alerta-imp-fila alerta-imp-titulo">
              <strong>Cot. {a.numero_cotizacion}</strong> · {a.bodega} · <strong>{a.codigo}</strong>:{" "}
              <span className="u-rojo">faltan <strong>{m(a.metros_faltantes)}</strong></span>
              {!pendiente && <strong className={estado.clase}> · {estado.texto}</strong>}
            </p>
            {pendiente && (
              <>
                <p className="alerta-imp-fila alerta-imp-donde-hay">
                  {otras.length > 0
                    ? `Hay en ${otras.map((o) => `${o.bodega} ${m(o.metros)}${o.empresa !== compra && compra ? ` (de ${empresa(o.empresa)})` : ""}`).join(" · ")}`
                    : "No hay en otras bodegas"}
                  {libres.length > 0 && ` · ${libres.length} rollo${libres.length === 1 ? "" : "s"} de importación (solo completo${libres.length === 1 ? "" : "s"})`}
                </p>
                <div className="alerta-imp-acciones">
                  <button type="button" className="inventario-boton alerta-imp-boton alerta-imp-autorizar" disabled={ocupado}
                    onClick={() => setAutorizando(a)}>
                    Autorizar y pedir traslado
                  </button>
                  {libres.length > 0 && (
                    <button type="button" className="alerta-imp-boton alerta-imp-ver-rollos" aria-expanded={abiertas.has(a.id)}
                      onClick={() => alternar(a.id)}>
                      {abiertas.has(a.id) ? "Ocultar rollos" : `Vender un rollo (${libres.length})`}
                    </button>
                  )}
                  <button type="button" className="inventario-boton-eliminar alerta-imp-boton" disabled={ocupado}
                    onClick={() => setConfirmar({ titulo: `¿Anular la cotización ${a.numero_cotizacion}?`, texto: "Sí, anular",
                      mensaje: "Se anula como siempre (todas sus partes): lo apartado queda libre y no se descuenta nada.",
                      ejecutar: () => ejecutar(() => api.post(`/importaciones-controladas/alertas/${a.id}/anular`, {})) })}>
                    Anular
                  </button>
                </div>
                {abiertas.has(a.id) && libres.map((r) => (
                  <p key={r.id} className="alerta-imp-fila alerta-imp-rollo">
                    <span>{r.referencia} · {r.bodega} · {m(r.metros)}</span>
                    {r.empresa !== compra && compra && (
                      <button type="button" className="inventario-boton alerta-imp-boton" onClick={() => vender(a, r)}>Vender a {empresa(compra)}</button>
                    )}
                  </p>
                ))}
              </>
            )}
            {!pendiente && (a.decidida_por || a.nota) && (
              <p className="alerta-imp-fila alerta-imp-nota">
                {a.decidida_por && `Decidió ${a.decidida_por}`}{a.fecha_decision ? ` el ${formatearFechaColombia(a.fecha_decision)}` : ""}{a.nota ? ` · ${a.nota}` : ""}
              </p>
            )}
            {pendiente && a.nota && <p className="alerta-imp-fila alerta-imp-nota">{a.nota}</p>}
          </div>
        );
      })}
      {autorizando && (
        <ModalAutorizar alerta={autorizando} alCerrar={() => setAutorizando(null)}
          alTerminar={async (mensaje) => { setAutorizando(null); await cargar(); alCambiar(); setAviso(mensaje); }} />
      )}
      {confirmar && (
        <ModalConfirmacion titulo={confirmar.titulo} mensaje={confirmar.mensaje} textoConfirmar={confirmar.texto} textoCancelar="No, volver"
          onCancelar={() => setConfirmar(null)}
          onConfirmar={() => { const accion = confirmar.ejecutar; setConfirmar(null); accion(); }} />
      )}
    </section>
  );
}

/** Autorizar: escoge los rollos de otra bodega y pide el traslado (o
 * préstamo) de una vez para la bodega de la cotización. Los rollos de la
 * importación controlada siguen sin poder cortarse. */
function ModalAutorizar({ alerta, alCerrar, alTerminar }: {
  alerta: AlertaImportacion; alCerrar: () => void; alTerminar: (mensaje: string) => void;
}) {
  // Al abrir se consulta la alerta de nuevo: los rollos de otras bodegas
  // cambian (traslados, ventas) y la lista de la página puede estar vieja.
  const [fresca, setFresca] = useState<AlertaImportacion | null>(null);
  useEffect(() => {
    let vivo = true;
    api.get<AlertaImportacion[]>("/importaciones-controladas/alertas")
      .then((lista) => { if (vivo) setFresca((lista || []).find((a) => a.id === alerta.id) || alerta); })
      .catch(() => { if (vivo) setFresca(alerta); });
    return () => { vivo = false; };
  }, [alerta]);
  if (!fresca) {
    return (
      <div className="rollos-modal-fondo" onClick={alCerrar}>
        <div className="rollos-modal" role="dialog" aria-modal="true"><p>Buscando rollos en otras bodegas...</p></div>
      </div>
    );
  }
  return <ModalAutorizarContenido alerta={fresca} alCerrar={alCerrar} alTerminar={alTerminar} />;
}

function ModalAutorizarContenido({ alerta, alCerrar, alTerminar }: {
  alerta: AlertaImportacion; alCerrar: () => void; alTerminar: (mensaje: string) => void;
}) {
  const compra = alerta.empresa_linea && EMPRESAS[alerta.empresa_linea] ? alerta.empresa_linea : alerta.empresa_cotizacion;
  const grupos = (alerta.opciones.otras_bodegas || []).filter((o) => (o.rollos || []).length > 0)
    .sort((x, y) => Number(x.empresa !== compra) - Number(y.empresa !== compra));
  // Quedan marcados de una vez los rollos de la misma empresa (los más
  // grandes primero) hasta cubrir lo que falta.
  const [marcados, setMarcados] = useState<Set<number>>(() => {
    const ids = new Set<number>();
    let suma = 0;
    for (const g of grupos) {
      if (compra && g.empresa !== compra) continue;
      for (const r of g.rollos || []) {
        if (suma >= alerta.metros_faltantes) break;
        ids.add(r.id);
        suma += r.metros;
      }
    }
    return ids;
  });
  const [tipo, setTipo] = useState("solicitud");
  const [error, setError] = useState("");
  const [enviando, setEnviando] = useState(false);
  const todos = grupos.flatMap((g) => (g.rollos || []).map((r) => ({ ...r, bodega: g.bodega, empresa: g.empresa })));
  const escogidos = todos.filter((r) => marcados.has(r.id));
  const metros = escogidos.reduce((t, r) => t + r.metros, 0);
  const palabra = tipo === "prestamo" ? "préstamo" : "traslado";

  function cambiar(id: number) {
    setMarcados((prev) => {
      const n = new Set(prev);
      if (n.has(id)) n.delete(id); else n.add(id);
      return n;
    });
  }

  async function autorizar() {
    if (!alerta.bodega_id && escogidos.length) { setError("No se sabe la bodega de la cotización."); return; }
    setEnviando(true);
    setError("");
    const pedidos: string[] = [];
    try {
      for (const r of escogidos) {
        await api.post("/bodegas/solicitudes", {
          rollo_id: r.id, bodega_destino_id: alerta.bodega_id, tipo_operacion: tipo,
          numero_cotizacion: alerta.numero_cotizacion,
          observaciones: `Para la cotización ${alerta.numero_cotizacion} (alerta de importación).`,
        });
        pedidos.push(`${r.referencia} de ${r.bodega}`);
      }
      const nota = pedidos.length
        ? `Autorizada: se pidió ${palabra} de ${pedidos.join(", ")} para ${alerta.bodega}.`
        : "Autorizada sin pedir traslado (se cubre con otro material).";
      await api.post(`/importaciones-controladas/alertas/${alerta.id}/autorizar`, { nota: nota.slice(0, 400) });
      alTerminar(`Cotización ${alerta.numero_cotizacion} autorizada.${pedidos.length ? ` Se pidió ${pedidos.join(", ")}: esa bodega lo debe aceptar y despachar.` : ""}`);
    } catch (e) {
      const msg = e instanceof ErrorApi || e instanceof Error ? e.message : "No se pudo.";
      setError(pedidos.length
        ? `Se alcanzó a pedir ${pedidos.join(", ")}, pero falló el siguiente: ${msg} La cotización todavía NO está autorizada.`
        : msg);
      setEnviando(false);
    }
  }

  return (
    <div className="rollos-modal-fondo" onClick={alCerrar}>
      <div className="rollos-modal u-modal-con-scroll" role="dialog" aria-modal="true" aria-labelledby="autorizar-titulo"
        onClick={(e) => e.stopPropagation()}>
        <h3 id="autorizar-titulo">Autorizar cotización {alerta.numero_cotizacion}</h3>
        <p className="rollos-texto-ayuda">
          A {alerta.bodega} le faltan <strong>{m(alerta.metros_faltantes)}</strong> de {alerta.codigo}.
        </p>
        {todos.length === 0 ? (
          <p className="rollos-texto-ayuda">No hay rollos de este código en otras bodegas. Puedes autorizar igual si lo vas a cubrir de otra forma.</p>
        ) : (
          <div className="alerta-imp-opciones">
            {todos.map((r) => (
              <label key={r.id} className="apartados-check alerta-imp-opcion">
                <input type="checkbox" checked={marcados.has(r.id)} onChange={() => cambiar(r.id)} />{" "}
                {r.referencia} · {r.bodega} · {m(r.metros)}
                {compra && r.empresa !== compra && <span className="u-rojo"> (es de {empresa(r.empresa)})</span>}
              </label>
            ))}
          </div>
        )}
        {escogidos.length > 0 && (
          <>
            <p className={`alerta-imp-escogidos ${metros + 0.01 < alerta.metros_faltantes ? "u-rojo" : "u-verde"}`}>
              Escogiste {m(metros)} de {m(alerta.metros_faltantes)} que faltan.
            </p>
            <label>
              Tipo
              <select value={tipo} onChange={(e) => setTipo(e.target.value)}>
                <option value="solicitud">Traslado (se queda allá)</option>
                <option value="prestamo">Préstamo (el rollo vuelve cuando tú digas)</option>
              </select>
            </label>
          </>
        )}
        {error && <p className="rollos-error" role="alert">{error}</p>}
        <div className="rollos-modal-acciones">
          <button type="button" className="rollos-boton-secundario" onClick={alCerrar}>Cancelar</button>
          <button type="button" className="rollos-boton-primario" disabled={enviando} onClick={autorizar}>
            {enviando ? "Autorizando..."
              : escogidos.length ? `Pedir ${escogidos.length === 1 ? "el rollo" : `${escogidos.length} rollos`} y autorizar`
              : "Autorizar sin pedir traslado"}
          </button>
        </div>
      </div>
    </div>
  );
}
