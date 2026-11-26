# Revisión completa: pruebas, estilo y seguridad del backend y el frontend.
# Un hito no se da por terminado si este script falla.
$ErrorActionPreference = 'Stop'
$raiz = Split-Path -Parent $PSScriptRoot
$python = Join-Path $raiz 'backend\.venv\Scripts\python.exe'

# Avisos de npm audit aceptados de forma explícita. Cada uno está explicado en
# docs/excepciones-seguridad.md. Si aparece cualquier otro aviso, el script falla.
$avisosAceptados = @('GHSA-fc5q-39xc-vjpf')

function Paso($nombre, [scriptblock]$comando) {
    Write-Host "== $nombre" -ForegroundColor Cyan
    & $comando
    if ($LASTEXITCODE -ne 0) { throw "Falló: $nombre" }
}

# Auditoría completa de npm (incluye herramientas de desarrollo): falla solo con avisos que no
# estén en la lista de aceptados, y muestra los aceptados para que no se olviden.
function Auditoria-NpmCompleta {
    Write-Host '== npm audit (todo, con excepciones documentadas)' -ForegroundColor Cyan
    $texto = (& npm audit --json 2>$null) -join "`n"
    $resultado = $texto | ConvertFrom-Json
    $encontrados = @()
    foreach ($propiedad in $resultado.vulnerabilities.PSObject.Properties) {
        foreach ($via in $propiedad.Value.via) {
            if ($via -isnot [string] -and $via.url) { $encontrados += ($via.url -split '/')[-1] }
        }
    }
    $encontrados = @($encontrados | Sort-Object -Unique)
    $nuevos = @($encontrados | Where-Object { $_ -notin $avisosAceptados })
    foreach ($id in ($encontrados | Where-Object { $_ -in $avisosAceptados })) {
        Write-Host "   Aviso aceptado (ver docs/excepciones-seguridad.md): $id" -ForegroundColor Yellow
    }
    if ($nuevos.Count -gt 0) {
        throw "Falló: npm audit tiene avisos sin aceptar: $($nuevos -join ', ')"
    }
    Write-Host '   Sin avisos nuevos.'
}

Push-Location (Join-Path $raiz 'backend')
try {
    Paso 'pytest' { & $python -m pytest -q }
    Paso 'ruff (estilo)' { & $python -m ruff check . --exclude .venv }
    Paso 'ruff (formato)' { & $python -m ruff format --check . --exclude .venv }
    Paso 'bandit (seguridad del código)' { & $python -m bandit -q -r app -c pyproject.toml }
    Paso 'pip-audit (dependencias)' { & $python -m pip_audit -r requirements.txt }
} finally { Pop-Location }

Push-Location (Join-Path $raiz 'frontend')
try {
    Paso 'frontend: lint' { npm run lint }
    Paso 'frontend: pruebas' { npm test }
    Paso 'frontend: build' { npm run build }
    # Lo que se entrega al navegador: debe estar siempre limpio, sin excepciones.
    Paso 'npm audit (producción)' { npm audit --omit=dev }
    Auditoria-NpmCompleta
} finally { Pop-Location }

Write-Host 'Todo en orden.' -ForegroundColor Green
# Que el código de salida no dependa del último comando externo (npm audit sale con 1 si hay avisos aceptados).
exit 0
