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
import time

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
              "freno_bloqueo_fallos": "4", "freno_bloqueo_min": "10", "freno_ventana_min": "60",
              "freno_pin_fallos": "8", "freno_pin_min": "30"}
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


# ─────────────── El PIN, que no se puede probar a ciegas ───────────────
def test_el_pin_se_cierra_a_internet_cuando_el_local_lleva_demasiados_fallos(cliente, freno_corto):
    """El agujero de verdad del PIN: rotar direcciones.

    Un fallo de PIN no sabe a quién iba, así que por empleado no se cuenta, y por dirección quien
    tenga una lista de IP tiene doce intentos por cuarto de hora **y por cada una**: diez mil
    combinaciones de cuatro cifras salen en horas. La tercera cuenta —fallos de PIN de todo el
    local, sin mirar de dónde vienen— cierra el PIN a lo que venga de fuera.

    Los fallos se escriben a mano repartidos entre direcciones distintas, que es justo lo que no se
    puede reproducir con el cliente de pruebas: sale siempre de «testclient».
    """
    db, intentos = _db(), _intentos()
    for n in range(freno_corto["freno_pin_fallos"]):
        db.q("INSERT INTO empleado_intentos (ip, via, ok) VALUES (%s,'pin',0)",
             (f"203.0.113.{n % 250}",))
    pin = intentos.fallos_de_pin_en_el_local()
    assert pin["cerrado_fuera"] is True and pin["quedan"] > 0

    # Desde fuera, ni con el PIN bueno.
    r = cliente.post("/api/login", json={"pin": PIN_BUENO})
    assert r.status_code == 429, r.text
    # Pero desde la red del local se sigue entrando: si no, esto no se podría dejar puesto.
    assert intentos.freno("192.168.1.40") is None
    assert intentos.fallos_de_pin_en_el_local()["cerrado_fuera"] is True


def test_un_acierto_no_borra_la_cuenta_global_de_pin(freno_corto):
    """El que acierta es la camarera y el que falla es otro: si un acierto la reiniciara, bastaría
    con que el local estuviera trabajando para dejar la puerta abierta."""
    db, intentos = _db(), _intentos()
    for n in range(freno_corto["freno_pin_fallos"]):
        db.q("INSERT INTO empleado_intentos (ip, via, ok) VALUES (%s,'pin',0)", (f"198.51.100.{n % 250}",))
    db.q("INSERT INTO empleado_intentos (ip, via, ok, empleado_id) VALUES ('192.168.1.40','pin',1,1)")
    assert intentos.fallos_de_pin_en_el_local()["cerrado_fuera"] is True


def test_una_entrada_buena_con_pin_no_borra_la_cuenta_de_contrasenas(cliente, camarero, freno_corto):
    """En un bar el PIN se teclea cada pocos minutos: si contara, el bloqueo por contraseña se
    reiniciaba solo una y otra vez y no bloqueaba nunca."""
    laura = cliente.get("/api/yo", headers=camarero).json()["id"]
    intentos = _intentos()
    for _ in range(freno_corto["freno_bloqueo_fallos"]):
        _fallar(cliente, 1, empleado_id=laura)
        _envejecer(120)
    assert intentos.freno_de_empleado(laura), "debería estar bloqueada por contraseña"
    # Entra con el PIN desde la red del local (se apunta a mano: el cliente de pruebas no puede
    # cambiar de dirección) y la cuenta de CONTRASEÑAS no se toca.
    _db().q("INSERT INTO empleado_intentos (ip, via, ok, empleado_id) VALUES ('192.168.1.40','pin',1,%s)",
            (laura,))
    assert intentos.freno_de_empleado(laura), "un PIN bueno no puede borrar los fallos de contraseña"


def test_un_pin_bueno_de_alguien_bloqueado_deja_rastro(cliente, camarero, freno_corto):
    """Era el suceso que no se veía en ninguna parte: alguien sabe un PIN bueno mientras esa
    persona está bloqueada."""
    db = _db()
    laura = cliente.get("/api/yo", headers=camarero).json()["id"]
    for _ in range(freno_corto["freno_bloqueo_fallos"]):
        _fallar(cliente, 1, empleado_id=laura)
        _envejecer(120)
    otro = db.q1("SELECT id FROM empleados WHERE id<>%s AND activo ORDER BY id LIMIT 1", (laura,))
    db.q("INSERT INTO empleado_intentos (ip, via, ok, empleado_id) VALUES ('testclient','pin',1,%s)",
         (otro["id"],))
    tope_aud = db.q1("SELECT COALESCE(MAX(id),0) AS n FROM auditoria")["n"]

    assert cliente.post("/api/login", json={"pin": PIN_BUENO}).status_code == 429
    rastro = db.q1("""SELECT via, ok, empleado_id FROM empleado_intentos
                      ORDER BY id DESC LIMIT 1""")
    assert rastro["via"] == "pin_frenado" and not rastro["ok"] and rastro["empleado_id"] == laura
    apunte = db.q1("""SELECT antes, despues FROM auditoria
                      WHERE id > %s AND accion='acceso_bloqueado' ORDER BY id DESC LIMIT 1""",
                   (tope_aud,))
    assert apunte and apunte["antes"] == "PIN correcto"


def test_el_rastro_del_pin_frenado_no_alarga_el_bloqueo(cliente, camarero, freno_corto):
    """Si contara como un fallo más, cada intento negado alargaría el bloqueo y la persona no
    saldría nunca. Por eso tiene vía propia y las cuentas lo excluyen."""
    db, intentos = _db(), _intentos()
    laura = cliente.get("/api/yo", headers=camarero).json()["id"]
    antes = intentos.fallos_seguidos(empleado_id=laura, via="contrasena")["fallos"]
    db.q("""INSERT INTO empleado_intentos (ip, via, ok, empleado_id)
            VALUES ('testclient','pin_frenado',0,%s)""", (laura,))
    assert intentos.fallos_seguidos(empleado_id=laura, via="contrasena")["fallos"] == antes
    # Y tampoco cuenta como fallo de PIN: la vía es otra.
    pin_antes = intentos.fallos_de_pin_en_el_local()["fallos"]
    db.q("""INSERT INTO empleado_intentos (ip, via, ok, empleado_id)
            VALUES ('testclient','pin_frenado',0,%s)""", (laura,))
    assert intentos.fallos_de_pin_en_el_local()["fallos"] == pin_antes


# ─────────────── Lo que queda escrito ───────────────
def test_el_frenazo_y_el_bloqueo_quedan_en_la_auditoria(cliente, encargado, freno_corto):
    """El salto de umbral queda apuntado, y una sola vez.

    Dos cuidados en el montaje, los dos por la misma razón: **el registro de auditoría no se puede
    limpiar** —ese es justamente el punto de la mejora 2—, así que una prueba que dependa de «aquí
    todavía no hay ningún apunte de esto» no puede vaciarlo antes.

      · Se mira solo lo apuntado de aquí en adelante, por `id`.
      · Y se usa un NÚMERO DE EMPLEADO que no usa ninguna otra prueba. Si se usara el sujeto de
        siempre («testclient», sin empleado), el apunte único por ventana que se añadió para que
        `>=` no deje un renglón por intento lo habrían gastado ya las pruebas de más arriba, y esta
        no vería nada. Eso fue exactamente lo que pasó la primera vez.
    """
    db = _db()
    numero = 555001
    db.q("DELETE FROM empleado_intentos")
    tope = db.q1("SELECT COALESCE(MAX(id),0) AS n FROM auditoria")["n"]
    for _ in range(freno_corto["freno_bloqueo_fallos"]):
        _fallar(cliente, 1, empleado_id=numero)
        _envejecer(120)
    hoy = db.q("""SELECT accion, antes, despues, detalle, ip FROM auditoria
                  WHERE id > %s AND accion IN ('acceso_frenado','acceso_bloqueado')
                    AND empleado_id <=> %s
                  ORDER BY id""", (tope, numero))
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


def test_el_bloqueo_se_apunta_aunque_la_cuenta_salte_de_golpe(cliente, freno_corto):
    """Con el salto medido con `==` exacto, dos fallos a la vez llevaban la cuenta de 11 a 13 y el
    bloqueo **no se apuntaba**. Ahora es `>=`, y para que eso no deje un renglón por intento se
    comprueba que no haya ya uno del mismo suceso en la ventana."""
    db = _db()
    numero = 555002          # otro sujeto propio, por lo mismo que en la prueba de arriba
    tope = db.q1("SELECT COALESCE(MAX(id),0) AS n FROM auditoria")["n"]
    # Se salta el umbral de golpe: se escriben a mano más fallos de los que hacen falta, para que
    # la cuenta pase del umbral sin detenerse en él. Con `==` exacto, aquí no se apuntaba nada.
    for _ in range(freno_corto["freno_bloqueo_fallos"] + 3):
        db.q("""INSERT INTO empleado_intentos (ip, via, ok, empleado_id)
                VALUES ('testclient','contrasena',0,%s)""", (numero,))
    def _apuntes():
        return db.q("""SELECT accion FROM auditoria
                       WHERE id > %s AND accion='acceso_bloqueado' AND empleado_id <=> %s""",
                    (tope, numero))
    _intentos().apuntar_el_frenazo("testclient", numero)
    assert len(_apuntes()) == 1, "el bloqueo tiene que apuntarse una vez, ni cero ni dos"
    # Y repetir no añade otro: el mismo suceso dentro de la ventana no se apunta dos veces.
    _intentos().apuntar_el_frenazo("testclient", numero)
    assert len(_apuntes()) == 1


def test_un_numero_de_empleado_que_no_existe_cuesta_lo_mismo_que_uno_real(cliente, camarero):
    """La defensa contra el cronómetro, medida.

    `auth._clave_de_pega()` existe para que responder «ese número no existe» tarde lo mismo que
    «esa contraseña no es»: si no, el reloj diría qué números están dados de alta y el bloqueo que
    no revela si el usuario existe se saltaría con un cronómetro. Sin esta prueba, quitar la
    función entera no rompía nada.

    Se mide un suelo, no una proporción: 200.000 vueltas de pbkdf2 no bajan de unas decenas de
    milisegundos en ninguna máquina donde esto corra, y comparar dos tiempos entre sí en una
    Raspberry con cuatro suites a la vez sería una prueba que falla sola.
    """
    from app.auth import _clave_de_pega, clave_correcta
    pega = _clave_de_pega()
    assert pega.startswith("pbkdf2$") and clave_correcta("lo-que-sea-99", pega) is False
    assert _clave_de_pega() is pega, "se calcula una vez por proceso, no en cada intento"

    t0 = time.monotonic()
    r = cliente.post("/api/login", json={"empleado_id": NO_EXISTE, "contrasena": "no-es-esta-99"})
    tarda = time.monotonic() - t0
    assert r.status_code == 401
    assert tarda > 0.02, (f"responder a un número inexistente ha tardado {tarda*1000:.0f} ms: "
                          "no se ha calculado el pbkdf2 y el reloj delata qué números existen")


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
