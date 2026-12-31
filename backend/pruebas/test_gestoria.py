"""El libro de facturas expedidas que se le manda a la gestoría (mejora 11).

Lo que se vigila es que el fichero que sale del local **se pueda comprobar**, no que contenga una
cadena determinada. Por eso el XML se valida de verdad contra `esquemas/libro_facturas.xsd` con un
validador de esquemas (`lxml`), y la prueba no se conforma con que valide: también rompe el
documento a propósito en tres sitios distintos y comprueba que el validador lo caza. Un validador
que dice que sí a todo no vale para nada, y eso hay que demostrarlo, no suponerlo.

Las facturas sobre las que se trabaja son de verdad: mesa, comanda, cobro y emisión por las rutas
del TPV, igual que en `test_huella.py`. Se emiten con el encargado porque `test_arqueo.py` firma el
cierre Z del día antes de llegar aquí y, con la caja cerrada, la factura es cosa de gestión (ver
`facturacion.plazo`).
"""
from datetime import date, timedelta

import pytest

from conftest import mesa_libre

# `lxml` trae el validador de esquemas; la biblioteca estándar no sabe validar XSD.
#
# Import pelado, y a propósito. Antes era un `pytest.importorskip`, que parecía prudente y era lo
# contrario: en una máquina sin `lxml` las veintidós pruebas de este fichero DESAPARECÍAN y la
# suite salía en verde igual, de modo que la validación contra el esquema podía llevar meses sin
# hacerse sin que nadie se enterara. Está declarado en `requirements-dev.txt` y lo instala
# `deploy/pruebas_en_raspa.sh`: si falta, que falle a gritos al recoger las pruebas.
from lxml import etree

HOY = date.today().strftime("%Y-%m-%d")
ESPACIO = "urn:burglarking:libro-facturas:1.0"


def _gestoria():
    """`app.gestoria` importado dentro de la función, nunca arriba del fichero.

    Igual que en `test_huella.py`: `app.db` arma su configuración al importarse leyendo el entorno,
    y un import al recolectar se ejecuta antes de que `conftest` apunte a la base de pruebas.
    """
    from app import gestoria
    return gestoria


def _validador():
    return etree.XMLSchema(etree.parse(str(_gestoria().ESQUEMA_XSD)))


def despachar(pedido_id: int) -> None:
    """Saca la comanda de la cola de cocina, como si se hubiera servido.

    Un pedido **cobrado** conserva sus líneas en «enviada», así que se queda en el pase para
    siempre. Y `/api/kds` manda como mucho las 60 comandas **más viejas** (ver
    `test_tope_pantallas.py`), de modo que un fichero de pruebas que abra decenas de mesas y no las
    despache empuja fuera de la lista a las comandas de las pruebas de después: lo caza
    `test_pedido_cliente.py::test_un_pedido_normal_va_directo_a_cocina`, que busca la suya en el
    pase y deja de encontrarla.

    Se marcan como servidas, que es donde acaba de verdad un plato que ya se ha cobrado. Así cada
    prueba deja la cocina como la encontró.
    """
    from app import db
    db.q("""UPDATE lineas_pedido SET estado='servida'
            WHERE pedido_id=%s AND estado IN ('enviada','preparando','lista')""", (pedido_id,))


def _factura(cliente, camarero, encargado, **extra) -> dict:
    """Una factura nueva de verdad, emitida hoy."""
    mesa = mesa_libre(cliente, camarero)
    pid = cliente.post("/api/pedidos", headers=camarero,
                       json={"tipo": "sala", "mesa_id": mesa["id"]}).json()["id"]
    cliente.post(f"/api/pedidos/{pid}/lineas", headers=camarero,
                 json={"producto_id": 2, "cantidad": 2})
    cliente.post(f"/api/pedidos/{pid}/enviar", headers=camarero)
    r = cliente.post(f"/api/pedidos/{pid}/cobrar", headers=camarero, json={"metodo": "tarjeta"})
    assert r.status_code == 200, r.text
    r = cliente.post(f"/api/pedidos/{pid}/factura", headers=encargado, json=extra)
    assert r.status_code == 201, r.text
    despachar(pid)              # que la cocina quede como estaba; ver `despachar`
    return r.json()


@pytest.fixture
def facturas(cliente, camarero, encargado):
    """Una simplificada y una completa: los dos tipos que cambian el documento."""
    simple = _factura(cliente, camarero, encargado)
    completa = _factura(cliente, camarero, encargado, tipo="completa",
                        cliente_nif="B12345678", cliente_nombre="Obres Ortiz SL",
                        cliente_direccion="C/ del Taulell 7, 46100 Burjassot")
    return simple, completa


def _libro(cliente, encargado, desde=HOY, hasta=HOY) -> dict:
    r = cliente.get(f"/api/gestoria/libro?desde={desde}&hasta={hasta}", headers=encargado)
    assert r.status_code == 200, r.text
    return r.json()


# ─────────────── El libro ───────────────
def test_el_libro_trae_las_facturas_del_periodo_con_sus_campos(cliente, encargado, facturas):
    simple, completa = facturas
    d = _libro(cliente, encargado)
    por_numero = {f["numero_completo"]: f for f in d["facturas"]}
    assert simple["numero_completo"] in por_numero
    assert completa["numero_completo"] in por_numero

    f = por_numero[completa["numero_completo"]]
    assert f["tipo"] == "completa" and f["tipo_aeat"] == "F1"
    assert f["cliente_nif"] == "B12345678" and f["cliente_nombre"] == "Obres Ortiz SL"
    assert f["fecha_expedicion"] == HOY
    assert f["base_cent"] + f["cuota_cent"] == f["total_cent"]
    assert len(f["huella"]) == 64            # la huella del RD 1007/2023 viaja con el libro

    assert por_numero[simple["numero_completo"]]["tipo_aeat"] == "F2"
    assert d["emisor"]["nif"] and d["emisor"]["nombre"]


def test_los_totales_son_la_suma_de_las_lineas(cliente, encargado, facturas):
    d = _libro(cliente, encargado)
    t = d["totales"]
    assert t["facturas"] == len(d["facturas"])
    assert t["base_cent"] == sum(f["base_cent"] for f in d["facturas"])
    assert t["cuota_cent"] == sum(f["cuota_cent"] for f in d["facturas"])
    assert t["total_cent"] == sum(f["total_cent"] for f in d["facturas"])
    # Y la identidad que la gestoría comprueba la primera: base + cuota = total.
    assert t["base_cent"] + t["cuota_cent"] == t["total_cent"]


def test_las_facturas_salen_en_el_orden_de_la_serie(cliente, encargado, facturas):
    """El libro registro se lee por número de serie, no por el segundo en que se grabó."""
    d = _libro(cliente, encargado)
    claves = [(f["ejercicio"], f["serie"], f["numero"]) for f in d["facturas"]]
    assert claves == sorted(claves)


def test_un_periodo_sin_facturas_sale_vacio_y_cuadrado(cliente, encargado):
    """Un trimestre en el que el local estuvo cerrado tiene libro, y vale cero; no es un error."""
    ayer_lejano = (date.today() - timedelta(days=3650)).strftime("%Y-%m-%d")
    d = _libro(cliente, encargado, desde=ayer_lejano, hasta=ayer_lejano)
    assert d["facturas"] == []
    assert d["totales"] == {"facturas": 0, "base_cent": 0, "cuota_cent": 0, "total_cent": 0}


def test_el_periodo_filtra_de_verdad(cliente, encargado, facturas):
    """Si el filtro no filtrara, el libro del trimestre pasado traería el de este."""
    manana = (date.today() + timedelta(days=1)).strftime("%Y-%m-%d")
    pasado = (date.today() + timedelta(days=2)).strftime("%Y-%m-%d")
    assert _libro(cliente, encargado, desde=manana, hasta=pasado)["facturas"] == []
    assert _libro(cliente, encargado)["facturas"] != []


def test_una_fecha_mal_escrita_no_llega_a_la_consulta(cliente, encargado):
    for malo in ("31/12/2026", "2026-13-01", "ayer", "2026-12-01; DROP TABLE facturas"):
        r = cliente.get(f"/api/gestoria/libro?desde={malo}&hasta={HOY}", headers=encargado)
        assert r.status_code == 422, (malo, r.status_code)
    # Y la tabla sigue ahí, que es lo que de verdad importaba de la última.
    assert cliente.get("/api/gestoria/libro", headers=encargado).status_code == 200


def test_un_periodo_del_reves_se_rechaza(cliente, encargado):
    manana = (date.today() + timedelta(days=1)).strftime("%Y-%m-%d")
    r = cliente.get(f"/api/gestoria/libro?desde={manana}&hasta={HOY}", headers=encargado)
    assert r.status_code == 422


def test_sin_fechas_sale_el_mes_en_curso(cliente, encargado, facturas):
    d = cliente.get("/api/gestoria/libro", headers=encargado).json()
    assert d["periodo"]["desde"] == date.today().replace(day=1).strftime("%Y-%m-%d")
    assert d["periodo"]["hasta"] == HOY
    assert d["facturas"] != []


# ─────────────── El tipo impositivo deducido ───────────────
def test_el_tipo_impositivo_se_deduce_sin_inventar_decimales(cliente, encargado, facturas):
    """El caso que motiva `_tipo_impositivo`: dividir cuota entre base da 10,05 %, no 10 %."""
    g = _gestoria()
    # 11,50 € al 10 % se guardan como base 10,45 y cuota 1,05. La división da 10,0478...
    assert g._tipo_impositivo(1045, 105, 21) == 10
    assert g._tipo_impositivo(1000, 100, 21) == 10
    assert g._tipo_impositivo(1000, 210, 10) == 21
    assert g._tipo_impositivo(1000, 40, 10) == 4
    assert g._tipo_impositivo(1000, 0, 10) == 0
    # Lo que no encaja con ningún tipo legal no se inventa: se devuelve el de los ajustes.
    assert g._tipo_impositivo(1000, 137, 10) == 10
    assert g._tipo_impositivo(0, 0, 10) == 10
    # Y en las facturas de verdad sale un tipo legal, no un número raro.
    for f in _libro(cliente, encargado)["facturas"]:
        assert f["tipo_impositivo"] in g.TIPOS_LEGALES


def test_los_importes_van_con_dos_decimales_exactos():
    euros = _gestoria().euros
    assert euros(1050) == "10.50"
    assert euros(5) == "0.05"
    assert euros(0) == "0.00"
    assert euros(100005) == "1000.05"
    assert euros(-250) == "-2.50"
    assert euros(None) == "0.00"


# ─────────────── CSV ───────────────
def test_el_csv_lo_abre_una_hoja_de_calculo_en_espanol(cliente, encargado, facturas):
    r = cliente.get(f"/api/gestoria/libro.csv?desde={HOY}&hasta={HOY}", headers=encargado)
    assert r.status_code == 200
    assert "text/csv" in r.headers["content-type"]
    assert "attachment" in r.headers["content-disposition"]
    assert f"libro_facturas_{HOY}_{HOY}.csv" in r.headers["content-disposition"]

    texto = r.content.decode("utf-8")
    assert texto.startswith("\ufeff"), "sin BOM, Excel se come los acentos"
    lineas = texto.lstrip("\ufeff").strip().split("\r\n")
    assert lineas[0].split(";") == list(_gestoria().CABECERA_CSV)
    # Una fila por factura más la de totales.
    d = _libro(cliente, encargado)
    assert len(lineas) == len(d["facturas"]) + 2
    assert lineas[-1].startswith("TOTALES;")


def test_el_csv_dice_los_mismos_importes_que_el_libro(cliente, encargado, facturas):
    """Si el CSV y el JSON no dijeran lo mismo, uno de los dos sobra."""
    import csv
    import io

    d = _libro(cliente, encargado)
    texto = cliente.get(f"/api/gestoria/libro.csv?desde={HOY}&hasta={HOY}",
                        headers=encargado).content.decode("utf-8").lstrip("\ufeff")
    filas = {f["Numero"]: f for f in csv.DictReader(io.StringIO(texto), delimiter=";")}
    for f in d["facturas"]:
        fila = filas[f["numero_completo"]]
        # Coma decimal, que es lo que entiende la hoja de cálculo; y el mismo número.
        assert fila["Total"] == _gestoria().euros(f["total_cent"]).replace(".", ",")
        assert fila["BaseImponible"] == _gestoria().euros(f["base_cent"]).replace(".", ",")
        assert fila["Cuota"] == _gestoria().euros(f["cuota_cent"]).replace(".", ",")
        assert fila["TipoAEAT"] == f["tipo_aeat"]
    assert filas["TOTALES"]["Total"] == _gestoria().euros(d["totales"]["total_cent"]).replace(".", ",")


def test_un_nombre_que_parece_formula_no_se_ejecuta_al_abrir_el_csv():
    """El nombre lo teclea el cliente desde su teléfono: es texto de fuera.

    Excel ejecuta como fórmula cualquier celda que empiece por «=», «+», «-» o «@». El apóstrofo
    delante la convierte en texto sin quitarle ni un carácter, que es lo que hay que hacer con un
    apellido que de verdad empieza por guion.
    """
    seguro = _gestoria()._seguro
    assert seguro("=1+1") == "'=1+1"
    assert seguro("@SUM(A1:A9)") == "'@SUM(A1:A9)"
    assert seguro("-Ortiz") == "'-Ortiz"
    assert seguro("Obres Ortiz SL") == "Obres Ortiz SL"       # lo normal no se toca
    assert seguro(None) == ""


# ─────────────── XML: validación de verdad contra el esquema ───────────────
def test_el_esquema_es_un_xsd_valido():
    """Antes de validar con él, que el esquema compile. Un XSD roto valida cualquier cosa."""
    assert _validador() is not None


def test_el_xml_generado_valida_contra_el_esquema(cliente, encargado, facturas):
    """La prueba que pide la mejora: validar el documento, no buscar una cadena dentro.

    `assertValid` levanta `DocumentInvalid` con la línea y el motivo; se deja salir tal cual
    porque el mensaje de lxml dice exactamente qué elemento falla, que es lo que hace falta leer
    cuando esto se rompa.
    """
    r = cliente.get(f"/api/gestoria/libro.xml?desde={HOY}&hasta={HOY}", headers=encargado)
    assert r.status_code == 200
    assert "application/xml" in r.headers["content-type"]
    assert f"libro_facturas_{HOY}_{HOY}.xml" in r.headers["content-disposition"]
    _validador().assertValid(etree.fromstring(r.content))


def test_el_xml_de_un_periodo_vacio_tambien_valida(cliente, encargado):
    """El libro de un mes cerrado tiene cero facturas y sigue siendo un libro válido."""
    lejos = (date.today() - timedelta(days=3650)).strftime("%Y-%m-%d")
    r = cliente.get(f"/api/gestoria/libro.xml?desde={lejos}&hasta={lejos}", headers=encargado)
    _validador().assertValid(etree.fromstring(r.content))


def test_el_fichero_de_ejemplo_valida_contra_el_esquema():
    """El ejemplo que se le enseña a la gestoría tiene que valer de verdad.

    Es la prueba que evita el ridículo clásico: mandar un fichero de muestra que el propio esquema
    rechaza. Y de paso fija los tres casos que el ejemplo documenta —simplificada, completa con
    destinatario y factura antigua sin huella—, que son los que rompen un importador.
    """
    g = _gestoria()
    arbol = etree.parse(str(g.EJEMPLO_XML))
    _validador().assertValid(arbol)
    facturas = arbol.getroot().findall(f".//{{{ESPACIO}}}Factura")
    assert len(facturas) == 3
    tipos = [f.findtext(f"{{{ESPACIO}}}TipoFactura") for f in facturas]
    assert "F1" in tipos and "F2" in tipos
    assert any(f.find(f"{{{ESPACIO}}}Destinatario") is not None for f in facturas)
    assert any(f.find(f"{{{ESPACIO}}}Huella") is None for f in facturas)


@pytest.mark.parametrize("que_se_rompe, buscar, poner", [
    # Un importe con tres decimales: el error clásico de quien genera el XML a mano.
    ("tres decimales", "<ImporteTotal>11.00</ImporteTotal>", "<ImporteTotal>11.001</ImporteTotal>"),
    # Una fecha en formato español, que es lo que manda cualquier hoja de cálculo mal exportada.
    ("fecha española", "<FechaExpedicion>2026-12-04</FechaExpedicion>",
     "<FechaExpedicion>04/12/2026</FechaExpedicion>"),
    # Un tipo de factura que no existe en el catálogo de la AEAT.
    ("tipo inventado", "<TipoFactura>F2</TipoFactura>", "<TipoFactura>F7</TipoFactura>"),
    # Una huella a medias: 10 caracteres en vez de 64.
    ("huella corta", "<Huella>3F9A21C7B04E5D6188AA0C3E7F5B91D2460E8A77C1B3F0592D4E6A8B0C1D2E3F</Huella>",
     "<Huella>3F9A21C7B0</Huella>"),
    # Falta un campo obligatorio del libro registro.
    ("sin base imponible", "<BaseImponible>10.00</BaseImponible>", ""),
])
def test_el_esquema_caza_un_documento_roto(que_se_rompe, buscar, poner):
    """Que el esquema diga que sí al bueno no demuestra nada si también se lo dice al malo.

    Se parte del ejemplo —que ya se ha comprobado válido— y se le estropea **una** cosa cada vez.
    Si alguna de estas cinco pasara la validación, el esquema no estaría comprobando ese campo y el
    error llegaría a la gestoría.
    """
    texto = _gestoria().EJEMPLO_XML.read_text(encoding="utf-8")
    assert buscar in texto, f"el ejemplo ya no contiene lo que esta prueba rompe: {que_se_rompe}"
    roto = texto.replace(buscar, poner, 1)
    with pytest.raises(etree.DocumentInvalid):
        _validador().assertValid(etree.fromstring(roto.encode("utf-8")))


def test_el_xml_escapa_lo_que_teclea_el_cliente(cliente, camarero, encargado):
    """Un nombre con «&» y «<» no puede romper el documento ni colar etiquetas.

    Es el motivo de construir el XML con ElementTree en vez de pegando cadenas: si se pegara, este
    nombre cerraría la etiqueta antes de tiempo y el fichero entero dejaría de validar.
    """
    f = _factura(cliente, camarero, encargado, tipo="completa", cliente_nif="B87654321",
                 cliente_nombre="Ortiz & Fills <SL>")
    r = cliente.get(f"/api/gestoria/libro.xml?desde={HOY}&hasta={HOY}", headers=encargado)
    _validador().assertValid(etree.fromstring(r.content))
    assert b"<SL>" not in r.content               # no se ha colado como etiqueta
    arbol = etree.fromstring(r.content)
    nombres = [e.text for e in arbol.iter(f"{{{ESPACIO}}}Nombre")]
    assert "Ortiz & Fills <SL>" in nombres        # y el dato llega entero, no recortado
    assert f["numero_completo"]


def test_el_esquema_se_descarga_por_la_misma_puerta(cliente, encargado):
    """La gestoría tiene que poder validar por su cuenta; si no, el esquema no sirve de nada."""
    r = cliente.get("/api/gestoria/esquema.xsd", headers=encargado)
    assert r.status_code == 200
    assert "libro_facturas.xsd" in r.headers["content-disposition"]
    # Lo que se sirve es un XSD que compila, no un texto cualquiera.
    assert etree.XMLSchema(etree.fromstring(r.content)) is not None


# ─────────────── Quién puede pedirlo ───────────────
@pytest.mark.parametrize("ruta", ["/libro", "/libro.csv", "/libro.xml", "/esquema.xsd"])
def test_el_libro_es_de_gestion(cliente, camarero, cocina, ruta):
    """Lleva el NIF y el nombre de cada cliente que pidió factura, y lo facturado del trimestre."""
    assert cliente.get(f"/api/gestoria{ruta}", headers=camarero).status_code == 403
    assert cliente.get(f"/api/gestoria{ruta}", headers=cocina).status_code == 403
    assert cliente.get(f"/api/gestoria{ruta}").status_code == 401


def test_la_gestoria_no_tiene_ninguna_puerta_de_escritura(cliente, encargado):
    """Un libro registro que su propio generador puede tocar no vale como libro registro."""
    from app.gestoria import router

    metodos = {m for r in router.routes for m in r.methods}
    assert metodos == {"GET"}, f"el módulo de gestoría ha dejado de ser solo de lectura: {metodos}"
