// Formato de fechas para mostrar. ÚNICO lugar del frontend que crea objetos `Date`.
//
// Regla del proyecto: el frontend nunca calcula fechas (fin de tarea, días hábiles, navegación):
// todo eso lo devuelve el backend. Aquí solo se les da formato en español, sin sumar ni restar días
// y sin depender de la zona horaria del navegador (las fechas «AAAA-MM-DD» se leen como UTC).

const larga = new Intl.DateTimeFormat('es-CO', {
  weekday: 'long',
  day: 'numeric',
  month: 'long',
  year: 'numeric',
  timeZone: 'UTC',
})
const corta = new Intl.DateTimeFormat('es-CO', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  timeZone: 'UTC',
})
const diaMes = new Intl.DateTimeFormat('es-CO', { day: 'numeric', month: 'short', timeZone: 'UTC' })
const soloDia = new Intl.DateTimeFormat('es-CO', { day: 'numeric', timeZone: 'UTC' })
const mesLargo = new Intl.DateTimeFormat('es-CO', { month: 'long', year: 'numeric', timeZone: 'UTC' })

function utc(iso: string): Date {
  return new Date(`${iso}T00:00:00Z`)
}

function sinPunto(texto: string): string {
  return texto.replaceAll('.', '').replaceAll(',', '')
}

/** Arma «18 nov» o «18 nov 2026» con las partes del formato, sin los «de» que pone es-CO. */
function compacta(formato: Intl.DateTimeFormat, fecha: Date): string {
  const partes = formato.formatToParts(fecha)
  const valor = (tipo: Intl.DateTimeFormatPartTypes) =>
    sinPunto(partes.find((parte) => parte.type === tipo)?.value ?? '')
  return [valor('day'), valor('month'), valor('year')].filter(Boolean).join(' ')
}

/** «miércoles 18 de noviembre de 2026» */
export function formatDateLong(iso: string): string {
  return larga.format(utc(iso)).replaceAll(',', '')
}

/** «18 nov 2026» */
export function formatDateShort(iso: string): string {
  return compacta(corta, utc(iso))
}

/** «18 nov» (sin año), para rangos dentro del mismo año. */
export function formatDayMonth(iso: string): string {
  return compacta(diaMes, utc(iso))
}

/** «18» */
export function dayNumber(iso: string): string {
  return soloDia.format(utc(iso))
}

/** «noviembre de 2026» */
export function formatMonthYear(iso: string): string {
  return mesLargo.format(utc(iso))
}

const LETRAS = ['L', 'M', 'X', 'J', 'V', 'S', 'D']

/** Letra del día de la semana a partir de `weekday` del backend (0 = lunes … 6 = domingo). */
export function weekdayLetter(weekday: number): string {
  return LETRAS[weekday] ?? ''
}

/** «18 nov – 25 nov 2026» (o con años distintos en cada extremo). */
export function formatRange(desde: string, hasta: string): string {
  if (desde === hasta) return formatDateShort(desde)
  const mismoAnio = desde.slice(0, 4) === hasta.slice(0, 4)
  return mismoAnio
    ? `${formatDayMonth(desde)} – ${formatDateShort(hasta)}`
    : `${formatDateShort(desde)} – ${formatDateShort(hasta)}`
}
