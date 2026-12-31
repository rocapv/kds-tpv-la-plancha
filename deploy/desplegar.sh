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
# El servicio escucha solo en la IP de la LAN, así que la comprobación va por ahí.
IP="$(hostname -I | awk '{print $1}')"
systemctl --user restart kds-tpv.service kds-tpv-http.service
sleep 3
for intento in 1 2 3 4 5; do
  if curl -fsSk "https://$IP:8443/api/salud" >/dev/null; then
    echo "· servicio arriba"
    systemctl --user is-active kds-mariadb kds-tpv kds-tpv-http
    echo "DESPLEGADO · https://$IP:8443/"
    exit 0
  fi
  sleep 2
done
echo "✋ El servicio no responde tras el reinicio. Revisa: journalctl --user -u kds-tpv -n 50" >&2
exit 1
