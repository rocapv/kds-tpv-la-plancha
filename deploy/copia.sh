#!/usr/bin/env bash
# Copias de seguridad de kds_tpv: completa semanal + incremental por binlogs, cifradas y fuera.
#
#   copia.sh claves        crea el par de claves de cifrado (una sola vez, y se lee lo que dice)
#   copia.sh completa      volcado íntegro y punto de partida para los incrementales
#   copia.sh incremental   cierra el binlog en curso y guarda los nuevos desde la última completa
#   copia.sh enviar        manda lo guardado al destino de fuera del equipo
#   copia.sh cifrar FICH   cifra un fichero suelto con la clave pública (lo usan las pruebas)
#   copia.sh estado        qué hay guardado, cuánto ocupa y si está cifrado y enviado
#
# Por qué binlogs y no un volcado diario entero: el volcado crece con la base de datos y
# se repite casi igual cada día; el binlog solo contiene lo que ha cambiado desde el corte
# anterior, así que una incremental de un día de servicio ocupa kilobytes y permite
# recuperar hasta el último minuto antes del fallo (point-in-time recovery).
#
# ── Por qué cifrada y por qué con clave pública ───────────────────────────────────────────────
# Una copia de la base de datos del bar es la lista de lo que ha vendido, con nombres, NIF y
# direcciones de quien pidió factura. Mandarla a otro equipo en claro cambia un riesgo (perder el
# disco) por otro (que la lea cualquiera que tenga acceso al destino).
#
# Se cifra con **clave pública** y no con contraseña por una razón práctica: el equipo del bar solo
# necesita la mitad pública para cifrar, así que **la privada no vive aquí**. Quien entre en el
# servidor del bar —o se lleve el disco— no puede leer ni las copias que ese mismo servidor acaba de
# hacer. Con una contraseña compartida, en cambio, la contraseña tendría que estar en el servidor o
# en el cron, y entonces no protege de nada.
#
# El cifrado lo hace `openssl cms`, que es sobre público: genera una clave de sesión AES-256 al
# azar, cifra el fichero con ella y envuelve esa clave con la pública del destinatario (RSA-OAEP).
# No se inventa aquí ningún esquema propio: es S/MIME de toda la vida, y `openssl cms -decrypt` lo
# abre en cualquier máquina con la privada. Quien descifra es `restaurar.sh`.
#
# ── Y por qué fuera del equipo ────────────────────────────────────────────────────────────────
# `$HOME/copias` está en el mismo disco que la base de datos: sirve para un «he borrado la carta
# sin querer» y no sirve para nada el día que el disco muere o entra un cifrador. `KDS_COPIA_FUERA`
# dice a dónde se manda (`usuario@maquina:ruta` por SSH, o una ruta local si es otro disco o un NAS
# montado). **Sin clave pública no se manda nada**: un volcado en claro fuera del local es peor
# remedio que la enfermedad.
#
# Variables. Las rutas y el nombre de la base salen de `deploy/entorno.sh`, que es el único sitio
# donde se declaran; estas se pueden poner por encima:
#   KDS_COPIAS            dónde se guardan        (por defecto $KDS_HOME/copias/$KDS_DB_NAME)
#   KDS_COPIA_CLAVES      carpeta de las claves   (por defecto $KDS_COPIAS/claves)
#   KDS_COPIA_PUBLICA     certificado con la pública que cifra
#   KDS_COPIA_FUERA       destino de fuera: usuario@maquina:ruta, o una ruta local
#   KDS_COPIA_SIN_BINLOG  =1 para hacer la completa sin tocar los registros binarios del servidor
set -euo pipefail

# Las rutas, el usuario y el nombre de la base se declaran en UN solo sitio, `deploy/entorno.sh`,
# para que una instalación con otro prefijo o en otro `$HOME` no acabe escribiendo las copias donde
# no toca. Lo que ya venga puesto en el entorno manda sobre lo de allí, así que `KDS_COPIAS=...`
# sigue funcionando igual.
#
# Se carga con `pipefail` apagado y luego se vuelve a encender: `pipefail` es una decisión de ESTE
# guion, no de lo que se cargue desde fuera, y una tubería ajena que acabe en SIGPIPE no puede
# dejar sin hacer la copia de seguridad del bar. El `set -e` se queda puesto, así que un error de
# verdad sigue parando.
AQUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -f "$AQUI/entorno.sh" ]; then
  set +o pipefail
  . "$AQUI/entorno.sh"
  set -o pipefail
fi

DESTINO="${KDS_COPIAS:-${KDS_HOME:-$HOME}/copias/${KDS_DB_NAME:-kds_tpv}}"
SOCKET="${KDS_DB_SOCKET:-${KDS_HOME:-$HOME}/.local/share/${KDS_PREFIJO:-kds}-mariadb/kds.sock}"
BD="${KDS_DB_NAME:-kds_tpv}"
SEMANAS_A_GUARDAR=4
CLAVES="${KDS_COPIA_CLAVES:-$DESTINO/claves}"
PUBLICA="${KDS_COPIA_PUBLICA:-$CLAVES/publica.pem}"
FUERA="${KDS_COPIA_FUERA:-}"

mkdir -p "$DESTINO/completas" "$DESTINO/incrementales"
cliente() { mariadb --socket="$SOCKET" --skip-ssl "$@"; }
registrar() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$DESTINO/copias.log"; }

directorio_binlogs() {
  cliente -N -B -e "SELECT @@log_bin_basename" 2>/dev/null | head -1 | xargs -r dirname
}

# Los ficheros que casen con esos patrones, saltándose los patrones que no casan con nada.
#
# Existe porque `ls -t patrón1 patrón2 | head -1` está mal y no lo parece: si uno de los patrones no
# casa, `ls` termina con código 2 y, con `pipefail`, eso tumba la tubería y `set -e` mata el guion.
# Lo destapó `qa_copias.sh` en `restaurar.sh`, y aquí había el mismo fallo de antes: en una
# instalación recién puesta, `copia.sh incremental` moría con un 2 seco en vez de decir «no hay copia
# completa todavía: hago una primero».
ficheros() {
  local f
  for f in "$@"; do
    [ -f "$f" ] && printf '%s\n' "$f"
  done
  return 0
}

# El más reciente de los que casen, o cadena vacía.
mas_reciente() {
  local mejor="" f
  while IFS= read -r f; do
    if [ -z "$mejor" ] || [ "$f" -nt "$mejor" ]; then
      mejor="$f"
    fi
  done < <(ficheros "$@")
  printf '%s' "$mejor"
}

# ─────────────── Cifrado ───────────────
hay_clave_publica() { [ -s "$PUBLICA" ]; }

crear_claves() {
  if hay_clave_publica; then
    echo "Ya hay clave pública en $PUBLICA. No se toca: cambiarla dejaría ilegibles las copias" >&2
    echo "que ya están hechas. Para rotar, guarda la privada vieja y mueve la carpeta a mano." >&2
    exit 1
  fi
  mkdir -p "$CLAVES"
  chmod 700 "$CLAVES"
  # Certificado autofirmado de 20 años: aquí no se valida identidad de nadie, solo se transporta
  # una clave RSA en el formato que `openssl cms` sabe leer.
  openssl req -x509 -newkey rsa:4096 -sha256 -days 7300 -nodes \
    -subj "/CN=copias $BD" -keyout "$CLAVES/privada.pem" -out "$PUBLICA" 2>/dev/null
  chmod 600 "$CLAVES/privada.pem"
  chmod 644 "$PUBLICA"
  registrar "claves creadas en $CLAVES"
  cat <<AVISO

  Par de claves creado:

    pública  $PUBLICA       (se queda aquí: es la que CIFRA)
    privada  $CLAVES/privada.pem   (DESCIFRA: no debe quedarse en este equipo)

  Lo siguiente no es opcional, es el sentido de todo esto:

    1. Copia la privada a otro sitio (gestor de contraseñas, llave USB en otro edificio,
       el equipo desde el que se restauraría).
    2. Compruébala allí:  openssl rsa -in privada.pem -noout -check
    3. BÓRRALA de este equipo:  shred -u $CLAVES/privada.pem

  Sin la privada no se puede leer ninguna copia. Esa es la gracia, y también el peligro:
  si se pierde, las copias no valen nada. Guárdala en dos sitios distintos.

AVISO
}

cifrar() {
  local claro="$1" cifrado="$1.cms"
  hay_clave_publica || { echo "ERROR: no hay clave pública en $PUBLICA ($0 claves)" >&2; exit 2; }
  # El certificado va en `-recip` y no suelto al final: con la forma corta, OpenSSL 3 contesta «No
  # key specified» al `-keyopt`, y sin `-keyopt` la clave de sesión se envolvería con el relleno
  # PKCS#1 v1.5 de 1998 en vez de con OAEP. Comprobado: así el sobre sale con rsaesOaep.
  openssl cms -encrypt -binary -aes-256-cbc -recip "$PUBLICA" \
    -keyopt rsa_padding_mode:oaep -outform DER -in "$claro" -out "$cifrado"
  rm -f "$claro"            # el claro no se queda: si se quedara, cifrar no serviría de nada
  echo "$cifrado"
}

# ─────────────── Envío fuera del equipo ───────────────
enviar_fuera() {
  if [ -z "$FUERA" ]; then
    echo "· sin destino fuera del equipo (KDS_COPIA_FUERA sin poner): la copia se queda aquí"
    return 0
  fi
  if ! hay_clave_publica; then
    echo "ERROR: hay destino fuera ($FUERA) pero no hay clave pública: no se manda un volcado" >&2
    echo "       en claro fuera del local. Crea las claves con '$0 claves'." >&2
    exit 2
  fi
  case "$FUERA" in
    *:*)                                   # usuario@maquina:ruta → por SSH
      local maquina="${FUERA%%:*}" ruta="${FUERA#*:}"
      # Se manda con tar por la tubería de SSH y no con `scp -r`: `scp -r origen destino/` mete el
      # directorio DENTRO del que ya existe la segunda vez (destino/completas/completas), y una
      # copia de seguridad no es sitio para ese clásico. Tampoco hace falta rsync, que no está en
      # todas las máquinas. Sin comillas alrededor de $ruta a propósito: así es el destino quien
      # expande su propio `~`. La ruta no puede llevar espacios.
      tar cf - -C "$DESTINO" completas incrementales \
        | ssh "$maquina" "mkdir -p $ruta && tar xf - -C $ruta"
      ;;
    *)                                     # otra ruta del sistema de ficheros (otro disco, un NAS)
      mkdir -p "$FUERA/completas" "$FUERA/incrementales"
      cp -a "$DESTINO/completas/." "$FUERA/completas/"
      cp -a "$DESTINO/incrementales/." "$FUERA/incrementales/"
      ;;
  esac
  registrar "enviado a $FUERA"
  echo "· enviado a $FUERA"
}

# ─────────────── Las copias ───────────────
copia_completa() {
  local marca archivo
  marca="$(date '+%Y%m%d-%H%M')"
  archivo="$DESTINO/completas/$BD-$marca.sql.gz"
  # --single-transaction: copia coherente sin bloquear el servicio (InnoDB)
  # --flush-logs + --master-data=2: abre un binlog nuevo y anota la posición exacta,
  #   de modo que los incrementales posteriores arrancan justo donde acaba esta copia.
  #   Con KDS_COPIA_SIN_BINLOG=1 no se piden: sirve para un servidor sin registro binario y para
  #   probar la copia sin rotar los binlogs de un servidor que está trabajando.
  local opciones_binlog=(--flush-logs --master-data=2)
  if [ "${KDS_COPIA_SIN_BINLOG:-0}" = "1" ]; then
    opciones_binlog=()
  fi
  mariadb-dump --socket="$SOCKET" --skip-ssl \
    --single-transaction ${opciones_binlog[@]+"${opciones_binlog[@]}"} --routines --events \
    "$BD" | gzip -6 > "$archivo"
  # el punto de partida queda guardado junto a la copia (en claro: es una posición, no un dato)
  zcat "$archivo" | grep -m1 "CHANGE MASTER TO" > "$DESTINO/completas/$BD-$marca.posicion" || true
  date +%s > "$DESTINO/completas/$BD-$marca.momento"
  if hay_clave_publica; then
    archivo="$(cifrar "$archivo")"
    registrar "completa CIFRADA $archivo ($(du -h "$archivo" | cut -f1))"
    echo "· copia completa cifrada: $archivo ($(du -h "$archivo" | cut -f1))"
  else
    registrar "completa EN CLARO $archivo ($(du -h "$archivo" | cut -f1))"
    echo "· copia completa SIN CIFRAR: $archivo ($(du -h "$archivo" | cut -f1))"
    echo "  (crea las claves con '$0 claves' para que deje de estar en claro)"
  fi
  enviar_fuera
  podar
}

copia_incremental() {
  local dir_binlogs ultima_completa copiados=0
  dir_binlogs="$(directorio_binlogs)"
  if [ -z "$dir_binlogs" ]; then
    echo "ERROR: el servidor no tiene binlog activado (log_bin). Revisa my.cnf." >&2
    exit 2
  fi
  ultima_completa="$(mas_reciente "$DESTINO/completas/"*.momento)"
  if [ -z "$ultima_completa" ]; then
    echo "· no hay copia completa todavía: hago una primero"
    copia_completa
    return
  fi
  # Cerrar el binlog en curso: lo que ya está cerrado no volverá a cambiar y se puede copiar.
  cliente -e "FLUSH BINARY LOGS"
  local actual
  actual="$(cliente -N -B -e "SHOW BINARY LOGS" | tail -1 | awk '{print $1}')"
  while read -r binlog; do
    [ -n "$binlog" ] || continue
    [ "$(basename "$binlog")" = "$actual" ] && continue          # el activo aún puede crecer
    [ "$binlog" -nt "$ultima_completa" ] || continue             # anterior a la última completa
    local destino="$DESTINO/incrementales/$(basename "$binlog").gz"
    if [ -f "$destino" ] || [ -f "$destino.cms" ]; then          # ya guardado, cifrado o no
      continue
    fi
    gzip -6 -c "$binlog" > "$destino"
    # El binlog lleva los mismos datos que el volcado (los INSERT de la jornada), así que se cifra
    # igual: dejar los incrementales en claro sería dejar la puerta de al lado abierta.
    if hay_clave_publica; then
      cifrar "$destino" > /dev/null
    fi
    copiados=$((copiados + 1))
  done < <(find "$dir_binlogs" -maxdepth 1 -name '*-bin.[0-9]*' | sort)
  registrar "incremental: $copiados binlogs nuevos"
  echo "· incremental: $copiados binlog(s) nuevos en $DESTINO/incrementales"
  enviar_fuera
}

podar() {
  # Se conservan las N últimas completas; los binlogs anteriores a la más antigua ya no
  # sirven para nada, porque no hay copia completa a la que aplicarlos.
  local sobran
  mapfile -t sobran < <(ficheros "$DESTINO/completas/"*.sql.gz "$DESTINO/completas/"*.sql.gz.cms \
                        | xargs -r ls -t | tail -n +$((SEMANAS_A_GUARDAR + 1)))
  for f in "${sobran[@]:-}"; do
    [ -n "$f" ] || continue
    local base="${f%.cms}"
    rm -f "$f" "${base%.sql.gz}.posicion" "${base%.sql.gz}.momento"
    registrar "podada $f"
  done
  local mas_antigua
  mas_antigua="$(ficheros "$DESTINO/completas/"*.momento | xargs -r ls -t | tail -1)"
  [ -n "$mas_antigua" ] || return 0
  find "$DESTINO/incrementales" \( -name '*.gz' -o -name '*.gz.cms' \) \
       ! -newer "$mas_antigua" -delete
}

estado() {
  echo "Copias en $DESTINO"
  echo
  if hay_clave_publica; then
    echo "Cifrado: SÍ, con $PUBLICA"
    if [ -f "$CLAVES/privada.pem" ]; then
      echo "  ATENCIÓN: la clave PRIVADA sigue en este equipo ($CLAVES/privada.pem)."
      echo "  Mientras esté aquí, quien entre en el servidor puede leer las copias. Sácala."
    else
      echo "  La privada no está en este equipo: correcto."
    fi
  else
    echo "Cifrado: NO (no hay clave pública; '$0 claves' lo arregla)"
  fi
  echo "Fuera del equipo: ${FUERA:-(sin destino)}"
  echo
  echo "Completas:"
  ficheros "$DESTINO/completas/"*.sql.gz "$DESTINO/completas/"*.sql.gz.cms \
    | xargs -r ls -lh | awk '{print "  " $9 "  " $5}' | grep . || echo "  (ninguna)"
  echo "Incrementales:"
  ficheros "$DESTINO/incrementales/"* | xargs -r ls -lh \
    | awk '{print "  " $9 "  " $5}' | tail -8 | grep . || echo "  (ninguna)"
  echo
  echo "Ocupación total: $(du -sh "$DESTINO" 2>/dev/null | cut -f1)"
  echo "Último envío fuera:  $(grep -m1 'enviado a' <(tac "$DESTINO/copias.log" 2>/dev/null) || echo 'nunca')"
  echo "Última restauración probada: $(grep -m1 'restauracion OK' <(tac "$DESTINO/copias.log" 2>/dev/null) || echo 'nunca')"
}

case "${1:-estado}" in
  claves)      crear_claves ;;
  completa)    copia_completa ;;
  incremental) copia_incremental ;;
  enviar)      enviar_fuera ;;
  cifrar)      [ -n "${2:-}" ] || { echo "uso: $0 cifrar FICHERO" >&2; exit 1; }; cifrar "$2" ;;
  estado)      estado ;;
  *) echo "uso: $0 {claves|completa|incremental|enviar|cifrar FICHERO|estado}" >&2; exit 1 ;;
esac
