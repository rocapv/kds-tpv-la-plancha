"""Freno al acceso: espera creciente y bloqueo por IP y por empleado (31_freno_acceso.sql).

Es el pendiente nº 1 del proyecto: `home.pr1.es` sirve el TPV a internet y la puerta es un PIN de
cuatro cifras. Lo que se vigila aquí:

  · que los primeros fallos **no** frenen a nadie (un freno que estorba al personal se desactiva);
  · que a partir del umbral haya que esperar, y que la espera **crezca**;
  · que al acumularse los fallos quede **bloqueado**, y que el bloqueo se levante al pasar el tiempo;
  · que el bloqueo valga por dirección **y** por empleado, y que **no diga si el empleado existe**;
  · que acertar borre la cuenta;
  · y que el frenazo y el bloqueo queden en la auditoría de la mejora 2.

Dos apaños necesarios, los dos explicados donde se usan: los umbrales se bajan con los ajustes (si
no, cada prueba duraría un cuarto de hora) y el paso del tiempo se simula envejeciendo las filas del
registro (una prueba no puede esperar diez minutos).
"""
import re

import pytest

PIN_MALO = "0417"
PIN_BUENO = "1111"            # Laura, la camarera de la semilla
NO_EXISTE = 987654            # número de empleado que no está dado de alta


def _db():
    """`app.db` importado dentro de la función: ver la nota de `test_factura.py`."""
    from app import db
    return db


def _intentos():
    from app import intentos
    return intentos


def _fallar(cliente, veces=1, empleado_id=None):
    """Falla al entrar, y devuelve la última respuesta."""
    r = None
    for _ in range(veces):
        if empleado_id is None:
            r = cliente.post("/api/login", json={"pin": PIN_MALO})
        else:
            r = cliente.post("/api/login",
                             json={"empleado_id": empleado_id, "contrasena": "no-es-esta-99"})
    return r


def _envejecer(segundos: int) -> None:
    """Mueve hacia atrás todo el registro de intentos.

    Es la única manera de probar «al pasar el tiempo se desbloquea»: una prueba no puede esperar
    diez minutos. Se mueve la columna `cuando`, que es justo lo que mira el freno, y no se toca el
    orden de los `id`, que es lo que decide qué fallos son posteriores al último acierto.
    """
    _db().q("UPDATE empleado_intentos SET cuando = cuando - INTERVAL %s SECOND", (segundos,))


@pytest.fixture(autouse=True)
def registro_limpio(base_de_pruebas):
    """El registro vacío antes y después.

    Aquí todo el mundo viene de la misma dirección («testclient»), así que un fallo dejado por esta
    prueba frenaría a la siguiente —y a las de los otros ficheros—. Se vacía al entrar y al salir.
    """
    _db().q("DELETE FROM empleado_intentos")
    yield
    _db().q("DELETE FROM empleado_intentos")


@pytest.fixture
def freno_corto(cliente, encargado):
    """Umbrales pequeños: frena a los 2 fallos y bloquea a los 4, diez minutos.

    Los de verdad (5 y 12) están puestos para no estorbar al personal, y con ellos cada prueba
    tendría que fallar doce veces. Lo que se prueba es el mecanismo, no los números, y los números
    son ajustes precisamente para poder cambiarlos.
    """
    # Pocos fallos (2 para frenar, 4 para bloquear) pero esperas HOLGADAS: la prueba no espera a que
    # pasen, las salta envejeciendo el registro. Con esperas cortas —4 s— la comprobación de que una
    # dirección «está frenada ahora mismo» se volvía una carrera contra el reloj: en una Raspberry
    # con cuatro suites a la vez, dos intentos y una consulta tardan más de eso y la prueba fallaría
    # sin que nada estuviera roto.
    cortos = {"freno_fallos": "2", "freno_espera_s": "30", "freno_espera_max_s": "60",
              "freno_bloqueo_fallos": "4", "freno_bloqueo_min": "10", "freno_ventana_min": "60"}
    antes = cliente.get("/api/ajustes", headers=encargado).json()
    for clave, valor in cortos.items():
        r = cliente.put(f"/api/ajustes/{clave}", headers=encargado, json={"valor": valor})
        assert r.status_code == 200, r.text
    _db().q("DELETE FROM empleado_intentos")     # el login del encargado ya ha dejado su fila
    yield {k: int(v) for k, v in cortos.items()}
    for clave in cortos:
        cliente.put(f"/api/ajustes/{clave}", headers=encargado, json={"valor": antes[clave]})


# ─────────────── La espera, que crece ───────────────
def test_los_primeros_fallos_no_frenan_a_nadie(cliente, freno_corto):
    """Equivocarse una vez es lo normal en una barra; no se castiga.

    Con el umbral en 2, un solo fallo no puede estorbar: ni al siguiente intento, que se sigue
    comprobando y contesta 401, ni al PIN bueno, que entra.
    """
    assert _fallar(cliente).status_code == 401
    assert cliente.post("/api/login", json={"pin": PIN_BUENO}).status_code == 200


def test_pasado_el_umbral_hay_que_esperar(cliente, freno_corto):
    _fallar(cliente, 2)
    r = cliente.post("/api/login", json={"pin": PIN_MALO})
    assert r.status_code == 429, r.text
    assert "Retry-After" in r.headers
    espera = int(r.headers["Retry-After"])
    assert 0 < espera <= freno_corto["freno_espera_s"]
    # El PIN bueno tampoco pasa mientras dura la espera: si pasara, el freno no frenaría.
    assert cliente.post("/api/login", json={"pin": PIN_BUENO}).status_code == 429


def test_la_espera_crece_con_cada_fallo(cliente, freno_corto):
    _fallar(cliente, 2)
    primera = int(cliente.post("/api/login", json={"pin": PIN_MALO}).headers["Retry-After"])
    _envejecer(120)                     # pasa el rato y se vuelve a dejar probar
    _fallar(cliente, 1)                 # tercer fallo seguido
    segunda = int(cliente.post("/api/login", json={"pin": PIN_MALO}).headers["Retry-After"])
    assert segunda > primera, "la espera tiene que doblar, no quedarse igual"


def test_la_espera_tiene_tope():
    """Sin tope, veinte fallos pedirían esperar días: eso ya no frena, inutiliza."""
    espera = _intentos()._espera_de
    cfg = {"freno_fallos": 2, "freno_espera_s": 4, "freno_espera_max_s": 30,
           "freno_bloqueo_fallos": 99, "freno_bloqueo_min": 10, "freno_ventana_min": 60}
    assert espera(1, cfg) == 0
    assert espera(2, cfg) == 4 and espera(3, cfg) == 8 and espera(4, cfg) == 16
    assert espera(5, cfg) == 30 and espera(20, cfg) == 30


# ─────────────── El bloqueo ───────────────
def test_al_acumular_fallos_queda_bloqueado(cliente, freno_corto):
    for _ in range(freno_corto["freno_bloqueo_fallos"]):
        _fallar(cliente, 1)
        _envejecer(120)                 # se deja pasar la espera para poder volver a fallar
    r = cliente.post("/api/login", json={"pin": PIN_BUENO})
    assert r.status_code == 429, r.text
    # Ya no son segundos: son los minutos del bloqueo.
    assert int(r.headers["Retry-After"]) > freno_corto["freno_espera_max_s"]


def test_el_bloqueo_se_levanta_al_pasar_el_tiempo(cliente, freno_corto):
    for _ in range(freno_corto["freno_bloqueo_fallos"]):
        _fallar(cliente, 1)
        _envejecer(120)
    assert cliente.post("/api/login", json={"pin": PIN_BUENO}).status_code == 429
    _envejecer(freno_corto["freno_bloqueo_min"] * 60 + 60)
    r = cliente.post("/api/login", json={"pin": PIN_BUENO})
    assert r.status_code == 200, r.text


def test_acertar_borra_la_cuenta_de_fallos(cliente, freno_corto):
    """La camarera que se equivoca, acierta y vuelve a equivocarse no está atacando a nadie."""
    _fallar(cliente, 1)
    assert cliente.post("/api/login", json={"pin": PIN_BUENO}).status_code == 200
    _fallar(cliente, 1)
    assert cliente.post("/api/login", json={"pin": PIN_BUENO}).status_code == 200


# ─────────────── Por empleado, y sin decir quién existe ───────────────
def test_el_freno_por_empleado_no_depende_de_la_direccion(freno_corto):
    """Un ataque repartido entre muchas direcciones contra una persona también se frena.

    Se escribe el registro a mano porque el cliente de pruebas sale siempre de la misma dirección
    («testclient») y con una sola no se puede enseñar que las dos cuentas son independientes.
    """
    db, intentos = _db(), _intentos()
    for n in range(freno_corto["freno_bloqueo_fallos"]):
        db.q("""INSERT INTO empleado_intentos (ip, via, ok, empleado_id)
                VALUES (%s,'contrasena',0,%s)""", (f"203.0.113.{n}", NO_EXISTE))
    # Desde una dirección que no ha fallado nunca, pero con ese número de empleado: frenado.
    assert intentos.freno("198.51.100.7", NO_EXISTE)
    # Y esa misma dirección, sin decir ningún número de empleado, pasa sin problema.
    assert intentos.freno("198.51.100.7") is None


def test_el_freno_no_dice_si_el_empleado_existe(cliente, camarero, freno_corto):
    """La respuesta tiene que ser la misma palabra por palabra para un número real y uno inventado.

    Si el bloqueo de un número existente dijera algo distinto del de uno inventado, el propio freno
    sería la lista de empleados dados de alta.
    """
    yo = cliente.get("/api/yo", headers=camarero).json()
    real = yo["id"]
    respuestas, crudas = {}, {}
    for quien in (real, NO_EXISTE):
        _db().q("DELETE FROM empleado_intentos")
        for _ in range(freno_corto["freno_bloqueo_fallos"]):
            r = _fallar(cliente, 1, empleado_id=quien)
            assert r.status_code == 401, r.text
            assert r.json()["detail"] == "Número de empleado o contraseña incorrectos"
            _envejecer(120)
        frenada = cliente.post("/api/login",
                               json={"empleado_id": quien, "contrasena": "no-es-esta-99"})
        assert frenada.status_code == 429, frenada.text
        crudas[quien] = frenada.json()["detail"]
        # Los segundos que faltan se quitan de la comparación: los dos bloqueos no empezaron en el
        # mismo instante, así que uno puede decir 480 y el otro 479 sin que eso signifique nada.
        # Lo que tiene que ser idéntico es el TEXTO, que es lo que podría delatar al empleado.
        respuestas[quien] = re.sub(r"\d+", "N", crudas[quien])
    assert respuestas[real] == respuestas[NO_EXISTE]
    assert respuestas[real] == "Demasiados intentos seguidos. Vuelve a probar dentro de N s."
    # Y no nombra a nadie: ni el nombre del empleado real, ni «empleado», ni «existe».
    for palabra in (yo["nombre"], "empleado", "existe", "PIN"):
        assert palabra not in crudas[real], f"el aviso no debería decir «{palabra}»"


def test_un_pin_bueno_de_un_empleado_bloqueado_no_abre_sesion(cliente, camarero, freno_corto):
    """El bloqueo por empleado se saltaría tecleando cuatro cifras si no se mirara también ahí."""
    db = _db()
    laura = cliente.get("/api/yo", headers=camarero).json()["id"]
    for _ in range(freno_corto["freno_bloqueo_fallos"]):
        _fallar(cliente, 1, empleado_id=laura)
        _envejecer(120)
    # Se le quita el freno a la DIRECCIÓN (una entrada buena de otra persona desde el mismo sitio),
    # para que lo que quede frenando sea solo el empleado y la prueba mida lo que dice medir.
    otro = db.q1("SELECT id FROM empleados WHERE id<>%s AND activo ORDER BY id LIMIT 1", (laura,))
    db.q("INSERT INTO empleado_intentos (ip, via, ok, empleado_id) VALUES ('testclient','pin',1,%s)",
         (otro["id"],))
    assert _intentos().freno("testclient") is None, "la dirección ya no debería estar frenada"

    sesiones = db.q1("SELECT COUNT(*) AS n FROM sesiones")["n"]
    r = cliente.post("/api/login", json={"pin": PIN_BUENO})
    assert r.status_code == 429, r.text
    assert db.q1("SELECT COUNT(*) AS n FROM sesiones")["n"] == sesiones, \
        "un intento frenado no puede dejar una sesión abierta detrás"


# ─────────────── Lo que queda escrito ───────────────
def test_el_frenazo_y_el_bloqueo_quedan_en_la_auditoria(cliente, encargado, freno_corto):
    db = _db()
    db.q("DELETE FROM empleado_intentos")
    # Se mira solo lo apuntado DE AQUÍ EN ADELANTE, por `id`. No se puede limpiar la tabla antes,
    # como se hace con el registro de intentos, porque el registro de auditoría **no se puede
    # borrar** (ese es justamente el punto de la mejora 2): las pruebas anteriores de este fichero
    # ya han dejado sus frenazos ahí y contarlos todos no mediría nada.
    tope = db.q1("SELECT COALESCE(MAX(id),0) AS n FROM auditoria")["n"]
    for _ in range(freno_corto["freno_bloqueo_fallos"]):
        _fallar(cliente, 1)
        _envejecer(120)
    hoy = db.q("""SELECT accion, antes, despues, detalle, ip FROM auditoria
                  WHERE id > %s AND accion IN ('acceso_frenado','acceso_bloqueado')
                  ORDER BY id""", (tope,))
    acciones = [f["accion"] for f in hoy]
    assert "acceso_frenado" in acciones, "el momento en que empieza a frenar tiene que apuntarse"
    assert "acceso_bloqueado" in acciones, "y el bloqueo, también"
    bloqueo = next(f for f in hoy if f["accion"] == "acceso_bloqueado")
    assert bloqueo["ip"] == "testclient" and "min" in bloqueo["despues"]
    # Un apunte por salto, no uno por intento: si no, un ataque de mil intentos tapa el día entero.
    assert acciones.count("acceso_bloqueado") == 1
    # Y se ve desde la pantalla de auditoría.
    d = cliente.get("/api/seguridad/auditoria?accion=acceso_bloqueado", headers=encargado).json()
    assert d["total"] >= 1


def test_el_encargado_ve_como_esta_puesto_el_freno(cliente, encargado, camarero, freno_corto):
    _fallar(cliente, freno_corto["freno_fallos"])
    r = cliente.get("/api/seguridad/freno", headers=encargado)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["ajustes"]["freno_bloqueo_fallos"] == freno_corto["freno_bloqueo_fallos"]
    assert any(f["ip"] == "testclient" for f in d["frenadas"])
    assert cliente.get("/api/seguridad/freno", headers=camarero).status_code == 403
    assert cliente.get("/api/seguridad/freno").status_code == 401


def test_una_peticion_mal_formada_no_cuenta_como_fallo(cliente, freno_corto):
    """Un 422 no es un intento: si contara, bastaría con mandar basura para bloquear al local."""
    antes = _db().q1("SELECT COUNT(*) AS n FROM empleado_intentos")["n"]
    assert cliente.post("/api/login", json={}).status_code == 422
    assert _db().q1("SELECT COUNT(*) AS n FROM empleado_intentos")["n"] == antes
