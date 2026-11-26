// Pantalla de acceso.

import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'

import { errorMessage } from '../shell/errors.ts'
import { LogoMark } from '../shell/icons.tsx'
import { useAuth } from './AuthContext.tsx'
import './LoginPage.css'

export default function LoginPage() {
  const { login, notice, loadError, retry } = useAuth()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  // Campos que el aviso de error señala (aria-invalid) para que lo lea el lector de pantalla.
  const [invalid, setInvalid] = useState({ email: false, password: false })
  const emailRef = useRef<HTMLInputElement>(null)
  const passwordRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    emailRef.current?.focus()
  }, [])

  // Pestaña del navegador (la carcasa pone la suya al entrar).
  useEffect(() => {
    document.title = 'Entrar · Flowner'
  }, [])

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (sending) return
    if (!email.trim() || !password) {
      setError('Escribe tu correo y tu contraseña.')
      setInvalid({ email: !email.trim(), password: !password })
      // El foco va al primer campo que falta.
      ;(email.trim() ? passwordRef : emailRef).current?.focus()
      return
    }
    setSending(true)
    setError(null)
    setInvalid({ email: false, password: false })
    try {
      await login(email.trim(), password)
    } catch (fallo) {
      setError(errorMessage(fallo))
      setInvalid({ email: false, password: true })
      setPassword('')
      setSending(false)
      // Los campos no se deshabilitan al enviar (el foco caería al <body>): tras el error, la
      // persona vuelve directamente a la contraseña.
      passwordRef.current?.focus()
    }
  }

  return (
    <main className="auth-page">
      <form className="card auth-card" onSubmit={submit} noValidate aria-busy={sending}>
        <LogoMark className="auth-logo" width={44} height={44} />
        <h1 className="auth-title">Entrar a Flowner</h1>
        <p className="hint">Plan de trabajo del equipo de desarrollo.</p>

        {notice && (
          <p role="alert" className="auth-notice">
            {notice}
          </p>
        )}

        {loadError && (
          <div role="alert" className="auth-load-error">
            <p className="error-text">{loadError}</p>
            <button type="button" className="btn" onClick={retry}>
              Reintentar
            </button>
          </div>
        )}

        <div className="field">
          <label htmlFor="auth-email">Correo</label>
          <input
            ref={emailRef}
            id="auth-email"
            className="input"
            type="email"
            autoComplete="username"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            readOnly={sending}
            aria-invalid={invalid.email ? true : undefined}
            aria-describedby={invalid.email && error ? 'auth-error' : undefined}
          />
        </div>
        <div className="field">
          <label htmlFor="auth-password">Contraseña</label>
          <input
            ref={passwordRef}
            id="auth-password"
            className="input"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            readOnly={sending}
            aria-invalid={invalid.password ? true : undefined}
            aria-describedby={invalid.password && error ? 'auth-error' : undefined}
          />
        </div>

        {error && (
          <p id="auth-error" role="alert" className="error-text">
            {error}
          </p>
        )}

        {/* aria-disabled y no disabled: un botón deshabilitado pierde el foco; `submit` ya ignora el
            segundo envío mientras `sending`. */}
        <button type="submit" className="btn btn-primary auth-submit" aria-disabled={sending}>
          Entrar
        </button>
        {sending && (
          <p role="status" className="hint">
            Entrando…
          </p>
        )}
      </form>
    </main>
  )
}
