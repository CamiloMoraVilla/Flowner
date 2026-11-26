import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

import { setCsrfToken, setUnauthorizedHandler } from '../api/client.ts'

// Cada prueba parte limpia: sin componentes montados, sin token CSRF y sin gancho de 401.
afterEach(() => {
  cleanup()
  setCsrfToken(null)
  setUnauthorizedHandler(null)
})
