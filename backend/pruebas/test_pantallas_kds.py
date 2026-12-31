"""Identidad de dispositivo para las pantallas de cocina (40_pantallas_kds.sql, mejora 17).

Lo que se vigila:

  · que una pantalla emparejada vea las comandas **sin PIN y sin sesión**, que es la mitad útil de
    la mejora: el monitor está atornillado a la pared y nadie va a teclear un PIN en él cada vez
    que se reinicia;
  · que **revocar surta efecto en la petición siguiente**, no al caducar nada;
  · que el testigo **no se pueda volver a leer** desde ningún sitio;
  · y que con el interruptor encendido, una sesión sola ya no baste.
"""
import pytest

from conftest import mesa_libre

CHEESEBURGER = 2


def _db():
    from app import db
    return db


@pytest.fixture
def ajustes(cliente, encargado):
    previos = {}

    def poner(**kv):
        de_antes = cliente.get("/api/ajustes", headers=encargado).json()
        for clave, valor in kv.items():
            previos.setdefault(clave, de_antes.get(clave, ""))
            assert cliente.put(f"/api/ajustes/{clave}", headers=encargado,
                               json={"valor": str(valor)}).status_code == 200
    yield poner
    for clave, valor in previos.items():
        cliente.put(f"/api/ajustes/{clave}", headers=encargado, json={"valor": valor})


@pytest.fixture
def monitor(cliente, encargado):
    """Un monitor emparejado, que se revoca y se borra al terminar."""
    r = cliente.post("/api/kds/monitores", headers=encargado,
                     json={"nombre": "La de la prueba"})
    assert r.status_code == 201, r.text
    d = r.json()
    yield {**d, "cab": {"X-Pantalla-Kds": d["secreto"]}}
    _db().q("DELETE FROM kds_dispositivos WHERE id=%s", (d["id"],))


def _comanda_viva(cliente, camarero):
    pid = cliente.post("/api/pedidos", headers=camarero,
                       json={"tipo": "sala",
                             "mesa_id": mesa_libre(cliente, camarero)["id"]}).json()["id"]
    cliente.post(f"/api/pedidos/{pid}/lineas", headers=camarero,
                 json={"producto_id": CHEESEBURGER, "cantidad": 1})
    cliente.post(f"/api/pedidos/{pid}/enviar", headers=camarero)
    return pid


# ─────────────── El emparejamiento ───────────────
def test_una_pantalla_emparejada_ve_las_comandas_sin_sesion(cliente, camarero, monitor):
    """La mitad útil de la mejora: el monitor de la pared entra como APARATO, sin PIN."""
    pid = _comanda_viva(cliente, camarero)
    try:
        r = cliente.get("/api/kds", headers=monitor["cab"])
        assert r.status_code == 200, r.text
        assert any(c["pedido_id"] == pid for c in r.json()["comandas"])
        # Y sin testigo ni sesión, nada.
        assert cliente.get("/api/kds").status_code == 401
    finally:
        cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)


def test_el_testigo_se_ensena_una_sola_vez(cliente, encargado, monitor):
    """Si se pudiera volver a leer desde la pantalla de ajustes, no sería un aparato identificado:
    sería un ajuste más, y cualquiera con acceso a esa pantalla se haría una pantalla nueva."""
    d = cliente.get("/api/kds/monitores", headers=encargado).json()
    mio = next(m for m in d["pantallas"] if m["id"] == monitor["id"])
    assert "secreto" not in mio
    assert monitor["secreto"] not in str(d), "el testigo no puede salir del listado"
    assert len(monitor["secreto"]) == 64 and all(c in "0123456789abcdef" for c in monitor["secreto"])
    # Y algo más fuerte que «no sale del listado»: **no está guardado en ningún sitio**. Lo que hay
    # en la base es su resumen, así que de una copia del local no sale ningún testigo vivo (las
    # copias de la mejora 3 salen cifradas, pero salen del local).
    from app import pantallas_kds
    fila = _db().q1("SELECT * FROM kds_dispositivos WHERE id=%s", (monitor["id"],))
    assert "secreto" not in fila, "la columna del secreto en claro ya no existe"
    assert fila["huella"] == pantallas_kds.huella_de(monitor["secreto"])
    assert monitor["secreto"] not in str(fila)


def test_el_perfil_de_la_pantalla_manda_sin_decirselo(cliente, camarero, encargado):
    """La pantalla de la plancha enseña la plancha sin que haya que ponerlo en la dirección en cada
    recarga, que es lo que acaba en un monitor mostrando lo que no toca tras un reinicio."""
    r = cliente.post("/api/kds/monitores", headers=encargado,
                     json={"nombre": "Solo plancha", "perfil": "plancha"})
    assert r.status_code == 201, r.text
    d = r.json()
    try:
        pid = _comanda_viva(cliente, camarero)       # el cheeseburger es de plancha
        try:
            visto = cliente.get("/api/kds", headers={"X-Pantalla-Kds": d["secreto"]}).json()
            assert any(c["pedido_id"] == pid for c in visto["comandas"])
            assert all(l["estacion"] == "plancha"
                       for c in visto["comandas"] for l in c["lineas"])
        finally:
            cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)
    finally:
        _db().q("DELETE FROM kds_dispositivos WHERE id=%s", (d["id"],))


def test_un_perfil_que_no_existe_no_se_empareja(cliente, encargado):
    r = cliente.post("/api/kds/monitores", headers=encargado,
                     json={"nombre": "Fantasma", "perfil": "noexiste"})
    assert r.status_code == 404


def test_hace_falta_un_nombre_que_diga_cual_es(cliente, encargado):
    """«Revocar la pantalla 7» no se puede hacer sin saber cuál es la 7."""
    assert cliente.post("/api/kds/monitores", headers=encargado,
                        json={"nombre": "x"}).status_code == 422


# ─────────────── La revocación ───────────────
def test_revocar_surte_efecto_en_la_peticion_siguiente(cliente, camarero, encargado, monitor):
    """Si una pantalla robada siguiera viendo comandas hasta que caduque algo, la revocación no
    serviría para lo único que sirve: para usarla cuando desaparece un aparato."""
    assert cliente.get("/api/kds", headers=monitor["cab"]).status_code == 200
    assert cliente.delete(f"/api/kds/monitores/{monitor['id']}",
                          headers=encargado).status_code == 200
    assert cliente.get("/api/kds", headers=monitor["cab"]).status_code == 401


def test_la_revocada_no_se_borra_del_historial(cliente, encargado, monitor):
    """Lo que se quiere poder contestar seis meses después es «qué aparatos han visto las comandas
    de esta cocina», no «cuáles las ven hoy»."""
    cliente.delete(f"/api/kds/monitores/{monitor['id']}", headers=encargado)
    d = cliente.get("/api/kds/monitores", headers=encargado).json()
    mio = next(m for m in d["pantallas"] if m["id"] == monitor["id"])
    assert mio["revocado_en"] and mio["activo"] == 0


def test_el_alta_y_la_revocacion_se_auditan(cliente, encargado):
    tope = _db().q1("SELECT COALESCE(MAX(id),0) AS n FROM auditoria")["n"]
    d = cliente.post("/api/kds/monitores", headers=encargado,
                     json={"nombre": "Para auditar"}).json()
    try:
        cliente.delete(f"/api/kds/monitores/{d['id']}", headers=encargado)
        apuntes = _db().q("""SELECT * FROM auditoria WHERE id > %s
                             AND accion IN ('pantalla_emparejada','pantalla_revocada')
                             ORDER BY id""", (tope,))
        assert [a["accion"] for a in apuntes] == ["pantalla_emparejada", "pantalla_revocada"]
        assert apuntes[0]["despues"] == "Para auditar"
        # Y el testigo NO queda escrito en la auditoría, que la lee cualquier encargado.
        assert d["secreto"] not in str(apuntes)
    finally:
        _db().q("DELETE FROM kds_dispositivos WHERE id=%s", (d["id"],))


# ─────────────── El interruptor ───────────────
def test_viene_apagado_de_fabrica(cliente, encargado):
    """Encendido, una pantalla sin emparejar deja de ver comandas: encenderlo antes de dar de alta
    los monitores deja la cocina a ciegas en mitad de un servicio."""
    assert cliente.get("/api/ajustes", headers=encargado).json()["kds_exige_testigo"] == "no"
    from app import pantallas_kds
    assert pantallas_kds.exige_testigo() is False


def test_apagado_la_sesion_sigue_valiendo(cliente, cocina, camarero):
    pid = _comanda_viva(cliente, camarero)
    try:
        assert cliente.get("/api/kds", headers=cocina).status_code == 200
    finally:
        cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)


def test_encendido_la_sesion_sola_ya_no_basta(cliente, cocina, camarero, encargado, ajustes,
                                              monitor):
    """Lo que pide el encargo: «`/kds` sin testigo válido no muestra comandas»."""
    pid = _comanda_viva(cliente, camarero)
    try:
        ajustes(kds_exige_testigo="si")
        r = cliente.get("/api/kds", headers=cocina)
        assert r.status_code == 403, r.text
        assert "emparejadas" in r.json()["detail"]
        # Y la pantalla emparejada sigue entrando, que es de lo que se trata.
        assert cliente.get("/api/kds", headers=monitor["cab"]).status_code == 200
        # Sin nada, 401 y no 403: no es que no te dejen, es que no te has identificado.
        assert cliente.get("/api/kds").status_code == 401
    finally:
        cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)


def test_un_testigo_inventado_no_entra(cliente, ajustes):
    for falso in ("", "x" * 64, "0" * 64, "corto", "A" * 63):
        assert cliente.get("/api/kds", headers={"X-Pantalla-Kds": falso}).status_code == 401


# ─────────────── Lo que ve quien instala ───────────────
def test_el_listado_dice_cual_esta_viva(cliente, encargado, monitor):
    """Sin el último latido no se sabe qué monitor está muerto sin ir a mirarlo a la cocina."""
    cliente.get("/api/kds", headers=monitor["cab"])        # un latido
    d = cliente.get("/api/kds/monitores", headers=encargado).json()
    mio = next(m for m in d["pantallas"] if m["id"] == monitor["id"])
    assert mio["visto_en"] and mio["viva"] is True

    _db().q("UPDATE kds_dispositivos SET visto_en = DATE_SUB(NOW(), INTERVAL 10 MINUTE) WHERE id=%s",
            (monitor["id"],))
    d = cliente.get("/api/kds/monitores", headers=encargado).json()
    mio = next(m for m in d["pantallas"] if m["id"] == monitor["id"])
    assert mio["viva"] is False


def test_solo_gestion_empareja_y_revoca(cliente, camarero, cocina, monitor):
    assert cliente.get("/api/kds/monitores", headers=camarero).status_code == 403
    assert cliente.post("/api/kds/monitores", headers=cocina,
                        json={"nombre": "Coladita"}).status_code == 403
    assert cliente.delete(f"/api/kds/monitores/{monitor['id']}",
                          headers=camarero).status_code == 403
    assert cliente.get("/api/kds/monitores").status_code == 401
    # Y el testigo de una pantalla no sirve para emparejar otra.
    assert cliente.post("/api/kds/monitores", headers=monitor["cab"],
                        json={"nombre": "Otra"}).status_code == 401


# ─────────────── El arreglo: lo que no puede quedar escrito ni repetirse ───────────────
def test_el_testigo_se_graba_por_el_fragmento_y_no_por_la_direccion():
    """Lo que va tras la almohadilla **no se le manda al servidor**.

    Con el testigo como parámetro de la dirección acababa en el registro de acceso de uvicorn —que
    arranca sin `--no-access-log`— y por tanto en el diario de systemd: persistido y legible por
    quien lea ese diario o recoja un volcado. Y abriéndolo por `http://`, el secreto cruzaba la red
    en claro antes del salto. `replaceState` limpiaba el historial del navegador, que era la mitad
    pequeña del problema.

    Se comprueba sobre el código porque aquí no hay navegador: lo que se fija es que la pantalla
    lee del fragmento, que NO acepta el parámetro, y que la dirección que se da al emparejar la
    lleva tras la almohadilla.
    """
    from pathlib import Path
    front = Path(__file__).resolve().parents[2] / "frontend"
    kds = (front / "js" / "kds.js").read_text(encoding="utf-8")
    assert "location.hash" in kds, "el testigo se lee del fragmento"
    assert "grabarTestigoDelFragmento" in kds
    # Y si alguien lo manda por la dirección, no se acepta: solo se avisa.
    assert "searchParams.get('testigo')" in kds and "console.warn" in kds
    assert "localStorage.setItem(GUARDADO_TESTIGO, puesto)" in kds
    assert kds.count("localStorage.setItem(GUARDADO_TESTIGO") == 1, \
        "un solo sitio donde se graba; dos caminos es como vuelve el agujero"

    ajustes = (front / "ajustes.html").read_text(encoding="utf-8")
    assert "/kds.html#testigo=" in ajustes
    assert "/kds.html?testigo=" not in ajustes


def test_revocar_dos_veces_no_apunta_dos_veces(cliente, encargado, monitor):
    """Antes el UPDATE no tocaba nada pero la auditoría se llevaba un renglón nuevo y la respuesta
    decía «ok»: el registro contaba tres revocaciones de una pantalla revocada una vez."""
    tope = _db().q1("SELECT COALESCE(MAX(id),0) AS n FROM auditoria")["n"]
    primera = cliente.delete(f"/api/kds/monitores/{monitor['id']}", headers=encargado)
    assert primera.status_code == 200 and primera.json()["ok"] is True

    segunda = cliente.delete(f"/api/kds/monitores/{monitor['id']}", headers=encargado)
    assert segunda.status_code == 200
    assert segunda.json()["ok"] is False and segunda.json()["ya_estaba"] is True

    apuntes = _db().q("""SELECT * FROM auditoria WHERE id > %s AND accion='pantalla_revocada'""",
                      (tope,))
    assert len(apuntes) == 1, "una revocación, un apunte"


def test_el_latido_no_escribe_en_cada_peticion(cliente, camarero, monitor):
    """El KDS sondea seguido, y antes esto era un UPDATE en CADA petición: escritura constante sobre
    la misma fila, con su bloqueo y su entrada en el registro binario, para un dato que solo sirve
    para saber si una pantalla lleva un rato muerta."""
    cliente.get("/api/kds", headers=monitor["cab"])
    primero = _db().q1("SELECT visto_en FROM kds_dispositivos WHERE id=%s",
                       (monitor["id"],))["visto_en"]
    assert primero is not None

    for _ in range(5):
        cliente.get("/api/kds", headers=monitor["cab"])
    despues = _db().q1("SELECT visto_en FROM kds_dispositivos WHERE id=%s",
                       (monitor["id"],))["visto_en"]
    assert despues == primero, "seis peticiones seguidas no pueden ser seis escrituras"

    # Pasado el rato, sí se apunta: si no, el listado no distinguiría una pantalla viva de una
    # muerta, que es para lo único que sirve el latido.
    _db().q("UPDATE kds_dispositivos SET visto_en = DATE_SUB(NOW(), INTERVAL 5 MINUTE) WHERE id=%s",
            (monitor["id"],))
    cliente.get("/api/kds", headers=monitor["cab"])
    # (Aquí había un `assert ahora > primero or (ahora - primero).total_seconds() >= 0`, que es
    # `ahora >= primero` dicho dos veces: las dos ramas significan lo mismo. Exactamente el patrón
    # de aserción ramificada que este mismo trabajo denuncia en otras pruebas. Fuera: lo que mide de
    # verdad es la línea de abajo.)
    assert (_db().q1("SELECT TIMESTAMPDIFF(SECOND, visto_en, NOW()) AS s FROM kds_dispositivos "
                     "WHERE id=%s", (monitor["id"],))["s"]) < 60
