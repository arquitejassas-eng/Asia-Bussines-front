import type { RolloPorRevisar } from "../Componentes/AvisosMerma";
import type { ProductoSinCodigo } from "../Componentes/AvisosProductosSinCodigo";
import type { TrasladoRollo } from "../Componentes/AvisosTrasladosRollos";

export type Sesion = { correo: string; bodegaId: number | null; bodegaNombre: string; rol: string; bodegas?: { id: number; nombre: string }[]; permisos?: string[] };
export type Bodega = { id: number; nombre: string };
export type SolicitudApi = {
  id: number; estado: string; tipo_operacion: string; cantidad: number; producto_codigo: string;
  producto_descripcion: string; rollo_id: number | null; bodega_solicitante_id: number; bodega_propietaria_id: number;
  solicitado_por: string; observaciones: string; fecha: string;
  numero_cotizacion?: string; fecha_aceptada?: string | null; fecha_despachada?: string | null; fecha_recibida?: string | null;
};
export type Producto = {
  // null = material de Admin Inventario, sin repartir a ninguna sede todavía.
  id: number; bodegaId: number | null; codigoImportacion: string; codigo: string; referencia: string; descripcion: string;
  familia: string; calibre: string; entrada: number; stock: number; stockMinimo: number | null; stockSegunda?: number; pesoNeto: number | null;
  rolloId: number | null; identificadorRollo: string; bodegaNombre?: string;
  // Solo filas de rollo del inventario de otra bodega.
  estadoRollo?: string; pesoActualKg?: number | null;
};
export type EnvioItemApi = {
  id: number; rollo_id: number | null; producto_codigo: string | null; descripcion: string; cantidad: number | null;
};
export type EnvioApi = {
  id: number; bodega_destino_id: number; estado: string; enviado_por: string; fecha_envio: string;
  respondido_por: string; fecha_respuesta: string | null; observaciones: string; items: EnvioItemApi[];
};
export type EnvioItem = {
  id: number; rolloId: number | null; productoCodigo: string | null; descripcion: string; cantidad: number | null;
};
export type Envio = {
  id: number; bodegaDestinoId: number; estado: string; enviadoPor: string; fechaEnvio: string;
  respondidoPor: string; fechaRespuesta: string | null; observaciones: string; items: EnvioItem[];
  bodegaDestinoNombre?: string;
};
export type Solicitud = {
  id: number; estado: string; tipoOperacion: string; cantidad: number; productoCodigo: string;
  productoDescripcion: string; rolloId: number | null; bodegaSolicitanteId: number; bodegaSolicitanteNombre: string;
  bodegaPropietariaId: number; bodegaPropietariaNombre: string; solicitadoPor: string;
  observaciones: string; fecha: string;
  // Traslado en pasos: pendiente -> aceptada -> despachada (en camino) -> recibida.
  numeroCotizacion: string; fechaAceptada: string | null; fechaDespachada: string | null; fechaRecibida: string | null;
};
export type UnidadFamilia = { id: number; familia: string; unidad: string; permiteDecimales: boolean };
export type UsuarioApi = { id: number; correo: string; rol: string; bodega_id: number | null; activo: boolean };
export type Usuario = { id: number; correo: string; rol: string; bodegaId: number | null; activo: boolean; bodegasExtraIds?: number[]; permisos?: string[] };
export type AlmacenGlobal = {
  bodegas: Bodega[]; solicitudes: Solicitud[]; envios: Envio[]; unidadesFamilia: UnidadFamilia[];
  // Traslados que esta bodega tiene por despachar o por recibir (campanita).
  trasladosPendientes: Solicitud[]; refrescarTrasladosPendientes: () => Promise<void>;
  enviosProduccionEnCamino?: number;
  // Rollos pedidos entre bodegas que todavía no llegan (solo Admin Inventario).
  trasladosRollos: TrasladoRollo[]; refrescarTrasladosRollos: () => Promise<void>;
  // Productos de producción con código provisional (solo Admin Inventario).
  productosSinCodigo: ProductoSinCodigo[]; refrescarProductosSinCodigo: () => Promise<void>;
  // Rollos terminados con mucha merma, sin revisar (solo Admin Inventario).
  mermaPorRevisar: RolloPorRevisar[]; refrescarMermaPorRevisar: () => Promise<void>;
  unidadPorFamilia: Record<string, string>; decimalesPorFamilia: Record<string, boolean>;
  cargarBodegas: () => Promise<void>; refrescarSolicitudesPendientes: () => Promise<void>;
  refrescarEnviosPendientes: () => Promise<void>; cargarUnidadesFamilia: () => Promise<void>;
  guardarUnidadFamilia: (familia: string, unidad: string, permiteDecimales?: boolean) => Promise<true | string | boolean>;
  mostrarFormularioBodega: boolean; setMostrarFormularioBodega: (valor: boolean) => void;
  nombreBodegaNueva: string; setNombreBodegaNueva: (valor: string) => void;
  guardandoBodega: boolean; errorBodega: string;
  crearBodega: (evento: { preventDefault: () => void }) => Promise<void>;
  eliminarBodega: (bodega: Bodega) => Promise<void>;
  eliminandoBodega: number | null;
  produccionPendienteCount: number; refrescarProduccionPendiente: () => Promise<void>;
  avisosApartados: import("../Componentes/AvisosApartados").AvisosApartados; refrescarApartadosPorEnviar: () => Promise<void>;
  pedirMaterial: import("../Componentes/AvisosPedirMaterial").CotizacionPorPedir[]; refrescarPedirMaterial: () => Promise<void>;
};
