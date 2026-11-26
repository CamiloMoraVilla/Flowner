/** Iniciales (hasta dos) de un nombre: «Ana Desarrolladora» → «AD». */
export function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean)
  if (words.length === 0) return '?'
  const letters = words.length === 1 ? [words[0]] : [words[0], words[words.length - 1]]
  return letters.map((word) => Array.from(word)[0].toUpperCase()).join('')
}
