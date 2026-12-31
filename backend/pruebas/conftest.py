"""Preparación de las pruebas.

Las pruebas NO tocan la base de datos real: se crea `kds_tpv_test` desde el mismo SQL que
usa producción, se llena con los datos de ejemplo y se destruye al terminar. Así una prueba
no puede estropear un servicio en marcha ni depender de lo que haya vendido el local hoy.
"""
import os
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
BD_PRUEBAS = os.getenv("KDS_TEST_DB", "kds_tpv_test")
def _socket() -> str:
    """El socket de MariaDB, que no está en el mismo sitio en cada máquina.

    En la VM Mint no había root, así que el proyecto levantaba su propia MariaDB de usuario;
    en Raspa usa la del sistema. Se coge el primero que exista para que las pruebas se puedan
    lanzar a mano en cualquiera de las dos sin acordarse de exportar nada.
    """
    if os.getenv("KDS_DB_SOCKET"):
        return os.environ["KDS_DB_SOCKET"]
    for ruta in (Path.home() / ".local/share/kds-mariadb/kds.sock",
                 Path("/run/mysqld/mysqld.sock"), Path("/var/run/mysqld/mysqld.sock")):
        if ruta.exists():
            return str(ruta)
    return str(Path.home() / ".local/share/kds-mariadb/kds.sock")


SOCKET = _socket()


def mariadb(*args, entrada=None):
    return subprocess.run(["mariadb", f"--socket={SOCKET}", "--skip-ssl", *args],
                          input=entrada, capture_output=True, text=True, check=True)


def _apuntar_el_esquema():
    """Apunta en `esquema_version` lo que se acaba de aplicar a mano, con su huella.

    Aquí los ficheros se aplican uno a uno con el cliente, sin pasar por `app/migraciones.py`, y eso
    está bien —la base de pruebas se levanta de cero, no se migra— pero deja la tabla de versiones
    VACÍA. Desde la mejora 19 eso ya no es un detalle interno: el arranque, `/api/salud` y
    `/api/parque` miran esa tabla, así que una base de pruebas sin apuntar diría «faltan 40
    migraciones por aplicar» teniendo el esquema entero puesto. Una base de pruebas que miente sobre
    su propio estado hace inútil cualquier prueba de lo que la lee.

    La huella se calcula con la función del aplicador, no con otra copia del mismo SHA-256: si un día
    cambia cómo se calcula, esto cambia con ella y no se queda mintiendo por su cuenta.
    """
    from app import migraciones as mig

    filas = [f"({mig.comilla(f.name)}, {mig.comilla(mig.huella_de(f))}, "
             f"'apuntada por la fixture de pruebas: el esquema se levanta de cero')"
             for f in mig.ficheros(RAIZ) if f.name not in mig.A_MANO]
    mariadb(BD_PRUEBAS, "-e", "INSERT IGNORE INTO esquema_version (fichero, huella, notas) "
                              "VALUES " + ", ".join(filas))


@pytest.fixture(scope="session", autouse=True)
def base_de_pruebas():
    mariadb("-e", f"DROP DATABASE IF EXISTS `{BD_PRUEBAS}`; "
                  f"CREATE DATABASE `{BD_PRUEBAS}` CHARACTER SET utf8mb4 COLLATE utf8mb4_spanish_ci")
    for guion in sorted((RAIZ / "sql").glob("*.sql")):
        mariadb(BD_PRUEBAS, entrada=guion.read_text(encoding="utf-8"))
    _apuntar_el_esquema()
    os.environ["KDS_DB_NAME"] = BD_PRUEBAS
    os.environ["KDS_DB_SOCKET"] = SOCKET
    # el usuario del sistema entra por socket; en un servidor con root sería el usuario 'kds'
    os.environ.setdefault("KDS_DB_USER", os.getenv("USER") or "kds")
    # El cliente de pruebas no tiene IP: se presenta como "testclient" y la guarda de red
    # lo rechazaría. Se permite solo aquí, nunca en el servicio real.
    os.environ["KDS_HOSTS"] = "testclient"
    yield
    mariadb("-e", f"DROP DATABASE `{BD_PRUEBAS}`")


@pytest.fixture(scope="session")
def cliente(base_de_pruebas):
    from fastapi.testclient import TestClient

    from app.main import app
    with TestClient(app) as c:
        yield c


def _token(cliente, pin):
    r = cliente.post("/api/login", json={"pin": pin})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


@pytest.fixture
def camarero(cliente):
    return _token(cliente, "1111")


@pytest.fixture
def cocina(cliente):
    return _token(cliente, "3333")


@pytest.fixture
def encargado(cliente):
    return _token(cliente, "9999")


_turno = 0


def mesa_libre(cliente, camarero):
    """Una mesa sin pedido abierto, y **no siempre la misma**.

    Si no queda ninguna, el mensaje lo dice claro: es señal de que alguna prueba se ha dejado un
    pedido abierto.

    Devolver siempre la primera libre parecía inofensivo, porque cada prueba deja la mesa como la
    encontró. Pero los topes del pedido desde el móvil se cuentan **por mesa y por hora**: con
    quince pruebas seguidas sentadas en la S1, a la decimotercera comanda salta el tope y falla una
    prueba que no iba de eso. Repartirlas se parece más a un servicio de verdad —trece mesas, gente
    en varias— y el tope se sigue midiendo donde le toca, en `test_pedido_cliente`.
    """
    global _turno
    mesas = cliente.get("/api/mesas", headers=camarero).json()
    libres = [m for m in mesas if not m["pedido_id"]]
    assert libres, "no quedan mesas libres: alguna prueba no ha cerrado su pedido"
    _turno += 1
    return libres[_turno % len(libres)]


@pytest.fixture
def pedido_enviado(cliente, camarero):
    """Pedido con dos líneas ya en cocina: el estado desde el que se cobra.

    Al terminar la prueba se anula si sigue abierto, para devolver la mesa. Sin esto, las
    pruebas se pisan entre ellas y la número treinta y tantos se queda sin sitio donde sentar.
    """
    pid = cliente.post("/api/pedidos", headers=camarero,
                       json={"tipo": "sala", "mesa_id": mesa_libre(cliente, camarero)["id"]}).json()["id"]
    for producto, cantidad in ((2, 2), (15, 1)):
        cliente.post(f"/api/pedidos/{pid}/lineas", headers=camarero,
                     json={"producto_id": producto, "cantidad": cantidad})
    cliente.post(f"/api/pedidos/{pid}/enviar", headers=camarero)
    yield pid
    if cliente.get(f"/api/pedidos/{pid}", headers=camarero).json()["estado"] == "abierto":
        cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)
