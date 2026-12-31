#!/usr/bin/env bash
# Restauración de kds_tpv y prueba automática de que la copia sirve.
#
#   restaurar.sh probar              restaura en una BD de prueba y compara filas (no toca la buena)
#   restaurar.sh real --si-de-verdad restaura ENCIMA de la base real (pide confirmación explícita)
#   restaurar.sh descifrar FICH      saca el .sql.gz de una copia cifrada, sin tocar ninguna BD
#
# Una copia que nunca se ha restaurado no es una copia: es un fichero.
#
# ── Copias cifradas ───────────────────────────────────────────────────────────────────────────
# Desde que `copia.sh` cifra con clave pública (ver su cabecera), las copias son ficheros `.cms`:
# un sobre S/MIME con una clave AES-256 de un solo uso envuelta en la clave pública del local.
# Abrirlas exige la clave **privada**, que a propósito **no vive en el equipo del bar**. Así que
# restaurar es ahora una operación que se hace donde está la privada, y eso no es una molestia: es
# justo lo que hace que la copia siga valiendo aunque alguien entre en el servidor.
#
# Si la privada no está, el guion lo dice y para. No intenta nada a medias ni deja una base de
# datos a medio restaurar, que es la peor manera de enterarse.
#
# Variables. Las rutas y el nombre de la base salen de `deploy/entorno.sh`; estas se pueden poner
# por encima:
#   KDS_COPIAS           dónde están las copias   (por defecto $KDS_HOME/copias/$KDS_DB_NAME)
#   KDS_COPIA_CLAVES     carpeta de las claves    (por defecto $KDS_COPIAS/claves)
#   KDS_COPIA_PRIVADA    la clave privada que descifra
set -euo pipefail

# Las rutas salen de `deploy/entorno.sh`, el único sitio donde se declaran (ver la cabecera de
# `copia.sh` para el porqué del `pipefail` apagado mientras se carga).
AQUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -f "$AQUI/entorno.sh" ]; then
  set +o pipefail
  . "$AQUI/entorno.sh"
  set -o pipefail
fi

DESTINO="${KDS_COPIAS:-${KDS_HOME:-$HOME}/copias/${KDS_DB_NAME:-kds_tpv}}"
SOCKET="${KDS_DB_SOCKET:-${KDS_HOME:-$HOME}/.local/share/${KDS_PREFIJO:-kds}-mariadb/kds.sock}"
BD="${KDS_DB_NAME:-kds_tpv}"
BD_PRUEBA="${BD}_prueba"
CLAVES="${KDS_COPIA_CLAVES:-$DESTINO/claves}"
PRIVADA="${KDS_COPIA_PRIVADA:-$CLAVES/privada.pem}"

# Incrementales que no se han podido aplicar. Es global porque lo escribe `restaurar_en` y lo
# tiene que mirar quien decide si la restauración vale: una copia a la que le falta un día de
# binlogs no es una copia correcta aunque el volcado entrara bien.
INC_FALLIDOS=0

cliente() { mariadb --socket="$SOCKET" --skip-ssl "$@"; }
registrar() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$DESTINO/copias.log"; }

# La última completa, esté cifrada o no. Las dos extensiones conviven a propósito: una instalación
# que ya tenía copias en claro sigue pudiendo restaurarlas después de poner el cifrado.
#
# Se recorre con un bucle y no con `ls -t patrón1 patrón2 | head -1`, que es lo que parecía natural
# y está mal: cuando uno de los dos patrones no casa con nada, `ls` termina con código 2, y con
# `pipefail` eso tumba la tubería entera y `set -e` mata el guion antes de llegar a comprobar nada.
# Lo destapó `qa_copias.sh`: con solo copias cifradas, `restaurar.sh` salía con un 2 seco en vez de
# restaurar. Un patrón que no casa no es un error, así que no se trata como tal.
ultima_completa() {
  local mas_nueva="" f
  for f in "$DESTINO/completas/"*.sql.gz.cms "$DESTINO/completas/"*.sql.gz; do
    [ -f "$f" ] || continue
    if [ -z "$mas_nueva" ] || [ "$f" -nt "$mas_nueva" ]; then
      mas_nueva="$f"
    fi
  done
  printf '%s' "$mas_nueva"
}

# Marca de tiempo del nombre: $BD-20261231-0605 a partir de ...sql.gz o de ...sql.gz.cms
sin_extension() {
  local b="${1%.cms}"
  echo "${b%.sql.gz}"
}

exigir_privada() {
  [ -s "$PRIVADA" ] && return 0
  cat >&2 <<FALTA
ERROR: esta copia está cifrada y aquí no está la clave privada.

  esperada en  $PRIVADA

No es un fallo del guion: la privada NO debe vivir en el equipo del bar, que es lo que hace que
una copia robada no se pueda leer. Restaura desde donde la tengas guardada, o tráela con
KDS_COPIA_PRIVADA=/ruta/privada.pem y bórrala al terminar.
FALTA
  exit 3
}

# Vuelca a la salida estándar el contenido de una copia, cifrada o no. Vale igual para el volcado
# (que es SQL) y para un binlog guardado (que son bytes del registro binario): lo que hace es
# deshacer el sobre y el gzip, y lo de dentro ya lo interpreta quien lo recibe por la tubería.
abrir() {
  local f="$1"
  case "$f" in
    *.cms)
      exigir_privada
      openssl cms -decrypt -binary -inform DER -inkey "$PRIVADA" -in "$f" | zcat
      ;;
    *) zcat "$f" ;;
  esac
}

descifrar_suelto() {
  local f="${1:?uso: $0 descifrar FICHERO.cms [SALIDA]}"
  local salida="${2:-${f%.cms}}"
  [ -f "$f" ] || { echo "ERROR: no existe $f" >&2; exit 2; }
  exigir_privada
  openssl cms -decrypt -binary -inform DER -inkey "$PRIVADA" -in "$f" -out "$salida"
  echo "· descifrado en $salida"
}

restaurar_en() {
  local destino_bd="$1" completa
  completa="$(ultima_completa)"
  [ -n "$completa" ] || { echo "ERROR: no hay ninguna copia completa" >&2; exit 2; }
  echo "· copia completa: $(basename "$completa")"
  # La clave se exige AQUÍ, antes de tocar nada, y no dentro de `abrir()`.
  #
  # Esto era un fallo grave y de los que no se ven leyendo: con una copia cifrada y sin la clave
  # privada, `restaurar.sh real --si-de-verdad` llegaba al DROP DATABASE, lo ejecutaba, y solo
  # después `abrir()` descubría que no podía descifrar y salía con un 3. Resultado: la base de
  # producción vacía y la copia sin abrir. Cuarenta y cuatro tablas antes, cero después.
  #
  # La regla que faltaba es sencilla: **no se destruye nada hasta saber que lo que lo va a
  # sustituir se puede leer**. Se comprueba la copia elegida y, si está cifrada y no hay privada,
  # se para antes del DROP.
  case "$completa" in
    *.cms)
      exigir_privada
      echo "· cifrada: se descifra con $PRIVADA"
      ;;
  esac
  cliente -e "DROP DATABASE IF EXISTS \`$destino_bd\`; CREATE DATABASE \`$destino_bd\` CHARACTER SET utf8mb4 COLLATE utf8mb4_spanish_ci"
  abrir "$completa" | cliente "$destino_bd"

  # Y encima, todo lo que pasó después: los binlogs guardados como incrementales.
  local aplicados=0 momento incs=()
  momento="$(sin_extension "$completa").momento"
  # Mismo cuidado que en `ultima_completa`: patrón que no casa, no es error. Y el orden importa,
  # que son registros binarios y se aplican en la secuencia en que se escribieron.
  for inc in "$DESTINO/incrementales/"*.gz "$DESTINO/incrementales/"*.gz.cms; do
    [ -f "$inc" ] && incs+=("$inc")
  done
  while IFS= read -r inc; do
    [ -n "$inc" ] || continue
    [ "$inc" -nt "$momento" ] || continue
    # Se cuenta lo que SE HA APLICADO, no lo que se ha intentado.
    #
    # Antes la tubería acababa en `|| true` y el contador subía pase lo que pase: un incremental
    # que no se podía descifrar —clave equivocada, fichero a medias— se tragaba en silencio, se
    # anunciaba como «aplicado» y la restauración terminaba diciendo CORRECTA y saliendo con 0.
    # Un agujero de un día entero de servicio dado por bueno. La condición del `if` abarca la
    # tubería entera y, con `pipefail`, basta con que falle un eslabón para que no cuente.
    if abrir "$inc" | mariadb-binlog --database="$BD" - 2>/dev/null \
         | sed "s/\`$BD\`/\`$destino_bd\`/g; s/^USE \`\?$BD\`\?/USE \`$destino_bd\`/" \
         | cliente "$destino_bd" 2>/dev/null; then
      aplicados=$((aplicados + 1))
    else
      INC_FALLIDOS=$((INC_FALLIDOS + 1))
      echo "  ATENCIÓN: no se ha podido aplicar $(basename "$inc")" >&2
    fi
  done < <(printf '%s\n' ${incs[@]+"${incs[@]}"} | sort)
  echo "· incrementales aplicados: $aplicados de $((aplicados + INC_FALLIDOS))"
}

probar() {
  restaurar_en "$BD_PRUEBA"
  echo
  printf '%-16s %10s %10s\n' TABLA ORIGINAL RESTAURADA
  local fallos=0
  for t in empleados mesas categorias productos pedidos lineas_pedido pagos facturas auditoria; do
    local a b
    a="$(cliente -N -B -e "SELECT COUNT(*) FROM \`$BD\`.$t" 2>/dev/null || echo "-")"
    b="$(cliente -N -B -e "SELECT COUNT(*) FROM \`$BD_PRUEBA\`.$t" 2>/dev/null || echo "-")"
    printf '%-16s %10s %10s %s\n' "$t" "$a" "$b" "$([ "$a" = "$b" ] && echo OK || { echo DIFIERE; })"
    [ "$a" = "$b" ] || fallos=$((fallos + 1))
  done
  # Comprobación de negocio: el dinero cobrado debe coincidir exactamente
  local ca cb
  ca="$(cliente -N -B -e "SELECT COALESCE(SUM(importe_cent),0) FROM \`$BD\`.pagos")"
  cb="$(cliente -N -B -e "SELECT COALESCE(SUM(importe_cent),0) FROM \`$BD_PRUEBA\`.pagos")"
  printf '%-16s %10s %10s %s\n' "€ cobrado" "$ca" "$cb" "$([ "$ca" = "$cb" ] && echo OK || echo DIFIERE)"
  [ "$ca" = "$cb" ] || fallos=$((fallos + 1))

  # Y la cadena de huellas de las facturas, que es lo que dice que la copia trae la serie fiscal
  # entera y no una versión recortada (ver 29_huella_facturas.sql).
  local ha hb
  ha="$(cliente -N -B -e "SELECT COALESCE(MAX(huella),'') FROM \`$BD\`.facturas" 2>/dev/null || echo "-")"
  hb="$(cliente -N -B -e "SELECT COALESCE(MAX(huella),'') FROM \`$BD_PRUEBA\`.facturas" 2>/dev/null || echo "-")"
  printf '%-16s %10s %10s %s\n' "huella" "${ha:0:8}" "${hb:0:8}" "$([ "$ha" = "$hb" ] && echo OK || echo DIFIERE)"
  [ "$ha" = "$hb" ] || fallos=$((fallos + 1))

  if [ "$INC_FALLIDOS" -gt 0 ]; then
    printf '%-16s %10s %10s %s\n' "incrementales" "$INC_FALLIDOS" "-" "SIN APLICAR"
    fallos=$((fallos + 1))
  fi

  cliente -e "DROP DATABASE \`$BD_PRUEBA\`"
  if [ "$fallos" -eq 0 ]; then
    registrar "restauracion OK ($(basename "$(ultima_completa)"))"
    echo; echo "RESTAURACIÓN CORRECTA: la copia sirve."
  else
    registrar "restauracion FALLIDA: $fallos diferencias"
    echo; echo "ATENCIÓN: $fallos diferencias. La copia NO es fiable." >&2
    exit 1
  fi
}

case "${1:-probar}" in
  probar) probar ;;
  descifrar) descifrar_suelto "${2:-}" "${3:-}" ;;
  real)
    [ "${2:-}" = "--si-de-verdad" ] || { echo "Esto machaca la base real. Repite con: $0 real --si-de-verdad" >&2; exit 1; }
    restaurar_en "$BD"
    if [ "$INC_FALLIDOS" -gt 0 ]; then
      registrar "RESTAURACION REAL INCOMPLETA sobre $BD: $INC_FALLIDOS incrementales sin aplicar"
      echo "· restaurada la base real, pero INCOMPLETA: $INC_FALLIDOS incremental(es) sin aplicar." >&2
      echo "  Falta lo que pasó después de la copia completa. No des el servicio por recuperado." >&2
      exit 1
    fi
    registrar "RESTAURACION REAL sobre $BD"
    echo "· restaurada la base real"
    ;;
  *) echo "uso: $0 {probar|real --si-de-verdad|descifrar FICHERO.cms [SALIDA]}" >&2; exit 1 ;;
esac
