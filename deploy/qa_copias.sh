#!/usr/bin/env bash
# Prueba de ida y vuelta de la copia cifrada: se hace, sale del equipo, vuelve y se restaura.
#
#   bash deploy/qa_copias.sh                destino de fuera en $HOME/pruebas_copias_kds
#   KDS_QA_FUERA=localhost:~/pruebas_copias_kds/fuera bash deploy/qa_copias.sh   por SSH de verdad
#
# Esto NO es una prueba de `pytest` y no puede serlo: `deploy/pruebas_en_raspa.sh` solo lleva a
# Raspa `backend` y `frontend`, así que allí no existe ni este guion ni `copia.sh`. Y, sobre todo,
# lo que hay que comprobar aquí es un volcado de verdad, un cifrado de verdad y un viaje de verdad
# a otra máquina: eso vive fuera de la base de pruebas, como `qa_sinred.py` o `qa_gui.py`.
#
# Lo que comprueba, en orden:
#
#   1. Que el par de claves se crea y que la copia sale **cifrada**: en el equipo no queda ni un
#      byte del volcado en claro.
#   2. Que **sin la clave privada no se puede leer**: ni a ojo, ni con `zcat`, ni con otra clave
#      privada distinta. Esto es lo que hace que perder el disco deje de ser perder los datos.
#   3. Que la copia **sale del equipo** y llega al destino configurado.
#   4. Que lo que vuelve es **idéntico a lo que salió**: se descifra la copia traída de fuera y se
#      compara byte a byte con un volcado nuevo de la misma base (sin las líneas de comentario, que
#      llevan la hora). Y además se restaura entera y se comparan las filas y el dinero.
#   5. Que al acabar no queda nada: ni bases de datos de prueba, ni directorio de trabajo, ni el
#      destino de fuera.
#
# El nombre no es caprichoso: en Raspa el usuario de la aplicación solo tiene permiso sobre
# `kds_tpv`, `kds_tpv_test` y `kds_tpv_test_%`, así que una base de prueba que no empiece por
# `kds_tpv_test_` ni siquiera se puede crear (ERROR 1044).
#
# No toca ni la base real ni las copias reales: se crea su propia base (`kds_tpv_test_copias`) desde
# el mismo SQL que producción, y trabaja en directorios propios.
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SOCKET="${KDS_DB_SOCKET:-$(
  for s in "$HOME/.local/share/kds-mariadb/kds.sock" /run/mysqld/mysqld.sock /var/run/mysqld/mysqld.sock; do
    [ -S "$s" ] && { echo "$s"; break; }
  done)}"
BD="${KDS_QA_BD:-kds_tpv_test_copias}"
TRABAJO="${KDS_QA_TRABAJO:-$HOME/pruebas_copias_kds}"
# `$TRABAJO` también se borra con `rm -rf`, así que se mira antes qué es: si alguien arranca esto
# con KDS_QA_TRABAJO=$HOME, el guion no puede ser quien le vacíe la cuenta.
case "$TRABAJO" in
  *pruebas_copias_kds*) : ;;
  *) echo "KDS_QA_TRABAJO tiene que contener 'pruebas_copias_kds': no borro $TRABAJO" >&2; exit 2 ;;
esac
FUERA="${KDS_QA_FUERA:-$TRABAJO/fuera}"

cliente() { mariadb --socket="$SOCKET" --skip-ssl "$@"; }
paso() { printf '\n── %s\n' "$*"; }
bien() { printf '   OK  %s\n' "$*"; }
mal()  { printf '   FALLA  %s\n' "$*" >&2; FALLOS=$((FALLOS + 1)); }
FALLOS=0

limpiar() {
  cliente -e "DROP DATABASE IF EXISTS \`$BD\`; DROP DATABASE IF EXISTS \`${BD}_prueba\`" 2>/dev/null || true
  # El `rm -rf` se monta con una variable de entorno, así que se mira antes qué se va a borrar:
  # solo una ruta que de verdad sea la del directorio de pruebas.
  case "$FUERA" in
    *pruebas_copias_kds*:* | *:*pruebas_copias_kds*)
      ssh "${FUERA%%:*}" "rm -rf ${FUERA#*:}" 2>/dev/null || true ;;
    *pruebas_copias_kds*) rm -rf "$FUERA" ;;
    *) echo "aviso: no borro $FUERA (no parece el directorio de pruebas)" >&2 ;;
  esac
  rm -rf "$TRABAJO"
}
trap limpiar EXIT

[ -n "$SOCKET" ] || { echo "No encuentro el socket de MariaDB; pon KDS_DB_SOCKET" >&2; exit 2; }
rm -rf "$TRABAJO"
mkdir -p "$TRABAJO/local" "$TRABAJO/vuelta"
case "$FUERA" in *:*) : ;; *) mkdir -p "$FUERA" ;; esac

export KDS_DB_SOCKET="$SOCKET" KDS_DB_NAME="$BD"

# ─────────────── Datos de prueba ───────────────
paso "Base de prueba $BD desde el SQL de producción"
cliente -e "DROP DATABASE IF EXISTS \`$BD\`; CREATE DATABASE \`$BD\` CHARACTER SET utf8mb4 COLLATE utf8mb4_spanish_ci"
for guion in "$RAIZ"/backend/sql/*.sql; do
  cliente "$BD" < "$guion"
done
# Un rastro reconocible, para poder decir que lo que volvió es ESTO y no otra cosa.
TESTIGO="qa-copias-$(date +%s)-$$"
cliente "$BD" -e "INSERT INTO auditoria (empleado_id, accion, objeto, objeto_id, antes, despues, detalle, ip)
                  VALUES (NULL, 'precio_cambiado', 'productos', 1, '1,00 €', '2,00 €', '$TESTIGO', '10.0.0.1')"
FILAS_ORIGEN="$(cliente -N -B "$BD" -e "SELECT COUNT(*) FROM productos")"
bien "$FILAS_ORIGEN productos y un testigo en auditoría ($TESTIGO)"

# ─────────────── 1 · Claves y copia cifrada ───────────────
paso "Par de claves, y la privada FUERA del equipo"
export KDS_COPIAS="$TRABAJO/local"
bash "$RAIZ/deploy/copia.sh" claves > "$TRABAJO/claves.txt"
[ -s "$TRABAJO/local/claves/publica.pem" ] || mal "no se creó la pública"
[ -s "$TRABAJO/local/claves/privada.pem" ] || mal "no se creó la privada"
mv "$TRABAJO/local/claves/privada.pem" "$TRABAJO/privada-a-buen-recaudo.pem"
bien "la privada ya no está en el equipo que hace la copia"

# Una segunda clave, de otro: sirve para probar que no abre lo que no es suyo.
openssl req -x509 -newkey rsa:2048 -sha256 -days 1 -nodes -subj "/CN=otro" \
  -keyout "$TRABAJO/otra-privada.pem" -out "$TRABAJO/otra-publica.pem" 2>/dev/null
[ -s "$TRABAJO/otra-privada.pem" ] || { echo "no he podido crear la segunda clave" >&2; exit 2; }

paso "Copia completa cifrada y enviada a $FUERA"
KDS_COPIA_SIN_BINLOG=1 KDS_COPIA_FUERA="$FUERA" bash "$RAIZ/deploy/copia.sh" completa
CIFRADA="$(ls "$TRABAJO/local/completas/"*.sql.gz.cms 2>/dev/null | head -1 || true)"
[ -n "$CIFRADA" ] || { mal "no hay copia cifrada"; exit 1; }
if ls "$TRABAJO/local/completas/"*.sql.gz >/dev/null 2>&1; then
  mal "ha quedado el volcado EN CLARO junto al cifrado"
else
  bien "en el equipo no queda ningún volcado en claro"
fi

# ─────────────── 2 · Sin la privada no se lee ───────────────
paso "Sin la clave privada, la copia no se puede leer"
if grep -a -q -m1 "CREATE TABLE" "$CIFRADA"; then
  mal "se lee SQL dentro del fichero cifrado"
else
  bien "no hay SQL legible dentro del fichero"
fi
if zcat "$CIFRADA" > /dev/null 2>&1; then
  mal "zcat abre el fichero cifrado: entonces no está cifrado"
else
  bien "zcat no lo abre (no es un gzip, es un sobre CMS)"
fi
if openssl cms -decrypt -binary -inform DER -inkey "$TRABAJO/otra-privada.pem" \
     -in "$CIFRADA" -out /dev/null 2>/dev/null; then
  mal "otra clave privada distinta lo descifra"
else
  bien "otra clave privada no lo descifra"
fi
# Y `restaurar.sh` sin la privada tiene que PARAR y decirlo, no dejar nada a medias.
salida_sin_clave=0
KDS_COPIAS="$TRABAJO/local" KDS_COPIA_PRIVADA="$TRABAJO/no-existe.pem" \
  bash "$RAIZ/deploy/restaurar.sh" probar > "$TRABAJO/sin_clave.txt" 2>&1 || salida_sin_clave=$?
if [ "$salida_sin_clave" -eq 3 ] && grep -q "clave privada" "$TRABAJO/sin_clave.txt"; then
  bien "restaurar.sh para con código 3 y explica que falta la privada"
else
  mal "restaurar.sh sin la privada devolvió $salida_sin_clave (se esperaba 3)"
fi

# ─────────────── 2 bis · Y sin la privada NO se vacía la base ───────────────
# El fallo más grave que ha tenido este guion, y el que esta comprobación existe para que no
# vuelva: `restaurar.sh real --si-de-verdad` hacía DROP DATABASE y solo DESPUÉS descubría que no
# podía descifrar. Resultado: base de producción vacía y copia sin abrir.
#
# La prueba anterior solo recorría `probar`, cuyo destino es una base de usar y tirar, así que no
# tocaba la base de verdad y no podía cazarlo. Esta recorre `real`.
paso "Sin la privada, 'restaurar.sh real' no toca la base"
TABLAS_ANTES="$(cliente -N -B -e "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='$BD'")"
FILAS_ANTES="$(cliente -N -B "$BD" -e "SELECT COUNT(*) FROM productos")"
salida_real=0
KDS_COPIAS="$TRABAJO/local" KDS_COPIA_PRIVADA="$TRABAJO/no-existe.pem" \
  bash "$RAIZ/deploy/restaurar.sh" real --si-de-verdad > "$TRABAJO/real_sin_clave.txt" 2>&1 \
  || salida_real=$?
TABLAS_DESPUES="$(cliente -N -B -e "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='$BD'")"
if [ "$salida_real" -eq 3 ] && [ "$TABLAS_ANTES" = "$TABLAS_DESPUES" ] \
   && [ "$TABLAS_ANTES" -gt 0 ] 2>/dev/null; then
  bien "sale con 3 y la base sigue con sus $TABLAS_DESPUES tablas"
else
  mal "la base ha pasado de $TABLAS_ANTES a $TABLAS_DESPUES tablas (salida $salida_real)"
fi
if [ "$FILAS_ANTES" = "$(cliente -N -B "$BD" -e "SELECT COUNT(*) FROM productos" 2>/dev/null)" ]; then
  bien "y los $FILAS_ANTES productos siguen ahí"
else
  mal "se han perdido filas de la base real"
fi

# ─────────────── 3 · Ha salido del equipo ───────────────
paso "La copia ha llegado al destino de fuera"
case "$FUERA" in
  *:*) ssh "${FUERA%%:*}" "ls ${FUERA#*:}/completas" > "$TRABAJO/listado_fuera.txt" ;;
  *)   ls "$FUERA/completas" > "$TRABAJO/listado_fuera.txt" ;;
esac
if grep -q "sql.gz.cms" "$TRABAJO/listado_fuera.txt"; then
  bien "está en $FUERA: $(grep -c . "$TRABAJO/listado_fuera.txt") fichero(s)"
else
  mal "no ha llegado nada cifrado a $FUERA"
fi

# ─────────────── 4 · Lo que vuelve es lo que salió ───────────────
paso "Se trae de vuelta desde fuera y se descifra"
case "$FUERA" in
  *:*) ssh "${FUERA%%:*}" "tar cf - -C ${FUERA#*:} completas incrementales" \
         | tar xf - -C "$TRABAJO/vuelta" ;;
  *)   cp -a "$FUERA/completas" "$FUERA/incrementales" "$TRABAJO/vuelta/" ;;
esac
VUELTA="$(ls "$TRABAJO/vuelta/completas/"*.sql.gz.cms | head -1)"
KDS_COPIAS="$TRABAJO/vuelta" KDS_COPIA_PRIVADA="$TRABAJO/privada-a-buen-recaudo.pem" \
  bash "$RAIZ/deploy/restaurar.sh" descifrar "$VUELTA" "$TRABAJO/vuelta/recuperado.sql.gz"

# Volcado nuevo de la misma base, para comparar. Se quitan las líneas de comentario porque llevan
# la hora del volcado: comparar eso sería comparar relojes, no datos.
mariadb-dump --socket="$SOCKET" --skip-ssl --single-transaction --routines --events "$BD" \
  | grep -v '^--' > "$TRABAJO/ahora.sql"
zcat "$TRABAJO/vuelta/recuperado.sql.gz" | grep -v '^--' > "$TRABAJO/vuelto.sql"
if [ "$(sha256sum < "$TRABAJO/ahora.sql" | cut -d' ' -f1)" \
   = "$(sha256sum < "$TRABAJO/vuelto.sql" | cut -d' ' -f1)" ]; then
  bien "el volcado que vuelve es idéntico al de la base, byte a byte"
else
  mal "lo que vuelve NO es idéntico a lo que salió"
  diff <(head -50 "$TRABAJO/ahora.sql") <(head -50 "$TRABAJO/vuelto.sql") | head -20 >&2 || true
fi
if grep -q "$TESTIGO" "$TRABAJO/vuelto.sql"; then
  bien "el testigo $TESTIGO viaja dentro de la copia"
else
  mal "el testigo no está en la copia que vuelve"
fi

paso "Un incremental que no se puede aplicar no se cuenta como aplicado"
# Este era el otro agujero serio: la tubería que aplica cada binlog acababa en `|| true`, así que
# un incremental ilegible —clave equivocada, fichero a medias— se tragaba en silencio, se
# anunciaba como «aplicado» y la restauración terminaba diciendo CORRECTA y saliendo con 0. Un
# día entero de servicio perdido y dado por bueno.
#
# Se prueba plantando dos en el directorio de incrementales: uno cifrado con OTRA clave (no se
# puede descifrar) y otro que se descifra pero no es un registro binario. No se llama a
# `copia.sh incremental` porque eso haría `FLUSH BINARY LOGS` en el servidor, que aquí es el de
# producción (queda apuntado en PENDIENTES).
echo "ni binlog ni nada" | gzip > "$TRABAJO/falso.gz"
openssl cms -encrypt -binary -aes-256-cbc -recip "$TRABAJO/otra-publica.pem" \
  -keyopt rsa_padding_mode:oaep -outform DER \
  -in "$TRABAJO/falso.gz" -out "$TRABAJO/vuelta/incrementales/con-otra-clave.gz.cms"
bash "$RAIZ/deploy/copia.sh" cifrar "$TRABAJO/falso.gz" > /dev/null
mv "$TRABAJO/falso.gz.cms" "$TRABAJO/vuelta/incrementales/no-es-binlog.gz.cms"
touch "$TRABAJO/vuelta/incrementales/"*.cms          # más nuevos que la completa, si no se saltan

salida_inc=0
KDS_COPIAS="$TRABAJO/vuelta" KDS_COPIA_PRIVADA="$TRABAJO/privada-a-buen-recaudo.pem" \
  bash "$RAIZ/deploy/restaurar.sh" probar > "$TRABAJO/incompleta.txt" 2>&1 || salida_inc=$?
if [ "$salida_inc" -ne 0 ] && grep -q "SIN APLICAR" "$TRABAJO/incompleta.txt"; then
  bien "la restauración se declara incompleta y sale con $salida_inc"
else
  mal "un incremental ilegible se ha colado (salida $salida_inc)"
  tail -12 "$TRABAJO/incompleta.txt" >&2
fi
if grep -q "aplicados: 0 de 2" "$TRABAJO/incompleta.txt"; then
  bien "cuenta 0 aplicados de 2, no 2 de 2"
else
  mal "el recuento de incrementales no dice la verdad: $(grep -m1 'incrementales aplicados' "$TRABAJO/incompleta.txt")"
fi
rm -f "$TRABAJO/vuelta/incrementales/"*.cms

paso "Restauración completa desde la copia traída de fuera"
if KDS_COPIAS="$TRABAJO/vuelta" KDS_COPIA_PRIVADA="$TRABAJO/privada-a-buen-recaudo.pem" \
     bash "$RAIZ/deploy/restaurar.sh" probar > "$TRABAJO/restauracion.txt" 2>&1; then
  bien "$(grep -m1 'RESTAURACIÓN' "$TRABAJO/restauracion.txt")"
  grep -E '^(empleados|productos|facturas|auditoria|€ cobrado|huella)' "$TRABAJO/restauracion.txt" \
    | sed 's/^/   /'
else
  mal "la restauración desde la copia de fuera falló"
  tail -20 "$TRABAJO/restauracion.txt" >&2
fi

# ─────────────── Veredicto ───────────────
printf '\n'
if [ "$FALLOS" -eq 0 ]; then
  echo "IDA Y VUELTA CORRECTA: la copia sale cifrada, viaja, vuelve y se restaura igual."
  echo "(se borran la base de prueba, el destino de fuera y el directorio de trabajo)"
else
  echo "ATENCIÓN: $FALLOS comprobación(es) falladas." >&2
  exit 1
fi
