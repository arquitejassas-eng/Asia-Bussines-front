import { useState } from "react";
import { api, ErrorApi } from "./Api";
import { EMPRESAS } from "../Utils/empresas";

export type ProductoParaPedir = {
  codigo: string; descripcion: string; bodegaId: number;
  // Lo que tiene cada empresa de ese código en esa bodega.
  porEmpresa: Record<string, number>;
};

/** Admin Inventario pide un producto de una bodega para otra. Sigue el
 * traslado normal: la bodega dueña acepta y despacha, y la otra lo recibe. */
export default function ModalPedirProducto({ producto, bodegas, alCerrar, alPedir }: {
  producto: ProductoParaPedir; bodegas: { id: number; nombre: string }[];
  alCerrar: () => void; alPedir: (mensaje: string) => void;
}) {
  const destinos = bodegas.filter((b) => b.id !== producto.bodegaId);
  const origen = bodegas.find((b) => b.id === producto.bodegaId)?.nombre || "su bodega";
  const empresas = Object.entries(producto.porEmpresa).filter(([, cantidad]) => cantidad > 0);
  const [destino, setDestino] = useState(destinos[0] ? String(destinos[0].id) : "");
  const [empresa, setEmpresa] = useState(empresas[0]?.[0] ?? "");
  const [cantidad, setCantidad] = useState("");
  const [cotizacion, setCotizacion] = useState("");
  const [observaciones, setObservaciones] = useState("");
  const [error, setError] = useState("");
  const [enviando, setEnviando] = useState(false);
  const hay = producto.porEmpresa[empresa] ?? 0;

  async function pedir(evento: { preventDefault: () => void }) {
    evento.preventDefault();
    const numero = Number(cantidad.replace(",", "."));
    if (!destino) { setError("Escoge para qué bodega es."); return; }
    if (!(numero > 0)) { setError("Escribe la cantidad."); return; }
    if (numero > hay) { setError(`${origen} tiene ${hay} de ${EMPRESAS[empresa] || empresa}.`); return; }
    if (!cotizacion.trim() && !observaciones.trim()) { setError("Escribe para qué cotización es o el motivo del pedido."); return; }
    setEnviando(true); setError("");
    try {
      // El resumen no trae el producto de cada bodega: se busca por código, bodega y empresa.
      const encontrados = await api.get<{ id: number; codigo: string; bodega_id: number | null; empresa: string }[]>(
        `/apartados/productos?busqueda=${encodeURIComponent(producto.codigo)}&bodega_id=${producto.bodegaId}&empresa=${encodeURIComponent(empresa)}`) || [];
      const fila = encontrados.find((p) => p.codigo === producto.codigo && p.bodega_id === producto.bodegaId
        && (p.empresa || "") === empresa);
      if (!fila) throw new Error(`No se encontró ${producto.codigo} de ${EMPRESAS[empresa] || empresa} en ${origen}.`);
      await api.post("/bodegas/solicitudes", {
        producto_id: fila.id, cantidad: numero, bodega_destino_id: Number(destino), tipo_operacion: "solicitud",
        numero_cotizacion: cotizacion.trim(), observaciones: observaciones.trim(),
      });
      const nombre = destinos.find((b) => String(b.id) === destino)?.nombre || "";
      alPedir(`Listo: se le pidió a ${origen} ${numero} de ${producto.codigo} para ${nombre}. ${origen} lo debe aceptar y despachar.`);
    } catch (e) {
      setError(e instanceof ErrorApi || e instanceof Error ? e.message : "No se pudo pedir el traslado.");
      setEnviando(false);
    }
  }

  return (
    <div className="rollos-modal-fondo" onClick={alCerrar}>
      <form className="rollos-modal" role="dialog" aria-modal="true" aria-labelledby="pedir-producto-titulo"
        onClick={(e) => e.stopPropagation()} onSubmit={pedir} noValidate
        style={{ maxHeight: "calc(100vh - 2rem)", overflowY: "auto" }}>
        <h3 id="pedir-producto-titulo">Pedir {producto.codigo}</h3>
        <p className="rollos-texto-ayuda">
          {producto.descripcion} · En <strong>{origen}</strong>: {hay}
        </p>
        {empresas.length > 1 && (
          <label>
            Empresa
            <select value={empresa} onChange={(e) => setEmpresa(e.target.value)}>
              {empresas.map(([sigla, c]) => <option key={sigla} value={sigla}>{EMPRESAS[sigla] || sigla} ({c})</option>)}
            </select>
          </label>
        )}
        <label>
          Para la bodega
          <select value={destino} onChange={(e) => setDestino(e.target.value)}>
            {destinos.map((b) => <option key={b.id} value={b.id}>{b.nombre}</option>)}
          </select>
        </label>
        <label>
          Cantidad
          <input value={cantidad} onChange={(e) => setCantidad(e.target.value)} inputMode="decimal" />
        </label>
        <label>
          Para la cotización
          <input value={cotizacion} onChange={(e) => setCotizacion(e.target.value)} maxLength={32} placeholder="Ej. 4119" />
        </label>
        <label>
          Motivo (si no es para una cotización)
          <textarea value={observaciones} onChange={(e) => setObservaciones(e.target.value)} rows={2} />
        </label>
        {error && <p className="rollos-error" role="alert">{error}</p>}
        <div className="rollos-modal-acciones">
          <button type="button" className="rollos-boton-secundario" onClick={alCerrar}>Cancelar</button>
          <button type="submit" className="rollos-boton-primario" disabled={enviando}>
            {enviando ? "Pidiendo..." : "Pedir traslado"}
          </button>
        </div>
      </form>
    </div>
  );
}
