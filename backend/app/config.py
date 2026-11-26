from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Raíz del proyecto (la carpeta que contiene `backend/`, `frontend/`, `certs/` y `logs/`).
PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Configuración de la app, leída de variables de entorno o del archivo .env."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    # Seguro por defecto: si falta APP_ENV (por ejemplo, un .env perdido tras restaurar una copia)
    # la app arranca como producción: cookie `Secure` y sin documentación pública de la API.
    # En desarrollo se fija APP_ENV=development en `backend/.env` (modelo en `.env.example`).
    app_env: str = "production"
    database_url: str = "sqlite:///./flowner.db"

    # Sesiones: se cierran tras 2 horas sin actividad y a las 12 horas aunque haya actividad.
    session_idle_minutes: int = 120
    session_absolute_hours: int = 12

    # Intentos fallidos de inicio de sesión permitidos dentro de la ventana: por pareja (correo,
    # dirección), por dirección (mayor: si la VPN presenta a todos con la misma, unos pocos errores
    # de tecleo no deben dejar fuera a todo el equipo) y un techo por correo entre todas las
    # direcciones (frena un ataque repartido sin dejar que una sola dirección bloquee a un
    # compañero: ver `services/login_throttle.py`).
    login_max_attempts: int = 5
    login_max_attempts_per_ip: int = 20
    login_max_attempts_per_email: int = 30
    login_window_minutes: int = 15

    # Servidor de producción (HTTPS directo con uvicorn, sin proxy). `bind_host` debe ser una IP
    # concreta (la de la interfaz VPN), nunca `0.0.0.0` ni `::`: `app.ops.preflight` lo exige.
    bind_host: str = "127.0.0.1"
    port: int = Field(default=8443, ge=1, le=65535)
    tls_cert_file: Path = PROJECT_ROOT / "certs" / "server.crt"
    tls_key_file: Path = PROJECT_ROOT / "certs" / "server.key"
    # Interfaz compilada (`npm run build`) que sirve la app de producción en `/`.
    web_dir: Path = PROJECT_ROOT / "frontend" / "dist"
    log_dir: Path = PROJECT_ROOT / "logs"

    # Peticiones por usuario y minuto; 0 lo desactiva. En desarrollo y pruebas solo se aplica si
    # la variable está fijada de forma explícita (ver `rate_limit_is_explicit`).
    rate_limit_per_minute: int = Field(default=300, ge=0)
    # Sesiones abiertas a la vez por usuario; al abrir una más se cierra la menos reciente.
    max_sessions_per_user: int = Field(default=10, ge=1)

    @property
    def rate_limit_is_explicit(self) -> bool:
        return "rate_limit_per_minute" in self.model_fields_set

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"


settings = Settings()
