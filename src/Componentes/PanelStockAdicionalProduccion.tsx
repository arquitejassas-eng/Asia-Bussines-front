// @ts-nocheck -- contrato de controlador pendiente de centralizar.
import { NOMBRE_POR_TIPO_PRODUCTO, SECCIONES_POR_TIPO_PRODUCTO } from "../Utils/produccion";
import { kilosDelRollo } from "../Utils/kilos";
import { MODELOS_TEJA, normalizarModeloTeja } from "../Utils/teja";

// Sección "2. Stock adicional" de Producción. Extraído de ProduccionPage.tsx
// sin cambiar props ni comportamiento -- no usa estado local propio, todo
// viene del controlador (useControladorProduccion) vía props.
function PanelStockAdicionalProduccion({
  tipoProducto,
  modelo = "",
  stockAdicional,
  rollosSeleccionados = [],
  actualizarLineaStock,
  quitarLineaStock,
  agregarLineaStock,
  deMaquila = false,
}) {
  return (
    <section className="produccion-tarjeta">
      <h2>{deMaquila ? "2. De más para el cliente (no entra al inventario)" : "2. Stock adicional (unidades que quedaron disponibles)"}</h2>

      {stockAdicional.map((linea, indice) => (
        <div key={indice} className="produccion-form-grid produccion-stock-linea" style={{ marginTop: "0.85rem", alignItems: "end" }}>
          <span className="produccion-stock-linea-titulo">Línea {indice + 1}</span>
          <div>
            <label className="produccion-label">Cantidad</label>
            <input
              type="number"
              min="1"
              className="produccion-input"
              value={linea.cantidad}
              onChange={(e) => actualizarLineaStock(indice, "cantidad", e.target.value)}
            />
          </div>
          {SECCIONES_POR_TIPO_PRODUCTO[tipoProducto] && (
            <div>
              <label className="produccion-label">¿Qué es?</label>
              <select
                className="produccion-input"
                value={linea.lisa ? "lisa" : "pieza"}
                onChange={(e) => actualizarLineaStock(indice, "lisa", e.target.value === "lisa")}
              >
                <option value="pieza">{NOMBRE_POR_TIPO_PRODUCTO[tipoProducto] === "flanche" ? "Flanches" : "Caballetes"}</option>
                <option value="lisa">Lámina lisa</option>
              </select>
            </div>
          )}
          {(!SECCIONES_POR_TIPO_PRODUCTO[tipoProducto] || linea.lisa) && (
            <div>
              <label className="produccion-label">Medida (m por unidad)</label>
              <input
                type="number"
                min="0"
                step="any"
                inputMode="decimal"
                className="produccion-input"
                placeholder="Ej. 6"
                value={linea.metros ?? ""}
                onChange={(e) => actualizarLineaStock(indice, "metros", e.target.value)}
              />
            </div>
          )}
          {tipoProducto === "teja" && !linea.lisaPara && !linea.lisa && (
            <div>
              <label className="produccion-label" htmlFor={`stock-modelo-${indice}`}>Modelo de la teja</label>
              <input
                id={`stock-modelo-${indice}`}
                type="text"
                className="produccion-input"
                list="stock-modelos-teja"
                placeholder="Ej. ARQUITECTONICA"
                value={linea.modelo ?? modelo}
                onChange={(e) => actualizarLineaStock(indice, "modelo", e.target.value)}
                onBlur={() => { const actual = linea.modelo ?? modelo; if (actual.trim()) actualizarLineaStock(indice, "modelo", normalizarModeloTeja(actual)); }}
              />
            </div>
          )}
          <div>
            <label className="produccion-label">Calidad</label>
            <select
              className="produccion-input"
              value={linea.calidad}
              onChange={(e) => actualizarLineaStock(indice, "calidad", e.target.value)}
            >
              <option value="primera">Primera</option>
              <option value="segunda">Segunda</option>
            </select>
          </div>
          {rollosSeleccionados.length > 1 && (
            <div>
              <label className="produccion-label">Salió del rollo</label>
              <select
                className="produccion-input"
                value={linea.rolloId ?? ""}
                onChange={(e) => actualizarLineaStock(indice, "rolloId", e.target.value)}
              >
                <option value="">Escoge el rollo...</option>
                {rollosSeleccionados.map(({ rollo }) => (
                  <option key={rollo.id} value={rollo.id}>
                    {kilosDelRollo(rollo.pesoNeto) != null ? `${kilosDelRollo(rollo.pesoNeto).toLocaleString("es-CO")} kg · ` : ""}{rollo.identificadorRollo}
                  </option>
                ))}
              </select>
            </div>
          )}
          {linea.calidad === "segunda" && (
            <div>
              <label className="produccion-label">Motivo / descripción del defecto</label>
              <input
                type="text"
                className="produccion-input"
                placeholder='Ej. "Tiene un rayón en la superficie."'
                value={linea.motivoSegunda}
                onChange={(e) => actualizarLineaStock(indice, "motivoSegunda", e.target.value)}
              />
            </div>
          )}
          {/* Una teja de Segunda puede ser lámina lisa (sin el perfil de la teja):
              se usa para caballetes o flanches y entra como esos pedazos. */}
          {!SECCIONES_POR_TIPO_PRODUCTO[tipoProducto] && tipoProducto !== "lamina_lisa" && (
            <div>
              <label className="produccion-label">¿Qué es?</label>
              <select
                className="produccion-input"
                value={linea.lisa || linea.lisaPara ? "lisa" : "teja"}
                onChange={(e) => {
                  actualizarLineaStock(indice, "lisa", e.target.value === "lisa");
                  actualizarLineaStock(indice, "lisaPara", "");
                }}
              >
                <option value="teja">Teja (como la producción)</option>
                <option value="lisa">Lámina lisa</option>
              </select>
            </div>
          )}
          {!SECCIONES_POR_TIPO_PRODUCTO[tipoProducto] && tipoProducto !== "lamina_lisa" && (linea.lisa || linea.lisaPara) && (
            <div>
              <label className="produccion-label">¿Qué se hace?</label>
              <select
                className="produccion-input"
                value={linea.lisaPara || "dejar"}
                onChange={(e) => {
                  actualizarLineaStock(indice, "lisa", e.target.value === "dejar");
                  actualizarLineaStock(indice, "lisaPara", e.target.value === "dejar" ? "" : e.target.value);
                }}
              >
                <option value="dejar">Dejar como lámina lisa</option>
                <option value="caballete">Convertir en caballetes</option>
                <option value="flanche">Convertir en flanches</option>
              </select>
            </div>
          )}
          {!SECCIONES_POR_TIPO_PRODUCTO[tipoProducto] && tipoProducto !== "lamina_lisa" && linea.lisaPara && (
            <>
              <div>
                <label className="produccion-label">¿Cuántos pedazos salen?</label>
                <input
                  type="number"
                  min="1"
                  step="1"
                  className="produccion-input"
                  placeholder="Ej. 3"
                  value={linea.piezas ?? ""}
                  onChange={(e) => actualizarLineaStock(indice, "piezas", e.target.value)}
                />
              </div>
              <div>
                <label className="produccion-label">Medida de cada pedazo (m)</label>
                <input
                  type="number"
                  min="0"
                  step="any"
                  inputMode="decimal"
                  className="produccion-input"
                  placeholder="Ej. 3"
                  value={linea.metrosPieza ?? ""}
                  onChange={(e) => actualizarLineaStock(indice, "metrosPieza", e.target.value)}
                />
              </div>
              <div>
                <label className="produccion-label">Calidad de los pedazos</label>
                <select
                  className="produccion-input"
                  value={linea.calidadPiezas || "segunda"}
                  onChange={(e) => actualizarLineaStock(indice, "calidadPiezas", e.target.value)}
                >
                  <option value="primera">Primera</option>
                  <option value="segunda">Segunda</option>
                </select>
              </div>
              <p className="produccion-texto-ayuda" style={{ gridColumn: "1 / -1", margin: 0 }}>
                {deMaquila ? "Se le entregan al cliente como" : "Entran al inventario como"} {Number(linea.piezas) > 0 ? linea.piezas : "los"}{" "}
                {linea.lisaPara === "flanche" ? "flanches" : "caballetes"}
                {Number(linea.metrosPieza) > 0 ? ` de ${String(linea.metrosPieza).replace(".", ",")} m` : ""}, no como teja.
              </p>
            </>
          )}
          <div>
            <button type="button" className="produccion-boton-secundario" onClick={() => quitarLineaStock(indice)}>
              Quitar
            </button>
          </div>
        </div>
      ))}

      {tipoProducto === "teja" && (
        <datalist id="stock-modelos-teja">
          {Object.keys(MODELOS_TEJA).map((nombre) => <option key={nombre} value={nombre} />)}
        </datalist>
      )}

      <button
        type="button"
        className="produccion-boton-secundario"
        style={{ marginTop: "0.85rem" }}
        onClick={agregarLineaStock}
      >
        {deMaquila ? "+ Agregar línea" : "+ Agregar línea de stock"}
      </button>
    </section>
  );
}

export default PanelStockAdicionalProduccion;
