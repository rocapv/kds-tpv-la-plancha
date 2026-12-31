"""Cajón portamonedas (38_cajon.sql, mejora 7).

El cajón no tiene cable propio: va enchufado a la impresora de tique y se abre mandándole un pulso
por el mismo canal del papel. Aquí se prueba contra un fichero, que es lo que recibe los mismos
bytes que recibiría el cajón.

Lo que se vigila:

  · que el pulso salga **con el cobro en efectivo y solo con el efectivo** (con tarjeta no hay
    dinero que meter, y un cajón que se abre en cada cobro acaba quedándose abierto);
  · que el **pin** del conector sea el configurado, porque con el otro no se abre y tampoco da
    error, que es el fallo más desesperante de montar esto;
  · y que **toda apertura sin un cobro detrás quede en la auditoría**, que es el encargo: la que
    tiene un cobro ya está justificada en `pagos`; la que no, solo la justifica quien la hizo.
"""
from datetime import datetime

import pytest

from conftest import mesa_libre

CHEESEBURGER = 2


def _db():
    from app import db
    return db


def _comanda():
    from app import comanda
    return comanda


@pytest.fixture
def ajustes(cliente, encargado, tmp_path, monkeypatch):
    previos = {}

    def poner(**kv):
        de_antes = cliente.get("/api/ajustes", headers=encargado).json()
        for clave, valor in kv.items():
            previos.setdefault(clave, de_antes.get(clave, ""))
            assert cliente.put(f"/api/ajustes/{clave}", headers=encargado,
                               json={"valor": str(valor)}).status_code == 200

    # El «cajón» de estas pruebas es un fichero, y desde el arreglo de la mejora 6 un destino de
    # fichero solo vale dentro de `impresion_carpeta`: hay que declararla.
    # La carpeta de comandas es una variable del ENTORNO, no un ajuste: es una guarda contra lo
    # que puede poner quien edita los ajustes, así que no puede vivir en la tabla que vigila.
    monkeypatch.setenv("KDS_IMPRESION_CARPETA", str(tmp_path))
    yield poner
    for clave, valor in previos.items():
        cliente.put(f"/api/ajustes/{clave}", headers=encargado, json={"valor": valor})


@pytest.fixture
def caja_prestada():
    """Deja la caja de hoy vacía para la prueba y la devuelve EXACTAMENTE como estaba.

    La caja de hoy es estado compartido de toda la suite —`test_arqueo.py` firma su cierre Z y
    `test_factura.py` la da por hecha—, así que hay que devolverla con sus columnas y sus
    movimientos. Devolverla a medias (`estado='cerrado'` sin número de Z) tiraba `GET /api/arqueo`
    doscientas pruebas más tarde, al formatear un `None` con `:05d`.
    """
    db = _db()
    hoy = datetime.now().strftime("%Y-%m-%d")
    previo = db.q1("SELECT * FROM arqueos WHERE fecha=%s", (hoy,))
    movimientos = db.q("SELECT * FROM movimientos_caja WHERE arqueo_id=%s",
                       (previo["id"],)) if previo else ()

    def _quita():
        fila = db.q1("SELECT id FROM arqueos WHERE fecha=%s", (hoy,))
        if fila:
            db.q("DELETE FROM movimientos_caja WHERE arqueo_id=%s", (fila["id"],))
            db.q("DELETE FROM arqueos WHERE id=%s", (fila["id"],))

    def _devuelve(fila, tabla):
        columnas = ", ".join(f"`{c}`" for c in fila)
        huecos = ", ".join(["%s"] * len(fila))
        db.q(f"INSERT INTO {tabla} ({columnas}) VALUES ({huecos})", tuple(fila.values()))

    _quita()
    yield hoy
    _quita()
    if previo:
        _devuelve(previo, "arqueos")
        for m in movimientos:
            _devuelve(m, "movimientos_caja")


@pytest.fixture
def cajon(ajustes, tmp_path):
    """Un «cajón» que es un fichero: recibe exactamente los mismos bytes que el de verdad."""
    papel = tmp_path / "cajon.bin"
    ajustes(impresora_caja=str(papel))
    return papel


def _pedido_listo(cliente, camarero, cantidad=1):
    pid = cliente.post("/api/pedidos", headers=camarero,
                       json={"tipo": "sala",
                             "mesa_id": mesa_libre(cliente, camarero)["id"]}).json()["id"]
    cliente.post(f"/api/pedidos/{pid}/lineas", headers=camarero,
                 json={"producto_id": CHEESEBURGER, "cantidad": cantidad})
    cliente.post(f"/api/pedidos/{pid}/enviar", headers=camarero)
    return pid


def _tope_auditoria():
    return _db().q1("SELECT COALESCE(MAX(id),0) AS n FROM auditoria")["n"]


def _apuntes_del_cajon(desde):
    return _db().q("""SELECT * FROM auditoria WHERE id > %s AND accion='cajon_abierto'
                      ORDER BY id""", (desde,))


def _averias_del_cajon(desde):
    return _db().q("""SELECT * FROM auditoria WHERE id > %s AND accion='cajon_fallido'
                      ORDER BY id""", (desde,))


# ─────────────── El pulso ───────────────
def test_el_pulso_lo_genera_la_biblioteca_y_lleva_el_pin_configurado(ajustes):
    c = _comanda()
    ajustes(cajon_pin=2)
    dos = c.bytes_del_pulso()
    ajustes(cajon_pin=5)
    cinco = c.bytes_del_pulso()
    assert dos and cinco and dos != cinco, "el pin cambia el pulso: por eso se puede configurar"
    # Es la secuencia de apertura de ESC/POS (ESC p), no un invento de la casa.
    assert dos.startswith(b"\x1bp") and cinco.startswith(b"\x1bp")


def test_un_pin_que_no_es_2_ni_5_cae_en_el_2(ajustes):
    """Con un valor raro en ajustes no se manda cualquier cosa a un puerto serie."""
    c = _comanda()
    ajustes(cajon_pin="9")
    assert c.pin_cajon() == 2
    ajustes(cajon_pin="lo-que-sea")
    assert c.pin_cajon() == 2


def test_sin_cajon_configurado_no_se_abre_nada(cliente, encargado, ajustes):
    ajustes(impresora_caja="")
    r = _comanda().abrir_cajon()
    assert r["ok"] is False and "no hay cajón configurado" in r["motivo"]
    d = cliente.get("/api/caja/cajon", headers=encargado).json()
    assert d["configurado"] is False


# ─────────────── Atado al cobro en efectivo ───────────────
def test_el_cobro_en_efectivo_abre_el_cajon(cliente, camarero, cajon):
    pid = _pedido_listo(cliente, camarero)
    r = cliente.post(f"/api/pedidos/{pid}/cobrar", headers=camarero,
                     json={"metodo": "efectivo", "entregado_cent": 2000})
    assert r.status_code == 200, r.text
    assert cajon.exists() and cajon.read_bytes().startswith(b"\x1bp")
    _db().q("UPDATE lineas_pedido SET estado='servida' WHERE pedido_id=%s", (pid,))


def test_el_cobro_con_tarjeta_no_lo_abre(cliente, camarero, cajon):
    """Con tarjeta no hay dinero que meter, y un cajón que se abre en cada cobro acaba abierto."""
    pid = _pedido_listo(cliente, camarero)
    assert cliente.post(f"/api/pedidos/{pid}/cobrar", headers=camarero,
                        json={"metodo": "tarjeta"}).status_code == 200
    assert not cajon.exists()
    _db().q("UPDATE lineas_pedido SET estado='servida' WHERE pedido_id=%s", (pid,))


def test_tambien_se_abre_cobrando_por_partes_en_efectivo(cliente, camarero, cajon):
    """El cobro dividido pasa por otro camino del código (`_registrar_pago`) y tenía que llevarlo
    igual: si no, la mitad de los cobros en efectivo del local no abrirían el cajón."""
    pid = _pedido_listo(cliente, camarero, cantidad=2)
    r = cliente.post(f"/api/pedidos/{pid}/pagos", headers=camarero,
                     json={"metodo": "efectivo", "importe_cent": 500, "entregado_cent": 500})
    assert r.status_code == 201, r.text
    assert cajon.exists()
    cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)


def test_el_cobro_en_efectivo_no_se_audita_como_apertura(cliente, camarero, cajon):
    """La que tiene un cobro detrás ya está justificada en `pagos`: apuntarla sería ruido."""
    tope = _tope_auditoria()
    pid = _pedido_listo(cliente, camarero)
    cliente.post(f"/api/pedidos/{pid}/cobrar", headers=camarero,
                 json={"metodo": "efectivo", "entregado_cent": 2000})
    # `db.q()` devuelve una TUPLA de filas, no una lista: comparar con [] fallaría siempre.
    assert len(_apuntes_del_cajon(tope)) == 0
    _db().q("UPDATE lineas_pedido SET estado='servida' WHERE pedido_id=%s", (pid,))


# ─────────────── Las aperturas que SÍ se auditan ───────────────
def test_abrirlo_a_mano_exige_motivo_y_queda_escrito(cliente, camarero, cajon):
    tope = _tope_auditoria()
    yo = cliente.get("/api/yo", headers=camarero).json()
    r = cliente.post("/api/caja/cajon", headers=camarero,
                     json={"motivo": "dar cambio de 50 a la mesa 4"})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True and r.json()["pin"] in (2, 5)
    apuntes = _apuntes_del_cajon(tope)
    assert len(apuntes) == 1
    assert apuntes[0]["empleado_id"] == yo["id"] and apuntes[0]["ip"] == "testclient"
    assert apuntes[0]["detalle"] == "dar cambio de 50 a la mesa 4"
    assert apuntes[0]["despues"] == "abierto"
    # Sin motivo no se abre: una apertura sin cobro no tiene más justificación que lo que se diga.
    assert cliente.post("/api/caja/cajon", headers=camarero, json={}).status_code == 422
    assert cliente.post("/api/caja/cajon", headers=camarero,
                        json={"motivo": "x"}).status_code == 422


def test_se_apunta_aunque_el_cajon_no_responda(cliente, camarero, ajustes):
    """Lo que hay que poder auditar es que alguien PIDIÓ abrirlo, no que el hardware obedeciera.

    El apunte va con el verbo «no se abrió» y no con «abierto»: con el mismo verbo para las dos
    cosas, el renglón de la auditoría se leía «Cajón abierto sin cobro» con un `despues` que decía
    «no se ha abierto», o sea contradiciéndose consigo mismo. Quien audita lee el verbo.
    """
    ajustes(impresora_caja="127.0.0.1:1")      # puerto donde no escucha nadie
    tope = _tope_auditoria()
    r = cliente.post("/api/caja/cajon", headers=camarero, json={"motivo": "probando el cajon"})
    assert r.status_code == 409, r.text
    assert len(_apuntes_del_cajon(tope)) == 0, "no se abrió: no puede constar como abierto"
    fallidos = _averias_del_cajon(tope)
    assert len(fallidos) == 1 and fallidos[0]["detalle"] == "probando el cajon"


def test_la_apertura_y_el_cierre_de_caja_se_auditan(cliente, encargado, cajon, caja_prestada):
    """Para declarar el fondo hay que meterlo, y para contar el cajón hay que abrirlo: las dos son
    aperturas sin cobro detrás, así que las dos se apuntan."""
    tope = _tope_auditoria()
    r = cliente.post("/api/arqueo/apertura", headers=encargado, json={"fondo_cent": 10000})
    assert r.status_code == 201, r.text
    assert [a["detalle"] for a in _apuntes_del_cajon(tope)] == ["apertura de caja"]
    assert cajon.exists()

    cierre = cliente.post("/api/arqueo/cierre?forzar=true", headers=encargado,
                          json={"contado_cent": 10000})
    assert cierre.status_code == 200, cierre.text
    detalles = [a["detalle"] for a in _apuntes_del_cajon(tope)]
    assert detalles[0] == "apertura de caja"
    assert any(d.startswith("cierre Z") for d in detalles), detalles


def test_solo_sala_y_gestion_abren_el_cajon(cliente, cocina, camarero, encargado):
    assert cliente.post("/api/caja/cajon", headers=cocina,
                        json={"motivo": "curiosidad"}).status_code == 403
    assert cliente.post("/api/caja/cajon", json={"motivo": "sin sesion"}).status_code == 401
    # El estado lo mira quien instala, que es gestión.
    assert cliente.get("/api/caja/cajon", headers=camarero).status_code == 403
    assert cliente.get("/api/caja/cajon", headers=encargado).status_code == 200


# ─────────────── El arreglo: un solo criterio, y constancia de la avería ───────────────
def test_sin_cajon_configurado_la_apertura_de_caja_deja_rastro(cliente, encargado, ajustes):
    """El fallo que tenía el criterio viejo: con la configuración de FÁBRICA, que es sin cajón,
    las aperturas de caja no dejaban absolutamente nada, porque solo se apuntaba
    `if abrir_cajon()["ok"]`. El del botón manual era el criterio correcto y ahora rige en los
    cuatro sitios: se apunta la petición, y el apunte dice si se abrió."""
    ajustes(impresora_caja="")
    tope = _tope_auditoria()
    r = cliente.post("/api/caja/cajon", headers=encargado, json={"motivo": "dar cambio"})
    assert r.status_code == 409, "sin cajón no se abre nada, y se dice"
    apuntes = _averias_del_cajon(tope)
    assert len(apuntes) == 1, "la petición tiene que quedar escrita aunque no haya cajón"
    assert apuntes[0]["despues"].startswith("no se ha abierto")
    assert "no hay cajón configurado" in apuntes[0]["despues"]
    assert len(_apuntes_del_cajon(tope)) == 0


def test_un_movimiento_de_caja_abre_el_cajon_y_lo_apunta(cliente, encargado, cajon,
                                                        caja_prestada):
    """Era la apertura más obvia y no abría nada: su propia descripción dice «efectivo que entra o
    sale del cajón sin ser una venta», que es literalmente el caso del botón manual."""
    assert cliente.post("/api/arqueo/apertura", headers=encargado,
                        json={"fondo_cent": 10000}).status_code == 201
    tope = _tope_auditoria()
    r = cliente.post("/api/arqueo/movimientos", headers=encargado,
                     json={"tipo": "salida", "importe_cent": 1500, "motivo": "pago al proveedor"})
    assert r.status_code == 201, r.text
    assert r.json()["cajon"]["ok"] is True
    assert cajon.exists(), "el cajón tiene que abrirse: el dinero sale de ahí"
    apuntes = _apuntes_del_cajon(tope)
    assert len(apuntes) == 1
    assert apuntes[0]["detalle"] == "salida de caja: pago al proveedor"
    assert apuntes[0]["despues"] == "abierto"


def test_un_cobro_en_efectivo_con_el_cajon_muerto_deja_constancia(cliente, camarero, ajustes):
    """El cobro NO falla por eso —el dinero ya está cobrado—, pero tiene que notarse.

    Antes el resultado se tiraba: ni respuesta, ni auditoría, ni registro, y quien cobraba no se
    enteraba hasta ir a meter el dinero.
    """
    ajustes(impresora_caja="127.0.0.1:1")       # hay cajón configurado, pero no responde
    tope = _tope_auditoria()
    pid = _pedido_listo(cliente, camarero)
    r = cliente.post(f"/api/pedidos/{pid}/cobrar", headers=camarero,
                     json={"metodo": "efectivo", "entregado_cent": 2000})
    assert r.status_code == 200, "un cajón averiado no puede tumbar el cobro"
    assert r.json()["cajon"]["ok"] is False and r.json()["cajon"]["motivo"]
    averias = _averias_del_cajon(tope)
    assert len(averias) == 1 and averias[0]["objeto_id"] == pid
    # Y sigue sin apuntarse como apertura: esa ya está justificada en `pagos`.
    assert len(_apuntes_del_cajon(tope)) == 0
    _db().q("UPDATE lineas_pedido SET estado='servida' WHERE pedido_id=%s", (pid,))


def test_sin_cajon_configurado_un_cobro_no_ensucia_la_auditoria(cliente, camarero, ajustes):
    """En un local sin cajón serían dos apuntes por cada café."""
    ajustes(impresora_caja="")
    tope = _tope_auditoria()
    pid = _pedido_listo(cliente, camarero)
    r = cliente.post(f"/api/pedidos/{pid}/cobrar", headers=camarero,
                     json={"metodo": "efectivo", "entregado_cent": 2000})
    assert r.status_code == 200
    assert r.json()["cajon"]["ok"] is False
    assert len(_averias_del_cajon(tope)) == 0 and len(_apuntes_del_cajon(tope)) == 0
    _db().q("UPDATE lineas_pedido SET estado='servida' WHERE pedido_id=%s", (pid,))


def test_el_cajon_del_cobro_por_partes_no_retiene_la_transaccion(cliente, camarero, ajustes,
                                                                 monkeypatch):
    """La llamada estaba ENTRE el `INSERT INTO pagos` y los SELECT del cuadre, así que un cajón que
    no contesta retenía la transacción abierta —y sus bloqueos de fila— en cada cobro por comensal.

    Se comprueba por dentro: mientras el cajón se abre, el pago ya tiene que estar confirmado y
    visible para OTRA conexión. Si volviera dentro de la transacción, esta consulta no lo vería.
    """
    from app import comanda as c
    visto = {}
    de_verdad = c.enviar

    def _mirando(datos, a_donde):
        visto["pagos_visibles"] = _db().q1(
            "SELECT COUNT(*) AS n FROM pagos WHERE pedido_id=%s", (visto["pid"],))["n"]
        return de_verdad(datos, a_donde)

    monkeypatch.setattr(c, "enviar", _mirando)
    ajustes(impresora_caja="127.0.0.1:1")
    visto["pid"] = pid = _pedido_listo(cliente, camarero, cantidad=2)
    r = cliente.post(f"/api/pedidos/{pid}/pagos", headers=camarero,
                     json={"metodo": "efectivo", "importe_cent": 500, "entregado_cent": 500})
    assert r.status_code == 201, r.text
    assert visto.get("pagos_visibles") == 1, \
        "el cajón se ha abierto con la transacción del pago todavía abierta"
    cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)


# ─────────────── El arreglo 2: el cajón tampoco sobre el bucle de eventos ───────────────
# Los SEIS que eran `async def` y llamaban al cajón en línea, más el botón manual, que nunca estuvo
# roto —es `def`, así que FastAPI ya lo corría en su propio hilo— y está aquí para que siga así: el
# día que alguien lo pase a `async def` «por consistencia», esta prueba lo caza.
@pytest.mark.parametrize("como", [
    ("cobro en efectivo", "cobrar"),
    ("cobro por partes", "pagos"),
    ("cobro por comensal", "comensal"),
    ("apertura de caja", "apertura"),
    ("movimiento de caja", "movimiento"),
    ("cierre Z", "cierre"),
    ("botón manual (nunca estuvo roto: es síncrono)", "manual"),
])
def test_el_cajon_no_se_abre_sobre_el_bucle_de_eventos(cliente, camarero, encargado, ajustes,
                                                      caja_prestada, monkeypatch, como):
    """El fallo que quedaba vivo después del primer arreglo, y el peor de los dos.

    «El socket ya no corre sobre el bucle de eventos» valía solo para el papel de cocina. El cajón
    usa el MISMO `enviar()` → `_a_red()` —resolución de nombre sin reloj y hasta tres segundos de
    espera— y se llamaba en línea desde seis rutas `async def`. Y es peor que lo del papel porque
    **cobrar en efectivo pasa muchísimo más que imprimir una comanda**: con `impresora_caja`
    apuntando a una máquina que traga paquetes sin contestar, cada cobro paraba el servicio entero
    —el KDS, los demás camareros, el monitor de la barra— tres segundos.

    Se comprueban los seis caminos que estaban rotos —los seis `async def`, con el cobro por
    comensal incluido, que es el que faltaba en la primera versión de esta prueba— más el botón
    manual, que nunca lo estuvo. Y como en la prueba de la impresión no se miran nombres de hilo,
    sino la única propiedad que importa: en el hilo donde se abre el socket no puede haber un bucle
    de eventos corriendo.
    """
    import asyncio

    from app import comanda as c
    nombre, cual = como
    visto = {}

    def _finge_red(host, puerto, datos, espera=3.0):
        try:
            asyncio.get_running_loop()
            visto["sobre_el_bucle"] = True
        except RuntimeError:
            visto["sobre_el_bucle"] = False

    monkeypatch.setattr(c, "_a_red", _finge_red)
    ajustes(impresora_caja="10.0.0.9:9100")

    if cual == "manual":
        cliente.post("/api/caja/cajon", headers=camarero, json={"motivo": "dar cambio"})
    elif cual == "comensal":
        # El cobro por comensal necesita que la mesa tenga comensales dados de alta y las líneas
        # repartidas; si este montaje falla, la prueba no vale, así que se comprueba.
        pid = _pedido_listo(cliente, camarero, cantidad=2)
        r = cliente.post(f"/api/pedidos/{pid}/grupo", headers=camarero, json={"nombre": "Ana"})
        assert r.status_code in (200, 201), r.text
        cid = r.json()["id"]
        linea = cliente.get(f"/api/pedidos/{pid}", headers=camarero).json()["lineas"][0]
        assert cliente.patch(f"/api/lineas/{linea['id']}/comensal", headers=camarero,
                            json={"comensal_id": cid}).status_code == 200
        r = cliente.post(f"/api/pedidos/{pid}/grupo/{cid}/cobrar", headers=camarero,
                         json={"metodo": "efectivo", "entregado_cent": 5000})
        assert r.status_code in (200, 201), r.text
        cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)
    elif cual in ("cobrar", "pagos"):
        pid = _pedido_listo(cliente, camarero, cantidad=2)
        if cual == "cobrar":
            cliente.post(f"/api/pedidos/{pid}/cobrar", headers=camarero,
                         json={"metodo": "efectivo", "entregado_cent": 5000})
            _db().q("UPDATE lineas_pedido SET estado='servida' WHERE pedido_id=%s", (pid,))
        else:
            cliente.post(f"/api/pedidos/{pid}/pagos", headers=camarero,
                         json={"metodo": "efectivo", "importe_cent": 500, "entregado_cent": 500})
            cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)
    else:
        assert cliente.post("/api/arqueo/apertura", headers=encargado,
                            json={"fondo_cent": 10000}).status_code == 201
        if cual == "movimiento":
            cliente.post("/api/arqueo/movimientos", headers=encargado,
                         json={"tipo": "salida", "importe_cent": 100, "motivo": "proveedor"})
        elif cual == "cierre":
            cliente.post("/api/arqueo/cierre?forzar=true", headers=encargado,
                         json={"contado_cent": 10000})

    assert visto.get("sobre_el_bucle") is False, \
        f"el cajón del «{nombre}» se ha abierto sobre el bucle de eventos"
