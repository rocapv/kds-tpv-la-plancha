#!/usr/bin/env bash
# Instala / actualiza KDS+TPV como servicio de usuario (sin sudo).
#
# Ni las rutas, ni el usuario, ni los nombres de las unidades están escritos aquí: salen de
# `deploy/entorno.sh`, que es el único sitio donde se declaran. Con los valores por defecto hace
# exactamente lo de siempre; para instalar en otra máquina, con otro usuario o en otro
# directorio, se exportan las variables:
#
#   KDS_RAIZ=/opt/kds KDS_USUARIO=tpv KDS_PREFIJO=kdsbar bash deploy/instalar.sh
#
#   bash deploy/instalar.sh                      instala y arranca
#   bash deploy/instalar.sh --reset-bd           recarga esquema y datos de ejemplo
#   bash deploy/instalar.sh --entorno            enseña lo que ha resuelto y se calla
#   bash deploy/instalar.sh --sql-bd             la SQL de alta de la base, ya sustituida
#   bash deploy/instalar.sh --solo-unidades DIR  genera las unidades en DIR y no toca systemd
#
# Requisito previo (una vez, con sudo):  bash deploy/instalar.sh --sql-bd | sudo mariadb
set -euo pipefail
# AQUI = de dónde salen las plantillas (el árbol de este guion). KDS_RAIZ = dónde va a vivir la
# instalación, que es lo que se escribe DENTRO de las unidades. Casi siempre son lo mismo, pero
# no tienen por qué: generar las unidades de una máquina desde otra es justo el caso en que no.
AQUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$AQUI/entorno.sh"

# Plantillas → nombre de la unidad generada. El nombre lleva el prefijo, así que dos
# instalaciones en la misma máquina no se pisan las unidades.
#
# LAS UNIDADES DE LA COPIA ESTÁN AQUÍ DESDE EL 31/12/2026, y antes no, que es la razón de que el
# bar llevara desde el 23/09/2026 **sin una sola copia de seguridad**. Las plantillas existían,
# `README.md` documentaba los tres temporizadores como si estuvieran puestos y `docs/PENDIENTES.md`
# avisaba de que faltaba añadirlas aquí; lo que no existía era nadie que las generase, así que
# `systemctl is-enabled kds-copia-completa.timer` contestaba `not-found` y nadie lo miró. Una
# plantilla que ningún instalador lee es un fichero, no una copia de seguridad.
UNIDADES_USUARIO=(kds-tpv.service kds-tpv-http.service kds-mariadb.service
                  kds-copia-completa.service kds-copia-completa.timer
                  kds-copia-incremental.service kds-copia-incremental.timer
                  kds-copia-prueba.service kds-copia-prueba.timer)
UNIDADES_SISTEMA=(kds-tpv.service kds-actualiza.service kds-actualiza.timer
                  kds-copia-completa.service kds-copia-completa.timer
                  kds-copia-incremental.service kds-copia-incremental.timer
                  kds-copia-prueba.service kds-copia-prueba.timer)

# Los temporizadores se habilitan, no se arrancan: `enable` es lo que hace que salten solos, y un
# `--now` sobre un temporizador solo adelanta el reloj, no la copia. Se separan de los servicios
# porque a estos sí se les hace `restart`, y reiniciar un `oneshot` lanzaría una copia completa en
# mitad de la instalación.
TEMPORIZADORES=(kds-copia-completa.timer kds-copia-incremental.timer kds-copia-prueba.timer)

generadas() {   # nombre final de una plantilla, con el prefijo puesto
  echo "${1/#kds-/$KDS_PREFIJO-}"
}

genera_unidades() {   # genera_unidades <directorio-usuario> [<directorio-sistema>]
  local destino="$1" sistema="${2:-}" u
  for u in "${UNIDADES_USUARIO[@]}"; do
    # La MariaDB de usuario solo se instala cuando de verdad se usa (ver KDS_UNIDAD_BD).
    [ "$u" = kds-mariadb.service ] && [ -z "$KDS_UNIDAD_BD" ] && continue
    kds_plantilla "$AQUI/$u" "$destino/$(generadas "$u")"
    echo "  · $destino/$(generadas "$u")"
  done
  [ -n "$sistema" ] || return 0
  for u in "${UNIDADES_SISTEMA[@]}"; do
    # Las unidades de sistema que necesitan algo distinto en Raspa —`User=`, sobre todo— tienen su
    # propia plantilla en `raspa/`; las que son idénticas en las dos máquinas, como los
    # temporizadores, se cogen de aquí y no se duplican. Duplicar un fichero idéntico es la forma
    # habitual de que dentro de un año solo esté arreglado uno de los dos.
    local plantilla="$AQUI/raspa/$u"
    [ -f "$plantilla" ] || plantilla="$AQUI/$u"
    kds_plantilla "$plantilla" "$sistema/$(generadas "$u")"
    echo "  · $sistema/$(generadas "$u")"
  done
  kds_plantilla "$AQUI/nginx-kds-tpv.conf" "$sistema/nginx-$KDS_PREFIJO-tpv.conf"
  echo "  · $sistema/nginx-$KDS_PREFIJO-tpv.conf"
}

case "${1:-}" in
  --entorno) kds_resumen; exit 0;;
  --sql-bd)  kds_plantilla "$AQUI/00_crear_bd.sql" /dev/stdout; exit 0;;
  --solo-unidades)
    DESTINO="${2:?uso: instalar.sh --solo-unidades DIRECTORIO}"
    echo "· unidades generadas (systemd NO se toca)"
    genera_unidades "$DESTINO" "$DESTINO/sistema"
    exit 0;;
esac

kds_resumen
cd "$KDS_RAIZ/backend"

[ -d "$KDS_VENV" ] || python3 -m venv "$KDS_VENV"
"$KDS_VENV/bin/pip" install -q --upgrade pip
"$KDS_VENV/bin/pip" install -q -r requirements.txt

# La base tiene que existir. Si el usuario no tiene permiso para crearla —lo normal cuando el
# administrador la dio de alta a mano— se dice qué hay que ejecutar en vez de fallar a secas.
if ! kds_mariadb -e "USE \`$KDS_DB_NAME\`" >/dev/null 2>&1; then
  echo "· la base $KDS_DB_NAME no existe o no se puede abrir; intento crearla"
  kds_mariadb -e "CREATE DATABASE IF NOT EXISTS \`$KDS_DB_NAME\`
                  CHARACTER SET utf8mb4 COLLATE utf8mb4_spanish_ci" || {
    echo "✋ sin permiso para crear $KDS_DB_NAME. Pídeselo a un administrador:" >&2
    echo "     bash deploy/instalar.sh --sql-bd | sudo mariadb" >&2
    exit 1; }
fi

if [ "${1:-}" = "--reset-bd" ] ||
   ! kds_mariadb "$KDS_DB_NAME" -e "SELECT 1 FROM empleados LIMIT 1" >/dev/null 2>&1; then
  echo "· Cargando esquema y datos de ejemplo"
  kds_mariadb "$KDS_DB_NAME" < sql/01_schema.sql
  kds_mariadb "$KDS_DB_NAME" < sql/02_seed.sql
fi
# Ampliaciones: se pueden aplicar sobre una BD ya en uso
for ampliacion in sql/[0-9][0-9]_*.sql; do
  case "$(basename "$ampliacion")" in 0[12]_*) continue;; esac
  echo "· Aplicando $(basename "$ampliacion")"
  kds_mariadb "$KDS_DB_NAME" < "$ampliacion" || echo "  ! falló $(basename "$ampliacion")"
done

echo "· Certificado TLS"
bash "$AQUI/certificado.sh"

echo "· Unidades de systemd"
genera_unidades "$KDS_SYSTEMD_DIR"

if [ "$KDS_SERVICIOS" != si ]; then
  echo "OK · unidades generadas; KDS_SERVICIOS=no, así que systemd no se ha tocado."
  echo "   Para arrancar a mano:  cd $KDS_RAIZ/backend && $KDS_VENV/bin/uvicorn app.main:app \\"
  echo "     --host $KDS_BIND --port $KDS_PUERTO_HTTPS \\"
  echo "     --ssl-keyfile $KDS_CERT_DIR/key.pem --ssl-certfile $KDS_CERT_DIR/fullchain.pem"
  exit 0
fi

SERVICIOS=("$KDS_PREFIJO-tpv.service" "$KDS_PREFIJO-tpv-http.service")
[ -n "$KDS_UNIDAD_BD" ] && SERVICIOS=("$KDS_UNIDAD_BD" "${SERVICIOS[@]}")
systemctl --user daemon-reload
systemctl --user enable --now "${SERVICIOS[@]}"
systemctl --user restart "${SERVICIOS[@]}"

# Y los temporizadores de la copia, que es lo que hace que la copia exista. Van con `enable --now`
# (el `--now` aquí arranca el TEMPORIZADOR, no la copia) y con el prefijo puesto, igual que todo
# lo demás. Si uno no se puede habilitar el instalador FALLA en vez de seguir: una instalación que
# termina diciendo OK y deja el sistema sin copias es exactamente lo que pasó en el bar.
TEMPORIZADORES_PUESTOS=()
for t in "${TEMPORIZADORES[@]}"; do TEMPORIZADORES_PUESTOS+=("$(generadas "$t")"); done
systemctl --user enable --now "${TEMPORIZADORES_PUESTOS[@]}"
echo "· temporizadores de la copia: ${TEMPORIZADORES_PUESTOS[*]}"

# La comprobación REINTENTA y, si no contesta, el instalador FALLA. Antes era un `sleep 3` y un
# `curl ... && echo`: en una máquina cargada el arranque tarda más de tres segundos, el curl se
# iba con «Could not connect» y el guion seguía imprimiendo «OK» y saliendo con cero, que es la
# peor manera de equivocarse: deja creer que está instalado cuando no se ha comprobado nada.
#
# Un minuto de margen, y no tres segundos: en una Raspberry Pi con faena el proceso tarda
# cerca de cincuenta segundos en escuchar en el puerto (importar la aplicación y abrir el TLS).
# Los intentos van callados (`-s` sin `-S`): quien instala no necesita ver diez «Could not
# connect» seguidos, solo el resultado.
sano=no
printf '· esperando al servicio'
for intento in $(seq 1 20); do
  if salud="$(curl -fsk --max-time 5 "https://$KDS_BIND:$KDS_PUERTO_HTTPS/api/salud")"; then
    printf '\n%s\n' "$salud"; sano=si; break
  fi
  printf '.'; sleep 3
done
if [ "$sano" != si ]; then
  echo
  echo "✋ el servicio no contesta en https://$KDS_BIND:$KDS_PUERTO_HTTPS/api/salud" >&2
  echo "   Mira: systemctl --user status $KDS_PREFIJO-tpv.service" >&2
  exit 1
fi
# Que el certificado valide contra la CA propia, no solo que haya TLS: es lo que decide si la
# tableta registrará el service worker (mejora 16). Con -k eso no se comprueba.
if [ -f "$KDS_CERT_DIR/ca.pem" ] &&
   curl -fsS --max-time 5 --cacert "$KDS_CERT_DIR/ca.pem" \
        --resolve "$KDS_SERVIDOR:$KDS_PUERTO_HTTPS:$KDS_BIND" \
        "https://$KDS_SERVIDOR:$KDS_PUERTO_HTTPS/api/salud" >/dev/null; then
  echo "· el certificado valida contra la CA propia ($KDS_CERT_DIR/ca.crt)"
  echo "  Instálala en las tabletas: $KDS_CERT_DIR/LEEME-CA.txt"
fi
echo "OK · https://$KDS_BIND:$KDS_PUERTO_HTTPS/   (el puerto $KDS_PUERTO_HTTP redirige aquí)"
echo "   Solo se atiende desde $KDS_REDES. Para cerrarlo también a nivel de red:"
echo "   sudo KDS_RED=$KDS_RED bash deploy/cortafuegos.sh"
