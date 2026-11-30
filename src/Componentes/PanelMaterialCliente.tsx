import { useState } from "react";
import { api, ErrorApi } from "./Api";
import type { MaterialCliente } from "./Mapeo";
import ModalConfirmacion from "./ModalConfirmacion";
import { numeroDe } from "../Hooks/useApartados";
import { codigoReal } from "../Utils/maquila";
import "../Style/Rollos.css";

// Fabricación con material del cliente (maquila), dentro de su cotización:
// lo que trajo el cliente, «Recibir material del cliente» (rollo o pedazo),
// «Devolver lo que sobró» y el cuadre (recibido = usado + devuelto + queda +
// merma). Ver backend services/maquila.py.

type Apartado = {
  id: number; numeroCotizacion: string; cliente: string; bodegaNombre: string; estado: string;
  items: { modalidad: string; codigoInterno: string | null; metrosRequeridos: number | null; metrosConsumidos: number }[];
  materialCliente: MaterialCliente | null;
};

const ACTIVAS = ["apartado", "enviado_a_produccion", "en_produccion"];
// Ya no se va a fabricar más: lo que sobre se puede devolver (igual que el backend).
const PARA_DEVOLVER = ["produccion_terminada", "entregado", "cancelado"];
// Compacto: letra pequeña y color neutro (no es un error).
const CAJA = { marginTop: "0.4rem", padding: "0.35rem 0.5rem", fontSize: "0.76rem", lineHeight: 1.35,
  border: "1px solid #e6dccb", borderRadius: 6, background: "#fbf8f2", color: "#4a3d30" } as const;
const ENLACE = { background: "none", border: "none", padding: 0, color: "#9a4a1f", cursor: "pointer", fontSize: "0.74rem", textDecoration: "underline" } as const;
const BOTON = { padding: "0.2rem 0.55rem", fontSize: "0.74rem", border: "1px solid #c9b89c", borderRadius: 6, background: "#fff", color: "#6b3f1d", cursor: "pointer" } as const;
const num = (n: number | null | undefined, decimales = 2) =>
  n == null ? "—" : n.toLocaleString("es-CO", { maximumFractionDigits: decimales });

export default function PanelMaterialCliente({ apartado, puedeRegistrar, alCambiar }: {
  apartado: Apartado; puedeRegistrar: boolean; alCambiar: () => void | Promise<void>;
}) {
  const material = apartado.materialCliente;
  const codigos = [...new Set(apartado.items.filter((it) => it.modalidad === "por_rollo").map((it) => codigoReal(it.codigoInterno)))];
  const [recibiendo, setRecibiendo] = useState(false);
  const [devolviendo, setDevolviendo] = useState(false);
  const [error, setError] = useState("");
  const activa = ACTIVAS.includes(apartado.estado);
  const quedan = material?.metrosQuedan ?? 0;
  const conKilos = material?.kilosRecibidos != null;
  const faltaFabricar = apartado.items.some((it) => it.modalidad === "por_rollo" && (it.metrosRequeridos ?? 0) - (it.metrosConsumidos ?? 0) > 0.005);
  const puedeDevolver = quedan > 0.005 && (!faltaFabricar || PARA_DEVOLVER.includes(apartado.estado));
  const estadoPorCodigo = estadoDelMaterial(apartado);
  // Aviso de lo último que se recibió (se queda hasta que se recibe otro o se recarga).
  const [aviso, setAviso] = useState("");
  const [verDetalle, setVerDetalle] = useState(false);

  // "2 rollos · 400 m · ✓ completo (sobran 300 m)" / "falta que traiga 80 m" / "aún no lo trae".
  function resumen() {
    const rollos = material?.rollos.length ?? 0;
    const pide = estadoPorCodigo.reduce((t, e) => t + e.pide, 0);
    const hay = estadoPorCodigo.reduce((t, e) => t + e.hay, 0);
    const falta = estadoPorCodigo.reduce((t, e) => t + Math.max(e.pide - e.hay, 0), 0);
    const recibido = rollos ? `${rollos} rollo${rollos === 1 ? "" : "s"} · ${num(material?.metrosRecibidos)} m` : "";
    if (!activa) return recibido ? `${recibido}${quedan > 0.005 ? ` · quedan ${num(quedan)} m` : ""}` : "no se recibió";
    if (!rollos) return `aún no lo trae (faltan ${num(falta)} m)`;
    if (falta > 0.005) return `${recibido} · ⏳ faltan ${num(falta)} m`;
    if (pide <= 0.005) return `${recibido} · ✓ ya se fabricó todo`;
    return `${recibido} · ✓ completo${hay - pide > 0.005 ? ` (sobran ${num(hay - pide)} m)` : ""}`;
  }

  async function devolver() {
    setDevolviendo(false);
    setError("");
    try {
      await api.post(`/apartados/${apartado.id}/material-cliente/devolver`, { observaciones: "" });
      await alCambiar();
    } catch (err) {
      setError(err instanceof ErrorApi ? err.message : "No se pudo registrar la devolución.");
    }
  }

  return (
    <div style={CAJA}>
      {/* Una línea de resumen; el detalle (rollos y cuadre) solo si se abre. */}
      <div style={{ display: "flex", alignItems: "center", gap: "0.4rem", flexWrap: "wrap" }}>
        <span>🧱 <strong>Material del cliente:</strong> {resumen()}</span>
        {material && material.rollos.length > 0 && (
          <button type="button" onClick={() => setVerDetalle((v) => !v)} style={ENLACE}>
            {verDetalle ? "Ocultar ▲" : "Ver detalle ▼"}
          </button>
        )}
      </div>
      {verDetalle && material && material.rollos.length > 0 && (
        <div style={{ marginTop: "0.25rem" }}>
          {material.rollos.map((r) => (
            <div key={r.id}>
              · {r.referencia} ({r.codigo}): trajo {num(r.metrosRecibidos)} m{r.kilosRecibidos ? ` (${num(r.kilosRecibidos, 0)} kg)` : ""}
              {" "}· usados {num(r.metrosUsados)} m{r.metrosDevueltos > 0 ? ` · devueltos ${num(r.metrosDevueltos)} m` : ""}
              {r.metrosQuedan > 0 ? ` · quedan ${num(r.metrosQuedan)} m` : ""}
            </div>
          ))}
          <div style={{ marginTop: "0.15rem" }}>
            Cuadre: trajo {num(material.metrosRecibidos)} m{conKilos ? ` (${num(material.kilosRecibidos, 1)} kg)` : ""}
            {" "}= fabricado {num(material.metrosUsados)} m{conKilos ? ` (${num(material.kilosUsados, 1)} kg)` : ""}
            {" "}+ devuelto {num(material.metrosDevueltos)} m{conKilos ? ` (${num(material.kilosDevueltos, 1)} kg)` : ""}
            {quedan > 0 ? ` + queda ${num(quedan)} m${conKilos ? ` (${num(material.kilosQuedan, 1)} kg)` : ""}` : ""}
            {material.metrosMerma > 0 ? ` + merma ${num(material.metrosMerma)} m${conKilos ? ` (${num(material.kilosMerma, 1)} kg)` : ""}` : ""}
          </div>
        </div>
      )}
      {aviso && <div role="status" style={{ marginTop: "0.25rem", color: "#1e6b3a" }}>{aviso}</div>}
      {error && <div role="alert" style={{ marginTop: "0.25rem", color: "#b3261e" }}>{error}</div>}
      {puedeRegistrar && (activa || puedeDevolver) && (
        <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap", marginTop: "0.3rem" }}>
          {activa && (
            <button type="button" style={BOTON} onClick={() => setRecibiendo(true)}>
              {material && material.rollos.length > 0 ? "+ Recibir otro rollo" : "+ Recibir material"}
            </button>
          )}
          {puedeDevolver && (
            <button type="button" style={BOTON} onClick={() => setDevolviendo(true)}>
              ↩ Devolver lo que sobró ({num(quedan)} m)
            </button>
          )}
        </div>
      )}
      {recibiendo && (
        <ModalRecibirMaterial apartado={apartado} codigos={codigos} estadoPorCodigo={estadoPorCodigo} alCerrar={() => setRecibiendo(false)}
          alGuardar={async (recibido) => {
            setRecibiendo(false);
            const e = estadoPorCodigo.find((x) => x.codigo === recibido.codigo);
            const hay = (e?.hay ?? 0) + recibido.metros;
            const falta = (e?.pide ?? 0) - hay;
            setAviso(`✓ Se recibió el rollo ${recibido.referencia.toUpperCase()}: ${num(recibido.metros)} m de ${recibido.codigo}. `
              + (falta > 0.005
                ? `Todavía faltan ${num(falta)} m: si el cliente trajo otro rollo, dale «Recibir otro rollo del cliente».`
                : "Ya está todo el material que necesita la cotización."));
            await alCambiar();
          }} />
      )}
      {devolviendo && (
        <ModalConfirmacion
          titulo={`¿Devolverle al cliente lo que sobró de la cotización ${apartado.numeroCotizacion}?`}
          mensaje={`Salen de ${apartado.bodegaNombre} los ${num(quedan)} m que quedan de su material`
            + `${conKilos ? ` (${num(material?.kilosQuedan, 1)} kg)` : ""} y quedan anotados como devueltos a ${apartado.cliente || "el cliente"}. `
            + "Hazlo cuando ya no se vaya a fabricar nada más con ese material. No se puede deshacer."}
          textoConfirmar="Sí, se lo devolvimos"
          textoCancelar="No"
          onConfirmar={devolver}
          onCancelar={() => setDevolviendo(false)}
        />
      )}
    </div>
  );
}

function ModalRecibirMaterial({ apartado, codigos, estadoPorCodigo, alCerrar, alGuardar }: {
  apartado: Apartado; codigos: string[]; estadoPorCodigo: EstadoCodigo[]; alCerrar: () => void;
  alGuardar: (recibido: { referencia: string; codigo: string; metros: number }) => void | Promise<void>;
}) {
  const [codigo, setCodigo] = useState(codigos[0] ?? "");
  const [referencia, setReferencia] = useState("");
  const [metros, setMetros] = useState("");
  const [kilos, setKilos] = useState("");
  const [color, setColor] = useState("");
  const [observaciones, setObservaciones] = useState("");
  const [error, setError] = useState("");
  const [guardando, setGuardando] = useState(false);
  const elegido = estadoPorCodigo.find((e) => e.codigo === codigo);

  async function guardar(evento: { preventDefault: () => void }) {
    evento.preventDefault();
    if (!codigo) return setError("Elige el código del material.");
    if (!referencia.trim()) return setError("Escribe la referencia del rollo (la de su etiqueta o una que lo identifique).");
    if (!(numeroDe(metros) > 0)) return setError("Escribe los metros que trajo el cliente.");
    setGuardando(true);
    setError("");
    try {
      await api.post(`/apartados/${apartado.id}/material-cliente`, {
        codigo_interno: codigo, referencia: referencia.trim(), metros: numeroDe(metros),
        kilos: numeroDe(kilos) > 0 ? numeroDe(kilos) : null, color: color.trim(), observaciones: observaciones.trim(),
      });
      await alGuardar({ referencia: referencia.trim(), codigo, metros: numeroDe(metros) });
    } catch (err) {
      setError(err instanceof ErrorApi ? err.message : "No se pudo registrar el material del cliente.");
      setGuardando(false);
    }
  }

  return (
    <div className="rollos-modal-fondo" onClick={alCerrar}>
      <form className="rollos-modal" role="dialog" aria-modal="true" aria-labelledby="recibir-material-titulo"
        onClick={(e) => e.stopPropagation()} onSubmit={guardar} noValidate
        style={{ maxHeight: "calc(100vh - 2rem)", overflowY: "auto" }}>
        <h3 id="recibir-material-titulo">Recibir material del cliente</h3>
        <p className="rollos-texto-ayuda">
          Cotización {apartado.numeroCotizacion}{apartado.cliente ? ` · ${apartado.cliente}` : ""}. Entra a {apartado.bodegaNombre} como
          material del cliente: no es inventario nuestro, Planta solo lo puede usar para esta cotización y lo que sobre se le devuelve.
          Si trae varios rollos, regístralos uno por uno.
        </p>
        {(apartado.materialCliente?.rollos.length ?? 0) > 0 && (
          <p className="rollos-texto-ayuda">
            Ya recibiste: {apartado.materialCliente!.rollos.map((r) => `${r.referencia} (${num(r.metrosRecibidos)} m)`).join(", ")}.
          </p>
        )}
        {elegido && elegido.pide > 0.005 && elegido.hay + 0.005 >= elegido.pide && (
          <p role="status" style={{ margin: "0.3rem 0", padding: "0.3rem 0.5rem", fontSize: "0.78rem", lineHeight: 1.35,
            color: "#8a5a00", background: "#fff6e0", border: "1px solid #f0d9a0", borderRadius: 6 }}>
            ⚠ Ya hay material suficiente de {codigo}: falta fabricar {num(elegido.pide)} m y ya hay {num(elegido.hay)} m del cliente.
            Regístralo solo si el cliente de verdad trajo otro rollo.
          </p>
        )}
        <label>
          Código del material *
          <select value={codigo} onChange={(e) => setCodigo(e.target.value)}>
            {codigos.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </label>
        <label>
          Referencia del rollo *
          <input value={referencia} maxLength={50} placeholder="Ej. la de la etiqueta, o CLIENTE XYZ 01"
            onChange={(e) => setReferencia(e.target.value)} />
        </label>
        <label>
          Metros que trae *
          <input inputMode="decimal" value={metros} placeholder="Ej. 200" onChange={(e) => setMetros(e.target.value)} />
        </label>
        <label>
          Kilos (opcional, para el cuadre)
          <input inputMode="decimal" value={kilos} placeholder="Ej. 480" onChange={(e) => setKilos(e.target.value)} />
        </label>
        <label>
          Color (opcional)
          <input value={color} maxLength={60} placeholder="Ej. Azul" onChange={(e) => setColor(e.target.value)} />
        </label>
        <label>
          Observaciones
          <textarea rows={2} maxLength={300} value={observaciones} onChange={(e) => setObservaciones(e.target.value)}
            placeholder="Ej. es un pedazo de rollo / lo trajo el conductor" />
        </label>
        {error && <p className="rollos-error" role="alert">{error}</p>}
        <div className="rollos-modal-acciones">
          <button type="button" className="rollos-boton-secundario" onClick={alCerrar}>Cancelar</button>
          <button type="submit" className="rollos-boton-primario" disabled={guardando}>
            {guardando ? "Guardando..." : "Recibir material"}
          </button>
        </div>
      </form>
    </div>
  );
}

type EstadoCodigo = { codigo: string; pide: number; hay: number };

/** Por código: cuánto falta fabricar (lo que piden las líneas menos lo ya
 * fabricado) y cuánto hay hoy del material del cliente en la bodega. */
function estadoDelMaterial(apartado: Apartado): EstadoCodigo[] {
  const porCodigo = new Map<string, EstadoCodigo>();
  for (const it of apartado.items) {
    if (it.modalidad !== "por_rollo") continue;
    const codigo = codigoReal(it.codigoInterno);
    const e = porCodigo.get(codigo) ?? { codigo, pide: 0, hay: 0 };
    e.pide += Math.max((it.metrosRequeridos ?? 0) - (it.metrosConsumidos ?? 0), 0);
    porCodigo.set(codigo, e);
  }
  for (const r of apartado.materialCliente?.rollos ?? []) {
    const e = porCodigo.get(r.codigo);
    if (e) e.hay += r.metrosQuedan;
  }
  return [...porCodigo.values()].map((e) => ({ ...e, pide: Math.round(e.pide * 100) / 100, hay: Math.round(e.hay * 100) / 100 }));
}
