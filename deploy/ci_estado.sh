#!/usr/bin/env bash
# ¿Cómo le fue a este commit en el servidor de integración? (mejora 18)
#
# Imprime una sola palabra y sale con 0 siempre: quien decide qué hacer con la respuesta es
# `desplegar.sh`, no este guion.
#
#   exito         las pruebas pasaron para este commit EN EL SERVIDOR DE INTEGRACIÓN
#   fallo         fallaron
#   en_marcha     todavía se están ejecutando
#   local         pasaron AQUÍ, en esta máquina, y de integración continua no se sabe nada
#   desconocido   no se ha podido saber (sin red, sin repositorio configurado, sin `gh`)
#
# `local` y `exito` son cosas distintas a propósito, y esto es el meollo: un despliegue anterior deja
# apuntado en `deploy/.ultima_ejecucion` que las pruebas pasaron en esta máquina, y si eso contara
# como éxito de integración continua, el segundo despliegue del mismo commit **se aprobaría a sí
# mismo** con la fuerza de una ejecución local. Que es exactamente «el verde que nadie más podía
# reproducir» contra el que argumenta la cabecera de `desplegar.sh`. Así que se distingue «me lo dijo
# el servidor» de «me lo dije yo», y quien decide qué hacer con cada cosa es `desplegar.sh`.
#
# De dónde sale la respuesta, en este orden:
#
#   1. `gh`, si está instalado y con sesión. Es lo normal en la Pecera.
#   2. La API de GitHub con `curl`, si hay testigo en `KDS_CI_TOKEN` o `GITHUB_TOKEN`.
#   3. Un fichero local de resultados, `deploy/.ultima_ejecucion`, que escribe quien corre las
#      pruebas a mano. Sirve para un local sin internet, que es el caso de más de un bar.
#
# Y lo que NO hace: inventarse un «exito». Si no se puede saber, dice `desconocido`, y es
# `desplegar.sh` quien se niega. Un guion de despliegue que ante la duda sigue adelante no es una
# red de seguridad, es una red de seguridad falsa, que es peor.
set -uo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# El commit: el del argumento, el de `KDS_CI_COMMIT`, o el del repositorio. La variable existe
# porque un despliegue no siempre sale de un clon —se puede desplegar desde un paquete sin `.git`—
# y en ese caso, sin ella, esto contestaría `desconocido` SIEMPRE y el despliegue no saldría nunca.
COMMIT="${1:-${KDS_CI_COMMIT:-$(git -C "$RAIZ" rev-parse HEAD 2>/dev/null || echo "")}}"
REPO="${KDS_CI_REPO:-}"
MARCA="$RAIZ/deploy/.ultima_ejecucion"

[ -n "$COMMIT" ] || { echo desconocido; exit 0; }

# ── 1 · gh ──────────────────────────────────────────────────────────────────
if command -v gh >/dev/null 2>&1; then
  args=(run list --commit "$COMMIT" --limit 1 --json status,conclusion)
  [ -n "$REPO" ] && args+=(--repo "$REPO")
  salida="$(gh "${args[@]}" 2>/dev/null || true)"
  if [ -n "$salida" ] && [ "$salida" != "[]" ]; then
    case "$salida" in
      *'"conclusion":"success"'*)  echo exito;     exit 0 ;;
      *'"status":"completed"'*)    echo fallo;     exit 0 ;;
      *)                           echo en_marcha; exit 0 ;;
    esac
  fi
fi

# ── 2 · La API, con testigo ─────────────────────────────────────────────────
# OJO con el orden de estos patrones, que aquí hubo un fallo grave: la versión anterior buscaba
# `"failure"` y, si no lo encontraba, daba por **éxito** cualquier ejecución completada. O sea que
# una ejecución `cancelled`, `timed_out`, `action_required` o `neutral` abría la puerta del
# despliegue. Y era peor de lo que parece: en la Pecera no hay `gh`, así que este camino no es el
# respaldo, es EL camino en cuanto alguien configure el testigo.
#
# Ahora se hace al revés, que es la única forma segura de leer esto: **solo `success` es éxito**.
# Cualquier otra conclusión es fallo, y lo que no tiene conclusión todavía está en marcha. Es lo
# mismo que hace la rama de `gh` de arriba, que estaba bien desde el principio.
TESTIGO="${KDS_CI_TOKEN:-${GITHUB_TOKEN:-}}"
if [ -n "$TESTIGO" ] && [ -n "$REPO" ] && command -v curl >/dev/null 2>&1; then
  salida="$(curl -sS -H "Authorization: Bearer $TESTIGO" \
                 -H "Accept: application/vnd.github+json" \
                 "https://api.github.com/repos/$REPO/commits/$COMMIT/check-runs" 2>/dev/null || true)"
  case "$salida" in
    *'"total_count": 0'*|*'"total_count":0'*) ;;       # sin ejecuciones: se sigue abajo
    *'"check_runs"'*)
      # ¿Hay alguna conclusión que NO sea success? Entonces fallo, sin mirar más.
      otras="$(printf '%s' "$salida" | tr -d ' ' | grep -o '"conclusion":"[a-z_]*"' \
               | grep -v '"conclusion":"success"' | grep -v '"conclusion":"null"' || true)"
      if [ -n "$otras" ]; then echo fallo; exit 0; fi
      # ¿Queda alguna sin terminar? Entonces todavía está en marcha.
      if printf '%s' "$salida" | tr -d ' ' | grep -q '"status":"\(queued\|in_progress\|pending\|waiting\)"'
      then echo en_marcha; exit 0; fi
      # Todas terminadas y todas con éxito.
      if printf '%s' "$salida" | tr -d ' ' | grep -q '"conclusion":"success"'
      then echo exito; exit 0; fi
      echo en_marcha; exit 0 ;;
  esac
fi

# ── 3 · El fichero local ────────────────────────────────────────────────────
# Formato de una línea: «<commit> <exito|fallo> <fecha ISO>». Lo escribe quien corre las pruebas.
if [ -f "$MARCA" ]; then
  read -r marcado resultado _ < "$MARCA" || true
  if [ "${marcado:-}" = "$COMMIT" ]; then
    case "${resultado:-}" in
      exito) echo local; exit 0 ;;     # pasaron aquí: NO es un éxito de integración continua
      fallo) echo fallo; exit 0 ;;     # fallaron aquí: eso sí vale como fallo, venga de donde venga
    esac
  fi
fi

echo desconocido
