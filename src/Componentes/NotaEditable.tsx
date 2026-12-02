import { useState } from "react";

/** Nota corta de Admin Inventario (ej. "2 dañadas", "espichado"): se ve
 * debajo del dato y, con `alGuardar`, se cambia con el lapicito. Vacía la quita. */
export default function NotaEditable({ nota, etiqueta, alGuardar }: {
  nota: string; etiqueta: string; alGuardar?: (nota: string) => Promise<void>;
}) {
  const [texto, setTexto] = useState<string | null>(null);
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState("");

  async function guardar() {
    if (texto == null || !alGuardar) return;
    setGuardando(true);
    setError("");
    try {
      await alGuardar(texto);
      setTexto(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo guardar la nota.");
    } finally {
      setGuardando(false);
    }
  }

  if (texto != null) {
    return (
      <form className="resumen-nota-form" onSubmit={(e) => { e.preventDefault(); guardar(); }}>
        <input autoFocus maxLength={255} value={texto} disabled={guardando} placeholder="Nota" aria-label={`Nota de ${etiqueta}`}
          onChange={(e) => setTexto(e.target.value)} onKeyDown={(e) => { if (e.key === "Escape") setTexto(null); }} />
        <button type="submit" disabled={guardando}>Guardar</button>
        <button type="button" disabled={guardando} onClick={() => setTexto(null)}>Cancelar</button>
        {error && <span className="resumen-nota-error">{error}</span>}
      </form>
    );
  }
  return (
    <>
      {nota && <span className="resumen-nota">{nota}</span>}
      {alGuardar && (
        <button type="button" className="resumen-nota-boton" title={nota ? "Cambiar nota" : "Agregar nota"}
          aria-label={`${nota ? "Cambiar" : "Agregar"} nota de ${etiqueta}`}
          onClick={() => { setError(""); setTexto(nota); }}>
          ✎
        </button>
      )}
    </>
  );
}
