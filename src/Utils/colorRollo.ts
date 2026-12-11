const colores: Record<string, string> = {
  azul: "azul", blanco: "blanco", negro: "negro", rojo: "rojo", verde: "verde",
  amarillo: "amarillo", gris: "gris", plata: "plata", natural: "natural",
};

export function claseColorMaterial(color: unknown): string {
  const normalizado = String(color || "")
    .trim()
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "");

  // "AZUL 5005", "rojo teja": la primera palabra que sea un color (el RAL o lo demás no cuenta).
  return colores[normalizado] || normalizado.split(/[^a-z]+/).map((palabra) => colores[palabra]).find(Boolean) || "otro";
}
