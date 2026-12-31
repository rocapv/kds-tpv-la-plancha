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

# Entorno de pruebas propio y **aislado de verdad**: ni los paquetes del usuario ni los del
# sistema. Así la suite corre contra lo que declaran los dos ficheros de requisitos y nada más.
#
# Esto se hizo en dos pasos y conviene saber por qué, porque el primero no bastaba:
#
#   1. `PYTHONNOUSERSITE=1` dejó fuera `~/.local`. Sin ello, `pip` daba por satisfechos los
#      requisitos directos con lo que hubiera en el directorio del usuario y no metía sus árboles de
#      dependencias, de modo que la suite acababa tirando de ahí —`pydantic`, `pluggy`, `sniffio`,
#      `click`— sin que nada lo dijera.
#   2. Pero el entorno se seguía creando con `--system-site-packages`, así que `lxml`, `pyyaml` y
#      `pillow` entraban por `/usr/lib/python3/dist-packages`. Estaban declarados y las versiones
#      cumplían, o sea que en una máquina limpia `pip install -r` los habría traído: lo que no era
#      hermético era la DEMOSTRACIÓN, y un `apt upgrade python3-lxml` podía mover el resultado sin
#      tocar una línea del repositorio. Y tenía un efecto de lado feo: con `pillow` heredada, la rama
#      de respaldo de `app/vision.py` —la que se usa cuando NO está— no se ejercitaba nunca.
#
# Cuesta dos minutos y medio la primera vez en Raspa (medido), y nada las siguientes.
#
# Las dependencias se instalan EN CADA EJECUCIÓN, no solo al crear el entorno, y los ficheros son
# la fuente y no una lista escrita aquí. Las dos cosas vienen de un fallo real: con `python-escpos`
# recién declarado en `requirements.txt`, este guion seguía instalando solo `segno`, así que en un
# entorno limpio caían 13 pruebas y solo pasaban en el venv de quien la había instalado a mano. Un
# verde que nadie más puede reproducir no es un verde. `pip install -r` sobre lo que ya está puesto
# no hace nada, así que cuesta un par de segundos y evita que vuelva a pasar.
# El entorno que ya existe NO se da por bueno: se comprueba que sea hermético y, si no lo es, se
# tira y se rehace. Esto también viene de un fallo real, del 31/12/2026: un `.venv` creado ANTES
# del arreglo de arriba —o sea, con `--system-site-packages`— pasaba el `[ -x .venv/bin/python ]`
# sin más y se reutilizaba tal cual, así que una pasada entera corrió con los paquetes del sistema
# creyéndose hermética. El guion decía una cosa y la máquina hacía otra, que es la peor clase de
# fallo que puede tener una herramienta de medir.
ssh raspa "set -e
  cd ~/$REMOTO
  grep -qx 'include-system-site-packages = false' .venv/pyvenv.cfg 2>/dev/null || rm -rf .venv
  [ -x .venv/bin/python ] || python3 -m venv .venv
  export PYTHONNOUSERSITE=1
  .venv/bin/pip -q install -r backend/requirements.txt -r backend/requirements-dev.txt
  cd backend && KDS_TEST_DB=$BD ../.venv/bin/python -m pytest ${*:-}"
# OJO: no se le pasa -q. `pytest.ini` ya lo trae, y dos -q equivalen a -qq, que esconde la
# línea del recuento («N passed, M failed»). Y al llamar a este guion, no lo metas en una
# tubería con `tail`: el estado de salida sería el de `tail` y verías un 0 engañoso.
