import { describe, expect, it } from 'vitest'

import { canEditTask, canRegisterTestResult, taskActions } from './permissions.ts'
import { ANA, BRUNO, LEADER, makeTask } from './taskFixtures.ts'

describe('permisos sobre una tarea', () => {
  it('el líder edita la tarea de cualquiera', () => {
    expect(canEditTask(LEADER, makeTask())).toBe(true)
  })

  it('el desarrollador edita solo las suyas', () => {
    expect(canEditTask(ANA, makeTask())).toBe(true)
    expect(canEditTask(BRUNO, makeTask())).toBe(false)
  })

  it('en desarrollo se ofrece editar y pausar, no retomar', () => {
    expect(taskActions(ANA, makeTask({ status: 'in_progress' }))).toEqual({
      edit: true,
      pause: true,
      resume: false,
      sendToTesting: true,
    })
  })

  it('programada solo se edita', () => {
    expect(taskActions(ANA, makeTask({ status: 'scheduled' }))).toEqual({
      edit: true,
      pause: false,
      resume: false,
      sendToTesting: false,
    })
  })

  it('pausada se edita y se retoma', () => {
    expect(taskActions(LEADER, makeTask({ status: 'paused' }))).toEqual({
      edit: true,
      pause: false,
      resume: true,
      sendToTesting: false,
    })
  })

  it('en pruebas se edita (solo textos) pero no se pausa', () => {
    expect(taskActions(ANA, makeTask({ status: 'testing' }))).toEqual({
      edit: true,
      pause: false,
      resume: false,
      sendToTesting: false,
    })
  })

  it('cerrada no ofrece nada', () => {
    expect(taskActions(LEADER, makeTask({ status: 'closed' }))).toEqual({
      edit: false,
      pause: false,
      resume: false,
      sendToTesting: false,
    })
  })

  it('una persona ajena no ve ninguna acción', () => {
    expect(taskActions(BRUNO, makeTask({ status: 'in_progress' }))).toEqual({
      edit: false,
      pause: false,
      resume: false,
      sendToTesting: false,
    })
  })

  it('el líder puede pausar la tarea de otro pero no pasarla a pruebas', () => {
    const acciones = taskActions(LEADER, makeTask({ status: 'in_progress' }))
    expect(acciones.pause).toBe(true)
    expect(acciones.sendToTesting).toBe(false)
  })

  it('el líder que es el responsable sí pasa su propia tarea a pruebas', () => {
    const propia = makeTask({ assignee: { id: LEADER.id, name: LEADER.name } })
    expect(taskActions(LEADER, propia).sendToTesting).toBe(true)
  })

  it('solo el responsable registra el resultado de la prueba', () => {
    expect(canRegisterTestResult(ANA, makeTask())).toBe(true)
    expect(canRegisterTestResult(LEADER, makeTask())).toBe(false)
    expect(canRegisterTestResult(BRUNO, makeTask())).toBe(false)
  })
})
