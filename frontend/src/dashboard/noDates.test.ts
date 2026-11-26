// Guarda: el frontend nunca calcula fechas. Los archivos del dashboard y de las tareas cerradas no
// pueden crear objetos `Date` (solo `format/dates.ts` lo hace, para dar formato).

import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return sources(path)
    return /\.(ts|tsx)$/.test(name) && !/\.test\.(ts|tsx)$/.test(name) ? [path] : []
  })
}

const FORBIDDEN = /\bnew\s+Date\b|\bDate\s*\(|\bDate\.(now|parse|UTC)\b|\bgetTime\s*\(|\.setDate\s*\(|\.getDate\s*\(/

describe('el dashboard, las tareas cerradas y el aviso de tareas por vencer no calculan fechas', () => {
  const root = join(process.cwd(), 'src')
  const aviso = ['DueSoonToast.tsx', 'useDueSoon.ts', 'dueSoonSeen.ts', 'dueSoonFixtures.ts'].map((name) =>
    join(root, 'shell', name),
  )
  const files = [...sources(join(root, 'dashboard')), ...sources(join(root, 'closed')), ...aviso]

  it('hay archivos que revisar', () => {
    expect(files.length).toBeGreaterThan(8)
  })

  it.each(files.map((file) => [file.slice(root.length + 1).replaceAll('\\', '/'), file]))(
    '%s no crea ni opera con Date',
    (_name, file) => {
      const text = readFileSync(file, 'utf8')
        // Los comentarios pueden mencionar Date.
        .replace(/\/\*[\s\S]*?\*\//g, '')
        .replace(/^\s*\/\/.*$/gm, '')
      expect(FORBIDDEN.test(text)).toBe(false)
    },
  )
})
