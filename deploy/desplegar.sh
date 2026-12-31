#!/usr/bin/env bash
# Despliegue con red de seguridad: copia → pruebas → reinicio → comprobación.
# Si las pruebas fallan, el servicio en marcha NO se toca.
#
#   desplegar.sh              despliega si las pruebas pasan
#   desplegar.sh --sin-copia  salta la copia previa (solo en pruebas)
#
# Desde la mejora 18 hay DOS puertas y no una: las pruebas de esta máquina (paso 3) y el resultado
# del servidor de integración para este commit (paso 1). Las dos tienen que estar en verde.
# ¿Por qué las dos, si las de aquí son las mismas? Porque no corren en el mismo sitio: las de esta
# máquina pasan con lo que haya instalado en esta máquina, y eso ha dado ya un verde que nadie más
# podía reproducir. El servidor de integración monta el entorno desde cero en cada subida.
#
# Si no se puede saber cómo le fue, NO se despliega. Un guion que ante la duda sigue adelante no es
# una red de seguridad: es una red de seguridad falsa, que es peor que no tener ninguna. Para un
# local sin internet está `KDS_SIN_CI=1`, que salta la puerta diciéndolo por pantalla.
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"

# Los nombres de las unidades y los puertos salen de `entorno.sh`, que es el único sitio donde se
# declaran. Hasta el 31/12/2026 este guion los llevaba ESCRITOS A MANO —`systemctl --user restart
# kds-tpv.service kds-tpv-http.service` y `https://$IP:8443/api/salud`—, y por eso el primer
# despliegue real en Raspa iba a fallar en el paso 5 de 5 **con el servicio ya actualizado**: allí
# esas dos unidades de usuario no existen (lo que corre es una unidad de SISTEMA tras Apache) y
# nadie escucha en el 8443. La mejora 15 quitó las rutas a mano de los demás guiones; este se
# quedó fuera, y además fuera de la lista `GUIONES` de `test_despliegue.py`, que es quien lo
# habría cantado.
#
# Se carga con `pipefail` apagado y luego se vuelve a encender, igual que en `copia.sh`: pipefail
# es decisión de ESTE guion y una tubería de lo que se cargue no puede tumbar un despliegue.
if [ -f "$DIR/deploy/entorno.sh" ]; then
  set +o pipefail
  . "$DIR/deploy/entorno.sh"
  set -o pipefail
fi

cd "$DIR/backend"

echo "══ 1/5 · Última ejecución de las pruebas en integración continua"
if [ "${KDS_SIN_CI:-}" = "1" ]; then
  echo "· saltada: KDS_SIN_CI=1 (esta máquina despliega sin comprobar integración continua)"
else
  CI="$(bash "$DIR/deploy/ci_estado.sh")"
  case "$CI" in
    exito) echo "· las pruebas de este commit pasaron en integración continua" ;;
    local)
      echo "✋ DESPLIEGUE ABORTADO: de integración continua no se sabe nada de este commit."
      echo "   Lo único que hay es que las pruebas pasaron EN ESTA MÁQUINA en un despliegue"
      echo "   anterior, y eso no cuenta: sería el despliegue aprobándose a sí mismo."
      echo "   Configura KDS_CI_REPO, o despliega con KDS_SIN_CI=1 asumiendo la comprobación."
      exit 1 ;;
    fallo)
      echo "✋ DESPLIEGUE ABORTADO: las pruebas de este commit FALLARON en integración continua."
      echo "   El servicio sigue con la versión anterior. Arregla y vuelve a subir."
      exit 1 ;;
    en_marcha)
      echo "✋ DESPLIEGUE ABORTADO: las pruebas de este commit todavía se están ejecutando."
      echo "   Espera a que terminen; no se despliega a medias."
      exit 1 ;;
    *)
      echo "✋ DESPLIEGUE ABORTADO: no se ha podido saber cómo le fue a este commit ($CI)."
      echo "   Configura KDS_CI_REPO y \`gh\` o KDS_CI_TOKEN, o despliega con KDS_SIN_CI=1 si"
      echo "   esta máquina no tiene internet y asumes la comprobación a mano."
      exit 1 ;;
  esac
fi

echo "══ 2/5 · Copia de seguridad previa"
if [ "${1:-}" = "--sin-copia" ]; then
  echo "· saltada a petición"
else
  bash "$DIR/deploy/copia.sh" incremental
fi

echo "══ 3/5 · Dependencias"
.venv/bin/pip install -q -r requirements.txt -r requirements-dev.txt

echo "══ 4/5 · Pruebas automáticas (sobre una BD de pruebas, no la real)"
if ! PYTHONNOUSERSITE=1 .venv/bin/python -m pytest; then
  printf '%s fallo %s\n' "$(git -C "$DIR" rev-parse HEAD 2>/dev/null)" "$(date -Is)" \
    > "$DIR/deploy/.ultima_ejecucion" 2>/dev/null || true
  echo
  echo "✋ DESPLIEGUE ABORTADO: las pruebas no pasan. El servicio sigue con la versión anterior."
  exit 1
fi

# Queda apuntado para `ci_estado.sh`: un local sin internet no puede preguntarle a GitHub, pero sí
# puede saber que las pruebas de ESTE commit pasaron aquí hace un rato.
printf '%s exito %s\n' "$(git -C "$DIR" rev-parse HEAD 2>/dev/null)" "$(date -Is)" \
  > "$DIR/deploy/.ultima_ejecucion" 2>/dev/null || true

echo "══ 5/5 · Reinicio y comprobación"
# ── Qué reiniciar: SE LE PREGUNTA A SYSTEMD, no se supone ──────────────────────────────────────
# El producto se instala de dos formas y hasta hoy este paso solo conocía una:
#   · «usuario»: unidades `--user`, y el TLS lo termina el propio uvicorn en KDS_PUERTO_HTTPS.
#     Es la VM Mint y cualquier instalación suelta, sin servidor web delante.
#   · «sistema»: una sola unidad de sistema con uvicorn en claro en KDS_PUERTO_API y un Apache
#     delante que pone el TLS. Es Raspa, donde el 8443 no lo escucha nadie **a propósito**.
# Preguntar cuesta dos `systemctl cat` y evita el fallo que de verdad iba a pasar. KDS_AMBITO
# fuerza uno de los dos si algún día hiciera falta.
AMBITO="${KDS_AMBITO:-}"
if [ -z "$AMBITO" ]; then
  if systemctl --user cat "$KDS_PREFIJO-tpv.service" >/dev/null 2>&1; then
    AMBITO=usuario
  elif systemctl cat "$KDS_PREFIJO-tpv.service" >/dev/null 2>&1; then
    AMBITO=sistema
  else
    echo "✋ DESPLIEGUE ABORTADO: no encuentro '$KDS_PREFIJO-tpv.service' ni como unidad de" >&2
    echo "   usuario ni como unidad de sistema. El código ya está actualizado y las pruebas" >&2
    echo "   pasaron; lo que falta es instalar el servicio: bash deploy/instalar.sh" >&2
    exit 1
  fi
fi

if [ "$AMBITO" = usuario ]; then
  SCTL=(systemctl --user)
  UNIDADES=("$KDS_PREFIJO-tpv.service" "$KDS_PREFIJO-tpv-http.service")
  SALUD="https://$KDS_BIND:$KDS_PUERTO_HTTPS/api/salud"
else
  SCTL=(sudo systemctl)
  UNIDADES=("$KDS_PREFIJO-tpv.service")
  # Se comprueba el puerto de la aplicación y no el 443 del servidor web: lo que este paso tiene
  # que demostrar es que la APLICACIÓN ha vuelto a levantar. Que Apache esté bien es otro asunto
  # y no se arregla reiniciando esto. Si hay dominio, abajo se comprueba además la cara pública.
  SALUD="http://127.0.0.1:$KDS_PUERTO_API/api/salud"
fi
[ -n "${KDS_SALUD_URL:-}" ] && SALUD="$KDS_SALUD_URL"
echo "· ámbito $AMBITO · unidades: ${UNIDADES[*]}"

"${SCTL[@]}" restart "${UNIDADES[@]}"

# Veinte intentos y no cinco: en una Raspberry Pi con faena el proceso tarda cerca de cincuenta
# segundos en escuchar (importar la aplicación y abrir la base). Con cinco intentos y dos
# segundos, este paso daba por muerto un servicio que estaba arrancando bien.
sleep 3
sano=no
printf '· esperando al servicio'
for intento in $(seq 1 20); do
  if curl -fsSk --max-time 5 "$SALUD" >/dev/null 2>&1; then printf '\n'; sano=si; break; fi
  printf '.'; sleep 3
done
if [ "$sano" != si ]; then
  echo
  echo "✋ El servicio no responde en $SALUD tras el reinicio." >&2
  if [ "$AMBITO" = usuario ]; then
    echo "   Revisa: journalctl --user -u $KDS_PREFIJO-tpv -n 50" >&2
  else
    echo "   Revisa: sudo journalctl -u $KDS_PREFIJO-tpv -n 50" >&2
  fi
  exit 1
fi
echo "· servicio arriba"
"${SCTL[@]}" is-active "${UNIDADES[@]}" ${KDS_UNIDAD_BD:+"$KDS_UNIDAD_BD"} || true

# Y si hay dominio, la cara que de verdad usa la gente. Aquí NO se aborta: la aplicación está
# arriba y el despliegue ha hecho su trabajo; un fallo aquí es del servidor web de delante y se
# avisa para que se mire, sin dejar el despliegue a medio camino.
if [ -n "${KDS_DOMINIO:-}" ]; then
  if curl -fs --max-time 5 "https://$KDS_DOMINIO/api/salud" >/dev/null 2>&1; then
    echo "DESPLEGADO · https://$KDS_DOMINIO/"
    exit 0
  fi
  echo "⚠ la aplicación responde, pero https://$KDS_DOMINIO/api/salud no. Mira el servidor" >&2
  echo "  web de delante (vhost, certificado, proxy). El despliegue en sí está hecho." >&2
fi
echo "DESPLEGADO · $SALUD"
exit 0
