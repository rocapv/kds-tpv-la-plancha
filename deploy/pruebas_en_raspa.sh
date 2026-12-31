#!/usr/bin/env bash
# Corre las pruebas del backend en Raspa.
#
# En la Pecera (Windows) no se pueden correr: conftest.py necesita el cliente `mariadb` y un
# socket UNIX. Este guion copia el backend del árbol de trabajo a un directorio aparte de Raspa
# y lanza allí pytest. No toca la copia de producción (~/kds_tpv) ni la base de datos real:
# conftest crea y destruye `kds_tpv_test`.
#
#   sh deploy/pruebas_en_raspa.sh                  todas las pruebas (unos 14 minutos)
#   sh deploy/pruebas_en_raspa.sh pruebas/test_x.py -x    lo que se le pase va a pytest
#
# La suite entera tarda del orden de un CUARTO DE HORA en Raspa, no dos minutos: hay que esperarla.
# Si se lanza en segundo plano, no se mira el fichero de salida cada poco: se espera al final.
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Cada agente que trabaje a la vez necesita SU directorio y SU base de datos de pruebas, o se
# pisan: el guion borra y recrea lo que hay en el directorio, y conftest hace DROP de la base.
REMOTO="${KDS_RASPA_DIR:-pruebas_mejoras_kds}"
# El nombre se valida igual que la base, y por un motivo más serio: abajo se usa dentro de un
# `rm -rf ~/$REMOTO/...`. Un valor con `/` o con `..` dentro convertiría esa línea en un borrado en
# cualquier parte del disco del usuario. Solo letras, números, guiones y guiones bajos.
case "$REMOTO" in
  *[!A-Za-z0-9_-]*|"")
    echo "✋ KDS_RASPA_DIR='$REMOTO' no vale: solo letras, números, '-' y '_'" >&2; exit 2 ;;
esac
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
#
# Desde la mejora 18 van además `.github` y `.gitignore`: hay pruebas que comprueban el flujo de
# integración continua y que la marca de resultados no se commitea. **Lo que se prueba tiene que
# viajar**; si no, esas pruebas se saltarían o fallarían aquí por no encontrar el fichero, que es
# el peor de los dos mundos.
tar cf - --exclude=__pycache__ --exclude=.pytest_cache backend frontend deploy .github .gitignore |
  ssh raspa "rm -rf ~/$REMOTO/backend ~/$REMOTO/frontend ~/$REMOTO/deploy ~/$REMOTO/.github &&
             mkdir -p ~/$REMOTO && tar xf - -C ~/$REMOTO"

# Entorno de pruebas propio, que hereda los paquetes del SISTEMA y añade lo que declaran los dos
# ficheros de requisitos. Así no se toca el Python del sistema de Raspa.
#
# `PYTHONNOUSERSITE=1` deja fuera `~/.local`, y eso cambia las cosas: sin ello, `pip` daba por
# satisfechos los requisitos directos con lo que hubiera en el directorio del usuario y no metía sus
# árboles de dependencias, de modo que la suite acababa tirando de `~/.local` —`pydantic`, `pluggy`,
# `sniffio`, `click`— sin que nada lo dijera. El resultado podía cambiar porque alguien actualizara
# un paquete suyo, sin tocar una línea del repositorio. Con la variable puesta, lo que no esté
# declarado falla aquí y no en la máquina de otro.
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
  export PYTHONNOUSERSITE=1
  .venv/bin/pip -q install -r backend/requirements.txt -r backend/requirements-dev.txt
  cd backend && KDS_TEST_DB=$BD ../.venv/bin/python -m pytest ${*:-}"
# OJO: no se le pasa -q. `pytest.ini` ya lo trae, y dos -q equivalen a -qq, que esconde la
# línea del recuento («N passed, M failed»). Y al llamar a este guion, no lo metas en una
# tubería con `tail`: el estado de salida sería el de `tail` y verías un 0 engañoso.
