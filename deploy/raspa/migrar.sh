#!/usr/bin/env bash
# Aplica las ampliaciones de backend/sql/ que todavía no estén puestas en esta base.
#
# La regla del proyecto es que cada cambio del esquema es un fichero numerado nuevo, nunca una
# edición del anterior. Aquí se lleva la cuenta en una tabla `migraciones`: lo que ya está
# apuntado no se vuelve a ejecutar.
#
# DOS FICHEROS NO SE APLICAN NUNCA de forma automática:
#   · 01_schema.sql  →  empieza con DROP TABLE. Ejecutarlo sería borrar el servicio del día.
#   · 02_seed.sql    →  son datos de ejemplo; en un local de verdad no pintan nada.
# La primera vez que corre, en una base que ya existe, se limita a APUNTAR lo que hay como ya
# aplicado: si no, creería que tiene que instalar el sistema entero encima de él mismo.
#
# Qué base y por qué socket, en `deploy/entorno.sh`: aquí no hay ninguna ruta escrita a mano.
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/entorno.sh"
DIR="$KDS_RAIZ"
BD="$KDS_DB_NAME"
MARIADB=("${KDS_MARIADB[@]}" "$BD")

# Desde la mejora 19 la cuenta la lleva `app/migraciones.py`, que es el mismo trabajo con tres cosas
# que aquí no había: una tabla con la HUELLA del contenido —así se sabe si una migración ya aplicada
# ha cambiado, que es lo que más falta ha hecho en este proyecto—, un orden estable pese al número 11
# duplicado, y pruebas sobre una base vacía Y sobre una ya migrada. Este guion se queda como la
# puerta de entrada de siempre: lo que aporta es saber qué base y por qué socket, que sale de
# `entorno.sh` y no de aquí.
#
# La tabla vieja `migraciones` NO se borra: sus filas se importan a `esquema_version` y se deja
# estar, porque es el único registro de cuándo se aplicó cada cosa en el local que está en marcha.
# Esas filas entran sin huella y se SELLAN con el contenido de hoy en la primera pasada que aplique;
# lo que eso significa (y lo que no) está en `app/migraciones.py`, en `sellar_las_de_antes`.
#
# CÓDIGO DE SALIDA, que es lo que mira quien llama: **distinto de 0 si alguna migración ya aplicada
# tiene el fichero cambiado**, se esté mirando (`--mirar`) o aplicando. `actualizar.sh` hace
# `migrar.sh || deshacer`, así que esto es lo que para un despliegue con el esquema descuadrado.
VENV="${KDS_VENV:-$DIR/backend/.venv}"
PY_BIN="$VENV/bin/python"
[ -x "$PY_BIN" ] || PY_BIN="python3"

cd "$DIR/backend"
KDS_DB_NAME="$BD" KDS_DB_SOCKET="${KDS_DB_SOCKET:-}" KDS_DB_USER="${KDS_DB_USER:-}" \
  "$PY_BIN" -m app.migraciones "$@"
