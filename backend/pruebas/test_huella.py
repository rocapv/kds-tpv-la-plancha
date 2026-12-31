"""La huella encadenada de las facturas (29_huella_facturas.sql, RD 1007/2023).

Lo que se vigila aquí es una sola cosa, dicha de cuatro maneras: **una factura emitida no se puede
tocar sin que se note**. La numeración única ya impedía repetir un número; no impedía reescribir
los importes, ni borrar una factura del medio de la serie.

Las pruebas alteran la base de datos **a mano**, por debajo de la API, porque eso es justo lo que
hace falta probar: la aplicación no ofrece ninguna puerta para reescribir una factura, así que si la
prueba pasara por la API no estaría probando nada. Cada una devuelve la fila como estaba.
"""
import hashlib

import pytest

from conftest import mesa_libre


def _db():
    """`app.db` importado **dentro** de la función, nunca arriba.

    `db.CFG` se construye al importar el módulo, leyendo el entorno. Un import al principio del
    fichero se ejecuta al recolectar, antes de que `conftest` apunte a `kds_tpv_test`: las pruebas
    escribirían en la base de datos **de producción**.
    """
    from app import db
    return db


def _facturacion():
    from app import facturacion
    return facturacion


def _sacar_de_cocina(pedido_id: int) -> None:
    """Da por servidas las líneas del pedido, que ya está cobrado y facturado.

    No es adorno: `/api/kds` mira el estado de la LÍNEA, no el del pedido, así que un pedido
    cobrado cuyas líneas se quedaron en «enviada» sigue en la cola de cocina para siempre. Cada
    factura de estas pruebas dejaba ahí una comanda, y la cola tiene tope (`TOPE_KDS`, 60): al
    pasarse, una prueba de otro fichero deja de encontrar SU comanda y falla por algo que no es
    suyo. Se arregla aquí, que es donde se ensucia.

    Se escribe en la tabla porque el camino por la API —cocina avanza, sala entrega— son cuatro
    peticiones por factura para dejar el mismo estado, y lo que se prueba aquí es la huella.
    """
    _db().q("UPDATE lineas_pedido SET estado='servida' WHERE pedido_id=%s AND estado<>'anulada'",
            (pedido_id,))


def _factura_nueva(cliente, camarero, encargado) -> dict:
    """Una factura de verdad: mesa, comanda, cobro y emisión por la ruta del TPV.

    La emite el encargado y no el camarero porque `test_arqueo.py` firma el cierre Z del día antes
    de llegar aquí, y con la caja cerrada la factura es cosa de gestión (ver `facturacion.plazo`).
    """
    mesa = mesa_libre(cliente, camarero)
    pid = cliente.post("/api/pedidos", headers=camarero,
                       json={"tipo": "sala", "mesa_id": mesa["id"]}).json()["id"]
    cliente.post(f"/api/pedidos/{pid}/lineas", headers=camarero,
                 json={"producto_id": 2, "cantidad": 1})
    cliente.post(f"/api/pedidos/{pid}/enviar", headers=camarero)
    r = cliente.post(f"/api/pedidos/{pid}/cobrar", headers=camarero,
                     json={"metodo": "tarjeta"})
    assert r.status_code == 200, r.text
    r = cliente.post(f"/api/pedidos/{pid}/factura", headers=encargado, json={})
    assert r.status_code == 201, r.text
    _sacar_de_cocina(pid)
    return r.json()


def _fila(fid: int) -> dict:
    return _db().q1("SELECT * FROM facturas WHERE id=%s", (fid,))


@pytest.fixture
def dos_facturas(cliente, camarero, encargado):
    return _factura_nueva(cliente, camarero, encargado), _factura_nueva(cliente, camarero, encargado)


# ─────────────── La fórmula, contra los ejemplos de la AEAT ───────────────
# Los dos registros de alta publicados por la AEAT en «Detalle de las especificaciones técnicas para
# generación de la huella o hash de los registros de facturación» (v0.1.2), con sus huellas. Son los
# mismos con los que está validado el laboratorio de `docs/reto1`, y se han vuelto a comprobar
# contra el PDF oficial de la AEAT (v0.1.2, 27/08/2024).
#
# Esta es la prueba que de verdad dice si la fórmula es la oficial: lleva un NIF, un número de serie
# y unas fechas que no son de este local, así que no se puede aprobar por casualidad. Si se cambiara
# el orden de los campos, el separador, el formato de los importes, el de la fecha, la codificación o
# las mayúsculas del hexadecimal, dejaría de pasar.
AEAT_1 = ([("IDEmisorFactura", "89890001K"), ("NumSerieFactura", "12345678/G33"),
           ("FechaExpedicionFactura", "01-01-2024"), ("TipoFactura", "F1"),
           ("CuotaTotal", "12.35"), ("ImporteTotal", "123.45"), ("Huella", ""),
           ("FechaHoraHusoGenRegistro", "2024-01-01T19:20:30+01:00")],
          "3C464DAF61ACB827C65FDA19F352A4E3BDC2C640E9E9FC4CC058073F38F12F60")

AEAT_2 = ([("IDEmisorFactura", "89890001K"), ("NumSerieFactura", "12345679/G34"),
           ("FechaExpedicionFactura", "01-01-2024"), ("TipoFactura", "F1"),
           ("CuotaTotal", "12.35"), ("ImporteTotal", "123.45"), ("Huella", AEAT_1[1]),
           ("FechaHoraHusoGenRegistro", "2024-01-01T19:20:35+01:00")],
          "F7B94CFD8924EDFF273501B01EE5153E4CE8F259766F88CF6ACB8935802A2B97")


@pytest.mark.parametrize("valores,esperada", [AEAT_1, AEAT_2])
def test_la_formula_reproduce_los_ejemplos_de_la_aeat(valores, esperada):
    assert _facturacion().huella_de_valores(valores) == esperada


def test_el_segundo_ejemplo_encadena_con_el_primero():
    """El segundo registro de la AEAT lleva como eslabón la huella del primero: eso es la cadena."""
    f = _facturacion()
    primera = f.huella_de_valores(AEAT_1[0])
    assert dict(AEAT_2[0])["Huella"] == primera
    assert f.huella_de_valores(AEAT_2[0]) == AEAT_2[1]


def test_la_cadena_de_la_aeat_se_monta_como_dice_el_documento():
    """`clave=valor` unidos por «&», sin separador al final y sin espacios de adorno."""
    cadena = _facturacion().cadena_de(AEAT_1[0])
    assert cadena == (
        "IDEmisorFactura=89890001K&NumSerieFactura=12345678/G33"
        "&FechaExpedicionFactura=01-01-2024&TipoFactura=F1&CuotaTotal=12.35"
        "&ImporteTotal=123.45&Huella=&FechaHoraHusoGenRegistro=2024-01-01T19:20:30+01:00")
    assert not cadena.endswith("&") and " " not in cadena


# ─────────────── El sello ───────────────
def test_cada_factura_lleva_su_huella_y_el_eslabon_de_la_anterior(dos_facturas):
    primera, segunda = dos_facturas
    for f in (primera, segunda):
        assert len(f["huella"]) == 64
        assert f["huella"] == f["huella"].upper()
        int(f["huella"], 16)                      # hexadecimal de verdad, no texto cualquiera
        assert f["huella_nif"] is not None        # el NIF del emisor queda congelado
        assert f["huella_momento"].count(":") >= 2
    assert segunda["huella_anterior"] == primera["huella"]
    assert segunda["huella"] != primera["huella"]


def test_la_cadena_se_calcula_como_manda_la_aeat(dos_facturas):
    """La fórmula, campo a campo y carácter a carácter.

    Si la huella solo se comparara consigo misma, cualquier fórmula inventada pasaría la prueba y el
    día que haya que remitir el registro a la AEAT no cuadraría nada. Por eso aquí se escribe la
    cadena a mano, en el orden del documento de la AEAT, y se compara con la que construye el
    código; y después el SHA-256 de esa cadena con la huella guardada.
    """
    _, f = dos_facturas
    fila = _fila(f["id"])
    esperada = (
        f"IDEmisorFactura={fila['huella_nif']}"
        f"&NumSerieFactura=A{fila['ejercicio']}/{fila['numero']:05d}"
        f"&FechaExpedicionFactura={fila['emitida_en'].strftime('%d-%m-%Y')}"
        f"&TipoFactura=F2"                                   # simplificada = F2
        f"&CuotaTotal={fila['iva_cent'] // 100}.{fila['iva_cent'] % 100:02d}"
        f"&ImporteTotal={fila['total_cent'] // 100}.{fila['total_cent'] % 100:02d}"
        f"&Huella={fila['huella_anterior']}"
        f"&FechaHoraHusoGenRegistro={fila['huella_momento']}")
    assert _facturacion().cadena_de_huella(fila) == esperada
    assert fila["huella"] == hashlib.sha256(esperada.encode("utf-8")).hexdigest().upper()


def test_los_importes_van_con_dos_decimales_exactos():
    """Nada de coma flotante: 10,50 € es «10.50», y 1.000,05 € es «1000.05»."""
    dos = _facturacion()._dos_decimales
    assert dos(1050) == "10.50"
    assert dos(5) == "0.05"
    assert dos(0) == "0.00"
    assert dos(100005) == "1000.05"
    assert dos(123456789) == "1234567.89"


def test_la_factura_completa_es_f1(cliente, camarero, encargado):
    """El tipo entra en la huella, así que tiene que ser el de la AEAT y no el nuestro."""
    mesa = mesa_libre(cliente, camarero)
    pid = cliente.post("/api/pedidos", headers=camarero,
                       json={"tipo": "sala", "mesa_id": mesa["id"]}).json()["id"]
    cliente.post(f"/api/pedidos/{pid}/lineas", headers=camarero,
                 json={"producto_id": 2, "cantidad": 1})
    cliente.post(f"/api/pedidos/{pid}/enviar", headers=camarero)
    cliente.post(f"/api/pedidos/{pid}/cobrar", headers=camarero, json={"metodo": "tarjeta"})
    f = cliente.post(f"/api/pedidos/{pid}/factura", headers=encargado,
                     json={"tipo": "completa", "cliente_nif": "B12345678",
                           "cliente_nombre": "Obras Ortiz SL"}).json()
    _sacar_de_cocina(pid)
    assert "&TipoFactura=F1&" in _facturacion().cadena_de_huella(_fila(f["id"]))


# ─────────────── La verificación ───────────────
def test_la_cadena_entera_esta_sana(cliente, encargado, dos_facturas):
    r = cliente.get("/api/facturas/cadena", headers=encargado)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["ok"] is True and d["rotura"] is None
    assert d["encadenadas"] >= 2
    assert d["sin_huella"] == 0        # en una base nueva no hay facturas anteriores a la cadena
    assert d["ultima_huella"] == dos_facturas[1]["huella"]


def test_reescribir_una_factura_emitida_rompe_la_cadena(cliente, encargado, dos_facturas):
    """El caso que motiva la mejora: bajar el importe de una factura ya emitida."""
    db, (primera, _) = _db(), dos_facturas
    antes = _fila(primera["id"])["total_cent"]
    db.q("UPDATE facturas SET total_cent=total_cent-100 WHERE id=%s", (primera["id"],))
    try:
        d = cliente.get("/api/facturas/cadena", headers=encargado).json()
        assert d["ok"] is False
        assert d["rotura"]["factura_id"] == primera["id"]
        assert d["rotura"]["clase"] == "huella_alterada"
        assert d["rotura"]["numero_completo"] == primera["numero_completo"]
        # Y la huella que el recálculo esperaba no es la guardada: eso es lo que delata el cambio.
        assert d["rotura"]["esperado"] != d["rotura"]["encontrado"]
    finally:
        db.q("UPDATE facturas SET total_cent=%s WHERE id=%s", (antes, primera["id"]))
    assert cliente.get("/api/facturas/cadena", headers=encargado).json()["ok"] is True


def test_cambiar_la_fecha_de_expedicion_tambien_se_caza(cliente, encargado, dos_facturas):
    db, (_, segunda) = _db(), dos_facturas
    antes = _fila(segunda["id"])["emitida_en"]
    db.q("UPDATE facturas SET emitida_en = emitida_en - INTERVAL 1 DAY WHERE id=%s",
         (segunda["id"],))
    try:
        d = cliente.get("/api/facturas/cadena", headers=encargado).json()
        assert d["ok"] is False and d["rotura"]["factura_id"] == segunda["id"]
    finally:
        db.q("UPDATE facturas SET emitida_en=%s WHERE id=%s", (antes, segunda["id"]))
    assert cliente.get("/api/facturas/cadena", headers=encargado).json()["ok"] is True


def test_borrar_una_factura_de_la_serie_rompe_la_cadena(cliente, camarero, encargado):
    """Lo que la numeración sola no veía: quitar una factura del medio.

    La siguiente se queda colgando de una huella que ya no existe, y ahí es donde salta.
    """
    db = _db()
    enmedio = _factura_nueva(cliente, camarero, encargado)
    siguiente = _factura_nueva(cliente, camarero, encargado)
    copia = _fila(enmedio["id"])
    db.q("DELETE FROM facturas WHERE id=%s", (enmedio["id"],))
    try:
        d = cliente.get("/api/facturas/cadena", headers=encargado).json()
        assert d["ok"] is False
        assert d["rotura"]["factura_id"] == siguiente["id"]
        assert d["rotura"]["clase"] == "no_encadena"
        assert d["rotura"]["encontrado"] == enmedio["huella"]
    finally:
        # Se devuelve la fila tal cual estaba. Los nombres de columna salen de la propia fila leída
        # antes de borrarla, no de fuera: aquí no hay nada que un cliente pueda inventarse.
        columnas = ", ".join(f"`{c}`" for c in copia)
        huecos = ", ".join(["%s"] * len(copia))
        db.q(f"INSERT INTO facturas ({columnas}) VALUES ({huecos})", tuple(copia.values()))
    assert cliente.get("/api/facturas/cadena", headers=encargado).json()["ok"] is True


def test_vaciar_todos_los_sellos_no_cuela(cliente, encargado, dos_facturas):
    """El agujero que dejaba la cadena contada solo con la tabla.

    Si se vacían TODOS los sellos no queda cadena que recorrer, y la verificación decía «ok»: el
    borrado más burdo era justo el que no se veía. Desde `34_cadena_y_freno.sql` los dos extremos
    —primera factura sellada y última huella emitida— viven en `ajustes`, fuera de las filas, y la
    tabla ya no puede negar que esta instalación ha sellado facturas.
    """
    db = _db()
    guardadas = db.q("SELECT id, huella FROM facturas WHERE huella IS NOT NULL")
    assert guardadas, "esta prueba necesita facturas selladas"
    db.q("UPDATE facturas SET huella=NULL")
    try:
        d = cliente.get("/api/facturas/cadena", headers=encargado).json()
        assert d["ok"] is False
        assert d["rotura"]["clase"] == "sellos_borrados"
        assert d["rotura"]["esperado"]          # la última huella emitida sigue dicha en ajustes
    finally:
        for f in guardadas:
            db.q("UPDATE facturas SET huella=%s WHERE id=%s", (f["huella"], f["id"]))
    assert cliente.get("/api/facturas/cadena", headers=encargado).json()["ok"] is True


def test_borrar_la_ultima_factura_de_la_serie_se_caza(cliente, camarero, encargado):
    """La otra manera de borrar sin romper ningún eslabón: quitar la última.

    Nadie viene detrás a echarla en falta, así que el recorrido terminaba contento. Lo que la
    delata es la huella que quedó guardada en `ajustes` al emitirla.
    """
    db = _db()
    ultima = _factura_nueva(cliente, camarero, encargado)
    copia = _fila(ultima["id"])
    db.q("DELETE FROM facturas WHERE id=%s", (ultima["id"],))
    try:
        d = cliente.get("/api/facturas/cadena", headers=encargado).json()
        assert d["ok"] is False
        assert d["rotura"]["clase"] == "falta_el_final"
        assert d["rotura"]["esperado"] == ultima["huella"]
    finally:
        columnas = ", ".join(f"`{c}`" for c in copia)
        huecos = ", ".join(["%s"] * len(copia))
        db.q(f"INSERT INTO facturas ({columnas}) VALUES ({huecos})", tuple(copia.values()))
    assert cliente.get("/api/facturas/cadena", headers=encargado).json()["ok"] is True


def test_vaciar_la_huella_no_saca_la_factura_del_recorrido(cliente, encargado, dos_facturas):
    """Si bastara con poner la huella a NULL, la cadena no serviría de nada.

    Se vacía la penúltima y no la primera de la serie **a propósito**: con la primera, lo que
    cambiaría es dónde arranca la cadena y saltaría otra comprobación distinta
    (`falta_el_arranque`). Aquí lo que se mide es el hueco EN MEDIO.
    """
    db, (primera, _) = _db(), dos_facturas
    antes_que_ella = db.q1("SELECT COUNT(*) AS n FROM facturas WHERE huella IS NOT NULL AND id<%s",
                           (primera["id"],))["n"]
    assert antes_que_ella > 0, "la factura vaciada tiene que tener selladas por delante"
    guardada = _fila(primera["id"])["huella"]
    db.q("UPDATE facturas SET huella=NULL WHERE id=%s", (primera["id"],))
    try:
        d = cliente.get("/api/facturas/cadena", headers=encargado).json()
        assert d["ok"] is False
        assert d["rotura"]["factura_id"] == primera["id"]
        assert d["rotura"]["clase"] == "sin_sellar"
    finally:
        db.q("UPDATE facturas SET huella=%s WHERE id=%s", (guardada, primera["id"]))
    assert cliente.get("/api/facturas/cadena", headers=encargado).json()["ok"] is True


def test_solo_gestion_verifica_la_cadena(cliente, camarero, cocina):
    """La serie fiscal es de quien responde de ella."""
    assert cliente.get("/api/facturas/cadena", headers=camarero).status_code == 403
    assert cliente.get("/api/facturas/cadena", headers=cocina).status_code == 403
    assert cliente.get("/api/facturas/cadena").status_code == 401


def test_la_ruta_de_la_cadena_no_tapa_la_de_una_factura(cliente, encargado, dos_facturas):
    """`/api/facturas/cadena` y `/api/facturas/{id}` conviven: el orden de declaración importa."""
    f = dos_facturas[0]
    r = cliente.get(f"/api/facturas/{f['id']}", headers=encargado)
    assert r.status_code == 200 and r.json()["numero_completo"] == f["numero_completo"]
