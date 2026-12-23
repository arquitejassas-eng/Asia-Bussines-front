import { useEffect, useState } from "react";
import { api, ErrorApi } from "./Api";
import { nombreEmpresa } from "../Utils/empresas";
import { FAMILIA_PORCELANATO, normalizarFamilia } from "../Hooks/useProductosInventario";
import { MOTIVOS_ENTRADA } from "../Hooks/useMovimientosInventario";

// Admin Inventario le da entrada a un producto que YA existe en una bodega
// (ej. otra compra del mismo porcelanato), sin depender de la bodega. Usa la
// misma entrada de Inventario → Movimientos: queda en el historial de esa
// bodega. Si el código solo existe en otra bodega, se crea aquí con sus mismos
// datos al darle entrada.
type Producto = {
  id: number; bodegaId: number | null; codigo: string; descripcion: string; empresa: string; familia: string;
  referencia: string; calibre: string; stock: number; m2PorCaja: number | null;
};

const desdeApi = (p: Record<string, unknown>): Producto => ({
  id: numero(p.id), bodegaId: p.bodega_id == null ? null : numero(p.bodega_id), codigo: String(p.codigo ?? ""),
  descripcion: String(p.descripcion ?? ""), empresa: String(p.empresa ?? ""), familia: String(p.familia ?? ""),
  referencia: String(p.referencia ?? ""), calibre: String(p.calibre ?? ""), stock: numero(p.stock),
  m2PorCaja: p.metros_por_unidad == null ? null : numero(p.metros_por_unidad),
});
const clave = (p: Producto) => `${p.codigo.trim().toUpperCase()}|${p.empresa}`;

const numero = (v: unknown) => Number(v ?? 0) || 0;
const formato = (v: number) => v.toLocaleString("es-CO", { maximumFractionDigits: 2 });

function PanelEntradaProducto({ bodegas, alGuardar }: { bodegas: { id: number; nombre: string }[]; alGuardar?: () => void }) {
  const [abierto, setAbierto] = useState(false);
  const [bodegaId, setBodegaId] = useState("");
  const [busqueda, setBusqueda] = useState("");
  const [resultados, setResultados] = useState<Producto[]>([]);
  // Mismo código en otra bodega y no en esta: al darle entrada se crea aquí.
  const [deOtras, setDeOtras] = useState<Producto[]>([]);
  const [buscando, setBuscando] = useState(false);
  const [elegido, setElegido] = useState<Producto | null>(null);
  const [modo, setModo] = useState<"cajas" | "m2">("cajas");
  const [cantidad, setCantidad] = useState("");
  const [motivo, setMotivo] = useState("compra_proveedor");
  const [observaciones, setObservaciones] = useState("");
  const [deSegunda, setDeSegunda] = useState(false);
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState("");
  const [listo, setListo] = useState("");

  // Busca en la bodega escogida (código o descripción), con una pausa corta al escribir.
  useEffect(() => {
    if (!abierto || !bodegaId) { setResultados([]); setDeOtras([]); return; }
    let vigente = true;
    const espera = setTimeout(async () => {
      setBuscando(true);
      try {
        const termino = busqueda.trim();
        const [aqui, todas] = await Promise.all([
          api.get<Record<string, unknown>[]>(
            `/inventario/productos?bodega_id=${bodegaId}${termino ? `&busqueda=${encodeURIComponent(termino)}` : ""}`),
          termino
            ? api.get<Record<string, unknown>[]>(`/inventario/productos?todas_las_bodegas=true&busqueda=${encodeURIComponent(termino)}`)
            : Promise.resolve([]),
        ]);
        if (!vigente) return;
        const deAqui = (aqui || []).map(desdeApi);
        const yaEstan = new Set(deAqui.map(clave));
        const otras = new Map<string, Producto>();
        for (const p of (todas || []).map(desdeApi)) {
          if (p.bodegaId == null || String(p.bodegaId) === bodegaId || yaEstan.has(clave(p)) || otras.has(clave(p))) continue;
          otras.set(clave(p), p);
        }
        setResultados(deAqui.slice(0, 50));
        setDeOtras([...otras.values()].slice(0, 30));
      } catch {
        if (vigente) { setResultados([]); setDeOtras([]); }
      } finally {
        if (vigente) setBuscando(false);
      }
    }, 300);
    return () => { vigente = false; clearTimeout(espera); };
  }, [abierto, bodegaId, busqueda]);

  const esPorcelanato = Boolean(elegido && normalizarFamilia(elegido.familia) === FAMILIA_PORCELANATO);
  const m2PorCaja = elegido?.m2PorCaja || 0;
  const valor = Number(cantidad.replace(",", "."));
  // En m², se redondea hacia arriba a cajas completas (como en las salidas).
  const cajas = esPorcelanato && modo === "m2" ? (valor > 0 && m2PorCaja > 0 ? Math.ceil(valor / m2PorCaja) : 0) : valor;
  const m2Equivalentes = esPorcelanato && m2PorCaja > 0 && cajas > 0 ? Math.round(cajas * m2PorCaja * 100) / 100 : null;

  const esDeOtraBodega = Boolean(elegido && String(elegido.bodegaId) !== bodegaId);
  const nombreBodega = (id: number | null) => bodegas.find((b) => b.id === id)?.nombre || "otra bodega";

  function elegir(producto: Producto) {
    setElegido(producto); setCantidad(""); setModo("cajas"); setError(""); setListo("");
  }

  async function guardar(evento: { preventDefault: () => void }) {
    evento.preventDefault();
    if (!elegido) { setError("Escoge el producto."); return; }
    if (!(cajas > 0)) { setError(esPorcelanato ? "Escribe cuántas cajas (o m²) entraron." : "Escribe la cantidad que entró."); return; }
    if (!motivo) { setError("Escoge el motivo."); return; }
    setGuardando(true); setError(""); setListo("");
    try {
      let productoId = elegido.id;
      if (esDeOtraBodega) {
        // Se crea en esta bodega con los mismos datos (en 0) y luego entra.
        const creado = await api.post<Record<string, unknown>>("/inventario/productos", {
          bodega_id: Number(bodegaId), codigo: elegido.codigo, empresa: elegido.empresa, descripcion: elegido.descripcion,
          familia: elegido.familia, referencia: elegido.referencia, calibre: elegido.calibre,
          metros_por_unidad: elegido.m2PorCaja, stock: 0, entrada: 0,
        });
        productoId = numero(creado?.id);
      }
      await api.post("/inventario/movimientos", {
        tipo: "entrada", motivo, producto_id: productoId, cantidad: cajas, observaciones: observaciones.trim(),
        de_segunda: deSegunda,
      });
      const bodega = bodegas.find((b) => String(b.id) === bodegaId)?.nombre || "la bodega";
      const unidad = esPorcelanato ? ` caja${cajas === 1 ? "" : "s"}${m2Equivalentes ? ` (${formato(m2Equivalentes)} m²)` : ""}` : "";
      setListo(`Listo: entraron ${formato(cajas)}${unidad} de ${elegido.codigo} en ${bodega}. Ahora tiene ${formato((esDeOtraBodega ? 0 : elegido.stock) + cajas)}.`);
      setElegido(null); setCantidad(""); setObservaciones(""); setBusqueda(""); setDeSegunda(false);
      alGuardar?.();
    } catch (err) {
      setError(err instanceof ErrorApi || err instanceof Error ? err.message : "No se pudo registrar la entrada.");
    } finally {
      setGuardando(false);
    }
  }

  if (!abierto) {
    return (
      <div className="u-solo-abajo-100">
        <button type="button" className="inventario-boton" onClick={() => setAbierto(true)}>Dar entrada a un producto</button>
      </div>
    );
  }

  return (
    <form className="inventario-form u-solo-abajo-100" onSubmit={guardar} noValidate>
      <h3 className="u-arriba-0">Dar entrada a un producto</h3>
      <div className="inventario-form-grid">
        <div>
          <label>Bodega *</label>
          <select value={bodegaId} onChange={(e) => { setBodegaId(e.target.value); setElegido(null); setListo(""); }}>
            <option value="">Escoge la bodega</option>
            {bodegas.map((b) => <option key={b.id} value={b.id}>{b.nombre}</option>)}
          </select>
        </div>
        <div>
          <label>Buscar producto</label>
          <input placeholder="Código o descripción (ej. porcelanato)" value={busqueda} disabled={!bodegaId}
            onChange={(e) => setBusqueda(e.target.value)} />
        </div>
      </div>

      {bodegaId && !elegido && (
        <div className="u-vertical-050">
          {buscando ? <p className="inventario-cargando">Buscando...</p>
            : resultados.length === 0 && deOtras.length === 0 ? <p className="inventario-carga-ayuda">No existe. Créalo con «Nuevo producto».</p>
            : (
              <div className="rollo-completo-opciones">
                {resultados.map((p) => (
                  <button type="button" key={p.id} onClick={() => elegir(p)}>
                    <strong>{p.codigo}</strong>
                    <small>{p.descripcion} · {nombreEmpresa(p.empresa)} · hay {formato(p.stock)}{p.m2PorCaja ? ` cajas (${formato(p.m2PorCaja)} m² c/u)` : ""}</small>
                  </button>
                ))}
                {deOtras.map((p) => (
                  <button type="button" key={`otra-${p.id}`} onClick={() => elegir(p)}>
                    <strong>{p.codigo}</strong>
                    <small>{p.descripcion} · {nombreEmpresa(p.empresa)} · aquí no hay (está en {nombreBodega(p.bodegaId)})</small>
                  </button>
                ))}
              </div>
            )}
        </div>
      )}

      {elegido && (
        <>
          <p className="inventario-carga-ayuda">
            <strong>{elegido.codigo}</strong> — {elegido.descripcion} ({nombreEmpresa(elegido.empresa)}). Hoy hay {formato(esDeOtraBodega ? 0 : elegido.stock)}.{" "}
            <button type="button" className="apartados-limpiar" onClick={() => setElegido(null)}>Cambiar producto</button>
          </p>
          {esPorcelanato && !m2PorCaja && (
            <p className="inventario-error">Este porcelanato no tiene m² por caja: la entrada va en cajas. Corrígelo en «Editar o eliminar producto».</p>
          )}
          <div className="inventario-form-grid">
            {esPorcelanato && m2PorCaja > 0 && (
              <div>
                <label>Cantidad en</label>
                <div className="inventario-tipos">
                  {(["cajas", "m2"] as const).map((m) => (
                    <button key={m} type="button" className={`inventario-tipo-boton ${modo === m ? "inventario-tipo-activo" : ""}`}
                      onClick={() => { setModo(m); setCantidad(""); }}>
                      {m === "cajas" ? "Cajas" : "m²"}
                    </button>
                  ))}
                </div>
              </div>
            )}
            <div>
              <label>{esPorcelanato ? (modo === "m2" ? "m² que entraron *" : "Cajas que entraron *") : "Cantidad que entró *"}</label>
              <input type="number" min="0" step="any" value={cantidad} onChange={(e) => setCantidad(e.target.value)} />
              {esPorcelanato && m2Equivalentes != null && (
                <small className="inventario-carga-ayuda">= {formato(cajas)} caja{cajas === 1 ? "" : "s"} · {formato(m2Equivalentes)} m²</small>
              )}
            </div>
            <div>
              <label>Motivo *</label>
              <select value={motivo} onChange={(e) => setMotivo(e.target.value)}>
                {MOTIVOS_ENTRADA.map((m) => <option key={m.valor} value={m.valor}>{m.etiqueta}</option>)}
              </select>
            </div>
            <div>
              <label>Observaciones</label>
              <input placeholder="Ej. factura del proveedor" value={observaciones} onChange={(e) => setObservaciones(e.target.value)} />
            </div>
            <label className="inventario-casilla-segunda">
              <input type="checkbox" checked={deSegunda} onChange={(e) => setDeSegunda(e.target.checked)} /> De segunda
            </label>
          </div>
        </>
      )}

      {error && <p className="inventario-error">{error}</p>}
      {listo && <p className="inventario-carga-ayuda"><strong>{listo}</strong></p>}
      <div className="inventario-form-botones">
        <button type="submit" className="inventario-boton" disabled={guardando || !elegido}>{guardando ? "Guardando..." : "Dar entrada"}</button>
        <button type="button" className="inventario-boton-cancelar" onClick={() => { setAbierto(false); setError(""); setListo(""); }}>Cerrar</button>
      </div>
    </form>
  );
}

export default PanelEntradaProducto;
