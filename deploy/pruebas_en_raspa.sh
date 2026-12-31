#!/usr/bin/env bash
# Corre las pruebas del backend en Raspa.
#
# En la Pecera (Windows) no se pueden correr: conftest.py necesita el cliente `mariadb` y un
# socket UNIX. Este guion copia el backend del árbol de trabajo a un directorio aparte de Raspa
# y lanza allí pytest. No toca la copia de producción (~/kds_tpv) ni la base de datos real:
# conftest crea y destruye `kds_tpv_test`.
#
#   sh deploy/pruebas_en_raspa.sh                  todas las pruebas
#   sh deploy/pruebas_en_raspa.sh pruebas/test_x.py -x    lo que se le pase va a pytest
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Cada agente que trabaje a la vez necesita SU directorio y SU base de datos de pruebas, o se
# pisan: el guion borra y recrea lo que hay en el directorio, y conftest hace DROP de la base.
REMOTO="${KDS_RASPA_DIR:-pruebas_mejoras_kds}"
# OJO: en Raspa el usuario `kds` solo tiene permisos sobre `kds_tpv_test` y `kds_tpv_test_%`.
# Un nombre fuera de ese patrón (p. ej. `kds_test_x`) falla con error de permisos.
BD="${KDS_TEST_DB:-kds_tpv_test}"
case "$BD" in kds_tpv_test|kds_tpv_test_*) ;; *)
  echo "✋ KDS_TEST_DB='$BD' no vale: tiene que empezar por kds_tpv_test" >&2; exit 2 ;;
esac

cd "$RAIZ"
# Va también el frontend: la aplicación monta esas carpetas como ficheros estáticos y sin
# ellas ni siquiera arranca para las pruebas. Y `deploy/`, porque hay pruebas que comprueban
# los guiones de instalación y de certificado.
tar cf - --exclude=__pycache__ --exclude=.pytest_cache backend frontend deploy |
  ssh raspa "rm -rf ~/$REMOTO/backend ~/$REMOTO/frontend ~/$REMOTO/deploy && mkdir -p ~/$REMOTO && tar xf - -C ~/$REMOTO"

# Entorno de pruebas propio, que hereda los paquetes del sistema y añade lo que declaran los dos
# ficheros de requisitos. Así no se toca el Python del sistema de Raspa.
#
# Las dependencias se instalan EN CADA EJECUCIÓN, no solo al crear el entorno, y los ficheros son
# la fuente y no una lista escrita aquí. Las dos cosas vienen de un fallo real: con `python-escpos`
# recién declarado en `requirements.txt`, este guion seguía instalando solo `segno`, así que en un
# entorno limpio caían 13 pruebas y solo pasaban en el venv de quien la había instalado a mano. Un
# verde que nadie más puede reproducir no es un verde. `pip install -r` sobre lo que ya está puesto
# no hace nada, así que cuesta un par de segundos y evita que vuelva a pasar.
ssh raspa "set -e
  cd ~/$REMOTO
  [ -x .venv/bin/python ] || python3 -m venv --system-site-packages .venv
  .venv/bin/pip -q install -r backend/requirements.txt -r backend/requirements-dev.txt
  cd backend && KDS_TEST_DB=$BD ../.venv/bin/python -m pytest ${*:-}"
# OJO: no se le pasa -q. `pytest.ini` ya lo trae, y dos -q equivalen a -qq, que esconde la
# línea del recuento («N passed, M failed»). Y al llamar a este guion, no lo metas en una
# tubería con `tail`: el estado de salida sería el de `tail` y verías un 0 engañoso.
