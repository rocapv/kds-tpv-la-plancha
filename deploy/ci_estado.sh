#!/usr/bin/env bash
# ¿Cómo le fue a este commit en el servidor de integración? (mejora 18)
#
# Imprime una sola palabra y sale con 0 siempre: quien decide qué hacer con la respuesta es
# `desplegar.sh`, no este guion.
#
#   exito         las pruebas pasaron para este commit
#   fallo         fallaron
#   en_marcha     todavía se están ejecutando
#   desconocido   no se ha podido saber (sin red, sin repositorio configurado, sin `gh`)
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
TESTIGO="${KDS_CI_TOKEN:-${GITHUB_TOKEN:-}}"
if [ -n "$TESTIGO" ] && [ -n "$REPO" ] && command -v curl >/dev/null 2>&1; then
  salida="$(curl -sS -H "Authorization: Bearer $TESTIGO" \
                 -H "Accept: application/vnd.github+json" \
                 "https://api.github.com/repos/$REPO/commits/$COMMIT/check-runs" 2>/dev/null || true)"
  case "$salida" in
    *'"conclusion": "failure"'*|*'"conclusion":"failure"'*) echo fallo;     exit 0 ;;
    *'"status": "completed"'*|*'"status":"completed"'*)     echo exito;     exit 0 ;;
    *'"total_count": 0'*|*'"total_count":0'*)               ;;   # sin ejecuciones: se sigue abajo
    *'"check_runs"'*)                                       echo en_marcha; exit 0 ;;
  esac
fi

# ── 3 · El fichero local ────────────────────────────────────────────────────
# Formato de una línea: «<commit> <exito|fallo> <fecha ISO>». Lo escribe quien corre las pruebas.
if [ -f "$MARCA" ]; then
  read -r marcado resultado _ < "$MARCA" || true
  if [ "${marcado:-}" = "$COMMIT" ]; then
    case "${resultado:-}" in
      exito|fallo) echo "$resultado"; exit 0 ;;
    esac
  fi
fi

echo desconocido
