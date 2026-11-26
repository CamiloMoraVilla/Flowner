import { describe, expect, it } from 'vitest'

import {
  dayNumber,
  formatDateLong,
  formatDateShort,
  formatDayMonth,
  formatMonthYear,
  formatRange,
  weekdayLetter,
} from './dates.ts'
import { businessDays, dueSoonLabel, kindLong, kindShort, STATUS_LABEL } from './labels.ts'

describe('formato de fechas', () => {
  it('fecha larga en español sin coma', () => {
    expect(formatDateLong('2026-11-18')).toBe('miércoles 18 de noviembre de 2026')
    expect(formatDateLong('2026-11-01')).toBe('domingo 1 de noviembre de 2026')
  })

  it('formatea el día exacto sin corrimientos por la medianoche UTC (fechas de borde de año)', () => {
    expect(formatDateShort('2027-01-01')).toBe('1 ene 2027')
    expect(dayNumber('2026-12-31')).toBe('31')
  })

  it('fecha corta, día y mes, y mes largo', () => {
    expect(formatDateShort('2026-11-18')).toBe('18 nov 2026')
    expect(formatDayMonth('2026-11-18')).toBe('18 nov')
    expect(formatMonthYear('2026-11-18')).toBe('noviembre de 2026')
  })

  it('rangos con el año solo donde hace falta', () => {
    expect(formatRange('2026-11-18', '2026-11-25')).toBe('18 nov – 25 nov 2026')
    expect(formatRange('2026-12-28', '2027-01-04')).toBe('28 dic 2026 – 4 ene 2027')
    expect(formatRange('2026-11-18', '2026-11-18')).toBe('18 nov 2026')
  })

  it('letras de la semana desde el día que manda el backend', () => {
    expect([0, 1, 2, 3, 4, 5, 6].map(weekdayLetter).join('')).toBe('LMXJVSD')
    expect(weekdayLetter(9)).toBe('')
  })
})

describe('etiquetas', () => {
  it('estados en español', () => {
    expect(STATUS_LABEL.in_progress).toBe('En desarrollo')
    expect(STATUS_LABEL.testing).toBe('En pruebas')
  })

  it('días hábiles en singular y plural', () => {
    expect(businessDays(1)).toBe('1 día hábil')
    expect(businessDays(6)).toBe('6 días hábiles')
    expect(businessDays(0)).toBe('0 días hábiles')
  })

  it('tipo de tarea corto y largo', () => {
    expect(kindShort({ type: 'bot', category: 2, fix_days: null })).toBe('cat. 2')
    expect(kindShort({ type: 'migration', category: 2, fix_days: null })).toBe('Mig. · cat. 2')
    expect(kindShort({ type: 'fix', category: null, fix_days: 4 })).toBe('Fix · 4 d')
    expect(kindLong({ type: 'bot', category: 2, fix_days: null })).toBe('Bot · Categoría 2')
    expect(kindLong({ type: 'migration', category: 2, fix_days: null })).toBe('Migración · Categoría 2')
    expect(kindLong({ type: 'fix', category: null, fix_days: 1 })).toBe('Fix de 1 día hábil')
  })
})

describe('plazo del aviso «Tareas por vencer»', () => {
  const due = (business_days_left: number | null) =>
    dueSoonLabel({ state: 'due', business_days_left, overdue_business_days: null })
  const late = (overdue_business_days: number | null) =>
    dueSoonLabel({ state: 'overdue', business_days_left: null, overdue_business_days })

  it('dice el plazo con texto a partir de lo que manda el backend', () => {
    expect(due(0)).toBe('Vence hoy')
    expect(due(1)).toBe('Vence en 1 día hábil')
    expect(due(2)).toBe('Vence en 2 días hábiles')
    expect(late(1)).toBe('Atrasada 1 día hábil')
    expect(late(5)).toBe('Atrasada 5 días hábiles')
  })

  it('atrasada sin días hábiles de atraso (0) dice solo «Atrasada», sin número', () => {
    expect(late(0)).toBe('Atrasada')
    expect(late(0)).not.toMatch(/\d/)
  })

  it('un dato que falta no inventa días', () => {
    expect(due(null)).toBe('Vence pronto')
    expect(late(null)).toBe('Atrasada')
  })
})
