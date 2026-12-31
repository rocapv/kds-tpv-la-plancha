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
def ajustes(cliente, encargado, tmp_path):
    previos = {}

    def poner(**kv):
        de_antes = cliente.get("/api/ajustes", headers=encargado).json()
        for clave, valor in kv.items():
            previos.setdefault(clave, de_antes.get(clave, ""))
            assert cliente.put(f"/api/ajustes/{clave}", headers=encargado,
                               json={"valor": str(valor)}).status_code == 200

    # El «cajón» de estas pruebas es un fichero, y desde el arreglo de la mejora 6 un destino de
    # fichero solo vale dentro de `impresion_carpeta`: hay que declararla.
    poner(impresion_carpeta=str(tmp_path))
    yield poner
    for clave, valor in previos.items():
        cliente.put(f"/api/ajustes/{clave}", headers=encargado, json={"valor": valor})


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
    assert apuntes[0]["despues"] == "abierto a mano"
    # Sin motivo no se abre: una apertura sin cobro no tiene más justificación que lo que se diga.
    assert cliente.post("/api/caja/cajon", headers=camarero, json={}).status_code == 422
    assert cliente.post("/api/caja/cajon", headers=camarero,
                        json={"motivo": "x"}).status_code == 422


def test_se_apunta_aunque_el_cajon_no_responda(cliente, camarero, ajustes):
    """Lo que hay que poder auditar es que alguien PIDIÓ abrirlo, no que el hardware obedeciera."""
    ajustes(impresora_caja="127.0.0.1:1")      # puerto donde no escucha nadie
    tope = _tope_auditoria()
    r = cliente.post("/api/caja/cajon", headers=camarero, json={"motivo": "probando el cajon"})
    assert r.status_code == 409, r.text
    assert len(_apuntes_del_cajon(tope)) == 1


def test_la_apertura_y_el_cierre_de_caja_se_auditan(cliente, encargado, camarero, cajon):
    """Para declarar el fondo hay que meterlo, y para contar el cajón hay que abrirlo: las dos son
    aperturas sin cobro detrás, así que las dos se apuntan.

    El montaje tiene más cuidado del que parece necesario, y lo tiene por algo: la caja de hoy es
    **estado compartido de toda la suite** —`test_arqueo.py` firma su cierre Z y `test_factura.py`
    lo da por hecho—, así que esta prueba se la lleva prestada y tiene que devolverla EXACTAMENTE
    como estaba, con sus columnas y sus movimientos. La primera versión la devolvía a medias
    (`estado='cerrado'` sin número de Z) y eso tiraba `GET /api/arqueo` doscientas pruebas más
    tarde, al formatear un `None` con `:05d`: un fallo en `test_pago_app.py` que no tenía nada que
    ver con la caja.
    """
    db = _db()
    hoy = datetime.now().strftime("%Y-%m-%d")
    previo = db.q1("SELECT * FROM arqueos WHERE fecha=%s", (hoy,))
    movimientos = db.q("SELECT * FROM movimientos_caja WHERE arqueo_id=%s",
                       (previo["id"],)) if previo else ()

    def _quita_la_caja_de_hoy():
        fila = db.q1("SELECT id FROM arqueos WHERE fecha=%s", (hoy,))
        if fila:
            db.q("DELETE FROM movimientos_caja WHERE arqueo_id=%s", (fila["id"],))
            db.q("DELETE FROM arqueos WHERE id=%s", (fila["id"],))

    def _devuelve(fila, tabla):
        columnas = ", ".join(f"`{c}`" for c in fila)
        huecos = ", ".join(["%s"] * len(fila))
        db.q(f"INSERT INTO {tabla} ({columnas}) VALUES ({huecos})", tuple(fila.values()))

    _quita_la_caja_de_hoy()
    tope = _tope_auditoria()
    try:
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
    finally:
        # Se quita lo que ha dejado la prueba y se devuelve la fila de antes TAL CUAL, con su id,
        # para que los movimientos que colgaban de ella sigan colgando de ella.
        _quita_la_caja_de_hoy()
        if previo:
            _devuelve(previo, "arqueos")
            for m in movimientos:
                _devuelve(m, "movimientos_caja")


def test_solo_sala_y_gestion_abren_el_cajon(cliente, cocina, camarero, encargado):
    assert cliente.post("/api/caja/cajon", headers=cocina,
                        json={"motivo": "curiosidad"}).status_code == 403
    assert cliente.post("/api/caja/cajon", json={"motivo": "sin sesion"}).status_code == 401
    # El estado lo mira quien instala, que es gestión.
    assert cliente.get("/api/caja/cajon", headers=camarero).status_code == 403
    assert cliente.get("/api/caja/cajon", headers=encargado).status_code == 200
