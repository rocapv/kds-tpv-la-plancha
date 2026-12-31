"""El libro de facturas emitidas, en el formato que se le puede mandar a la gestoría.

Lo que el local tiene hoy es la factura de una en una: se ve en pantalla y se descarga como texto.
Eso sirve para el cliente y no sirve para quien lleva la contabilidad, que lo que necesita es **el
trimestre entero de una vez** y en algo que su programa sepa leer. Pedírselo al encargado como
«hazme una captura de cada factura» es lo que convierte un cierre de IVA en una tarde perdida.

Se emiten dos formatos y por motivos distintos, no por duplicar:

  · **CSV** para la persona. Se abre en una hoja de cálculo, se mira, se cuadra a mano y se pega en
    el programa de contabilidad que haya. Es el formato que de verdad se usa en una gestoría
    pequeña, con `;` de separador y la coma decimal, que es lo que espera un Excel en español.
  · **XML con su esquema** para la máquina. Un CSV no se puede validar: si falta una columna o una
    fecha viene en formato americano, el error aparece tres pasos más tarde y en casa de otro. El
    XML se valida contra `esquemas/libro_facturas.xsd` **antes** de salir del local, así que lo que
    se manda o cuadra o no se manda. El esquema viaja con el fichero (`GET
    /api/gestoria/esquema.xsd`) para que la gestoría pueda comprobarlo por su cuenta, que es la
    mitad de la gracia de tener esquema.

**Esto no es un remitido a la AEAT.** Ni el formato ni el esquema son los del SII ni los de
Verifactu: es el libro registro de facturas expedidas que pide el artículo 63 del Reglamento del IVA
(RD 1624/1992), con los campos que ese artículo enumera —número, fecha de expedición, fecha de la
operación, destinatario, base imponible, tipo y cuota— más la huella del RD 1007/2023, que no la
pide el libro pero sí permite a la gestoría comprobar que lo que ha recibido es lo que se emitió.

**De dónde sale cada dato.** Todo de la tabla `facturas`, sin recalcular nada: la factura ya guarda
base, cuota y total congelados, y volver a dividir aquí daría un céntimo distinto el día que cambie
el IVA de los ajustes. La única excepción es el **tipo impositivo**, que no está en la tabla; cómo
se deduce y por qué se puede deducir con seguridad está en `_tipo_impositivo`.

**Solo lee.** No hay ninguna ruta aquí que escriba: un libro registro que su propio generador puede
tocar no vale como libro registro.
"""
import csv
import io
from datetime import date, datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from fastapi import APIRouter, Depends, HTTPException, Response

from .auth import exige
from .db import q, q1

ESPACIO = "urn:burglarking:libro-facturas:1.0"
VERSION = "1.0"

ESQUEMAS = Path(__file__).resolve().parent / "esquemas"
ESQUEMA_XSD = ESQUEMAS / "libro_facturas.xsd"
EJEMPLO_XML = ESQUEMAS / "libro_facturas_ejemplo.xml"

# Tipos de factura de la AEAT. Se repite aquí el mismo par que en `facturacion.TIPO_AEAT` a
# propósito: el libro es un documento con su propio formato y no puede cambiar de contenido porque
# alguien reordene un diccionario en otro módulo.
TIPO_AEAT = {"completa": "F1", "simplificada": "F2"}

# Los tipos de IVA vigentes en España. Se usan para reconocer cuál se aplicó (ver
# `_tipo_impositivo`), no para calcular nada.
TIPOS_LEGALES = (0, 2, 4, 5, 10, 21)

CABECERA_CSV = ("Numero", "Serie", "Ejercicio", "FechaExpedicion", "FechaOperacion",
                "Tipo", "TipoAEAT", "NIF", "Nombre", "Direccion",
                "TipoImpositivo", "BaseImponible", "Cuota", "Total", "Origen", "Huella")

router = APIRouter(prefix="/api/gestoria", tags=["gestoria"])


# ─────────────── Importes y fechas, escritos de una sola manera ───────────────
def euros(cent: int | None) -> str:
    """Céntimos a «1234.56», con enteros y sin coma flotante.

    Es la misma cautela de `facturacion._dos_decimales` y por el mismo motivo: dividir por 100 en
    coma flotante devuelve 10.299999999999999 para 1030 céntimos, y un libro de IVA que descuadra
    un céntimo lo devuelve la gestoría entero. El punto decimal es el del XML (`xs:decimal`); la
    coma del CSV se pone al escribirlo.
    """
    cent = int(cent or 0)
    signo = "-" if cent < 0 else ""
    cent = abs(cent)
    return f"{signo}{cent // 100}.{cent % 100:02d}"


def _coma(importe: str) -> str:
    """El mismo número con coma decimal, que es lo que entiende una hoja de cálculo en español."""
    return importe.replace(".", ",")


def _fecha(valor) -> str | None:
    if valor is None:
        return None
    return valor.strftime("%Y-%m-%d") if isinstance(valor, (date, datetime)) else str(valor)


def _dia(texto: str, nombre: str) -> date:
    """Un día del periodo, o 422.

    Se convierte a `date` aquí y se pasa como parámetro a la consulta; nunca se mete el texto en el
    SQL. Que además valide el formato es el efecto secundario útil: «31/12/2026» no llega a la base
    de datos a que ella decida qué significa.
    """
    try:
        return datetime.strptime(texto, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise HTTPException(422, f"La fecha «{nombre}» tiene que ser aaaa-mm-dd, y llegó «{texto}»")


def periodo(desde: str | None, hasta: str | None) -> tuple[date, date]:
    """El periodo pedido, o el mes en curso si no se pide ninguno.

    El mes corriente es el valor por omisión porque es lo que se consulta a diario; el trimestre se
    pide con las dos fechas, que es como lo pide la gestoría.
    """
    hoy = date.today()
    d = _dia(desde, "desde") if desde else hoy.replace(day=1)
    h = _dia(hasta, "hasta") if hasta else hoy
    if h < d:
        raise HTTPException(422, "El periodo acaba antes de empezar: revisa «desde» y «hasta»")
    return d, h


# ─────────────── El tipo impositivo, que no está guardado ───────────────
def _tipo_impositivo(base_cent: int, cuota_cent: int, por_defecto: int) -> int:
    """Qué tipo de IVA se aplicó, deducido de la base y la cuota ya congeladas.

    La tabla `facturas` guarda base y cuota, pero no el porcentaje. Deducirlo dividiendo
    (`cuota / base`) da números que no existen: una factura de 11,50 € al 10 % guarda base 10,45 y
    cuota 1,05, y esa división sale 10,05 %. Un libro de IVA con un tipo del 10,05 % lo rechaza
    cualquier programa de contabilidad.

    Lo que sí se puede hacer es al revés: probar los tipos que **existen** y quedarse con el que
    reproduce la cuota guardada. Con 10,45 de base, el 10 % da exactamente 1,05: encaja. Ningún otro
    tipo legal se acerca, porque entre dos tipos consecutivos hay puntos enteros de diferencia y el
    margen que se admite es un céntimo —el del redondeo del propio cálculo—, así que no hay empates
    posibles en importes de hostelería.

    Si nada encaja (una factura antigua con los importes a mano, o un tipo que ya no es legal) se
    devuelve el configurado en ajustes y **no se inventa**: es un dato que la gestoría va a cuadrar
    de todos modos contra la suma de las cuotas, que sale de la tabla y no de aquí.
    """
    if base_cent <= 0:
        return por_defecto
    error, pct = min((abs(round(base_cent * p / 100) - cuota_cent), p) for p in TIPOS_LEGALES)
    return pct if error <= 1 else por_defecto


def _iva_configurado() -> int:
    fila = q1("SELECT valor FROM ajustes WHERE clave='iva_pct'")
    try:
        return int(fila["valor"]) if fila else 10
    except (TypeError, ValueError):
        return 10


# ─────────────── El libro ───────────────
CAMPOS = """id, serie, ejercicio, numero, tipo, pedida_por, pedido_id, pago_id,
            cliente_nif, cliente_nombre, cliente_direccion,
            base_cent, iva_cent, total_cent, emitida_en, operacion_en, huella"""


def libro(desde: date, hasta: date) -> dict:
    """Las facturas expedidas en el periodo, en el orden de la serie, con sus totales.

    El filtro va por **fecha de expedición** y no por la de la operación, porque el libro registro
    de facturas expedidas se ordena por la fecha en que se expidió cada una: una factura que un
    cliente pide tres semanas después entra en el periodo en que se emitió, con su fecha de
    operación escrita al lado para que se vea que no es de ese día.

    El orden es `ejercicio, serie, numero` y no `emitida_en`: dos facturas del mismo segundo tienen
    un orden en la serie y solo uno, y es el que el libro tiene que enseñar.
    """
    filas = q(f"""SELECT {CAMPOS} FROM facturas
                  WHERE DATE(emitida_en) BETWEEN %s AND %s
                  ORDER BY ejercicio, serie, numero""", (desde, hasta))
    por_defecto = _iva_configurado()
    facturas = [_asiento(f, por_defecto) for f in filas]
    emisor = {c: _ajuste(f"local_{c}") for c in ("nif", "nombre", "direccion")}
    return {
        "emisor": emisor,
        "periodo": {"desde": _fecha(desde), "hasta": _fecha(hasta)},
        "generado_en": datetime.now().astimezone().replace(microsecond=0).isoformat(),
        "facturas": facturas,
        "totales": {
            "facturas": len(facturas),
            "base_cent": sum(f["base_cent"] for f in facturas),
            "cuota_cent": sum(f["cuota_cent"] for f in facturas),
            "total_cent": sum(f["total_cent"] for f in facturas),
        },
    }


def _ajuste(clave: str) -> str:
    fila = q1("SELECT valor FROM ajustes WHERE clave=%s", (clave,))
    return str(fila["valor"]).strip() if fila else ""


def _asiento(f: dict, iva_por_defecto: int) -> dict:
    base, cuota = int(f["base_cent"]), int(f["iva_cent"])
    return {
        "factura_id": f["id"],
        "numero_completo": f"{f['serie']}{f['ejercicio']}/{f['numero']:05d}",
        "serie": f["serie"], "ejercicio": int(f["ejercicio"]), "numero": int(f["numero"]),
        "tipo": f["tipo"], "tipo_aeat": TIPO_AEAT.get(f["tipo"], "F2"),
        "fecha_expedicion": _fecha(f["emitida_en"]),
        "fecha_operacion": _fecha(f["operacion_en"]),
        "cliente_nif": f["cliente_nif"], "cliente_nombre": f["cliente_nombre"],
        "cliente_direccion": f["cliente_direccion"],
        "tipo_impositivo": _tipo_impositivo(base, cuota, iva_por_defecto),
        "base_cent": base, "cuota_cent": cuota, "total_cent": int(f["total_cent"]),
        "origen": f["pedida_por"], "pedido_id": int(f["pedido_id"]),
        "pago_id": int(f["pago_id"]), "huella": f["huella"],
    }


# ─────────────── CSV ───────────────
# Un nombre de cliente que empieza por «=», «+», «-» o «@» lo trata Excel como fórmula y lo
# ejecuta al abrir el fichero. El nombre y la dirección los teclea el cliente desde su teléfono, así
# que son texto de fuera: se neutralizan poniéndoles delante un apóstrofo, que es lo que entiende la
# hoja de cálculo como «esto es texto». No se quita el carácter, porque un apellido puede empezar
# por guion y el libro tiene que decir lo que dice la factura.
_PELIGROSOS = ("=", "+", "-", "@", "\t", "\r")


def _seguro(valor: str | None) -> str:
    texto = "" if valor is None else str(valor)
    return "'" + texto if texto[:1] in _PELIGROSOS else texto


def a_csv(datos: dict) -> str:
    """El libro en CSV, con `;` y coma decimal.

    Dos decisiones que parecen cosmética y no lo son: el separador `;` porque con la coma decimal
    una coma de separador parte cada importe en dos columnas, y la marca de orden de bytes (BOM) al
    principio porque sin ella Excel abre el fichero en la codificación del sistema y «València»
    llega escrito «ValÃ¨ncia». Las dos son el formato que la gestoría puede abrir sin preguntar nada.
    """
    salida = io.StringIO()
    escritor = csv.writer(salida, delimiter=";", lineterminator="\r\n",
                          quoting=csv.QUOTE_MINIMAL)
    escritor.writerow(CABECERA_CSV)
    for f in datos["facturas"]:
        escritor.writerow((
            f["numero_completo"], f["serie"], f["ejercicio"],
            f["fecha_expedicion"], f["fecha_operacion"] or "",
            f["tipo"], f["tipo_aeat"],
            _seguro(f["cliente_nif"]), _seguro(f["cliente_nombre"]),
            _seguro(f["cliente_direccion"]),
            _coma(euros(f["tipo_impositivo"] * 100)),
            _coma(euros(f["base_cent"])), _coma(euros(f["cuota_cent"])),
            _coma(euros(f["total_cent"])),
            f["origen"], f["huella"] or "",
        ))
    # Fila de totales al final, con el periodo repetido en las dos columnas de fecha. Va dentro del
    # mismo fichero y no en uno aparte porque quien lo abre lo primero que hace es mirar si la suma
    # de la columna coincide con lo que dice el local; tenerlo delante ahorra la llamada.
    t = datos["totales"]
    escritor.writerow(("TOTALES", "", "", datos["periodo"]["desde"], datos["periodo"]["hasta"],
                       "", "", "", "", "", "",
                       _coma(euros(t["base_cent"])), _coma(euros(t["cuota_cent"])),
                       _coma(euros(t["total_cent"])), "", ""))
    return "\ufeff" + salida.getvalue()


# ─────────────── XML ───────────────
def _hijo(padre: ET.Element, nombre: str, texto=None) -> ET.Element:
    e = ET.SubElement(padre, f"{{{ESPACIO}}}{nombre}")
    if texto is not None:
        e.text = str(texto)
    return e


def a_xml(datos: dict) -> str:
    """El libro en XML del espacio `urn:burglarking:libro-facturas:1.0`.

    Se construye con `ElementTree` y no pegando cadenas, que es lo único que garantiza que un
    nombre de cliente con un «&» o un «<» salga escapado en vez de romper el documento. El URN como
    espacio de nombres —y no una dirección http— es a propósito: un espacio de nombres identifica,
    no se descarga, y poner una URL invita a que algún programa intente ir a buscarla. El local
    trabaja sin salida a internet.
    """
    ET.register_namespace("", ESPACIO)
    raiz = ET.Element(f"{{{ESPACIO}}}LibroFacturasEmitidas", {"version": VERSION})

    cabecera = _hijo(raiz, "Cabecera")
    emisor = _hijo(cabecera, "Emisor")
    _hijo(emisor, "Nif", datos["emisor"]["nif"])
    _hijo(emisor, "Nombre", datos["emisor"]["nombre"])
    if datos["emisor"]["direccion"]:
        _hijo(emisor, "Direccion", datos["emisor"]["direccion"])
    ET.SubElement(cabecera, f"{{{ESPACIO}}}Periodo",
                  {"desde": datos["periodo"]["desde"], "hasta": datos["periodo"]["hasta"]})
    _hijo(cabecera, "GeneradoEn", datos["generado_en"])

    lista = _hijo(raiz, "Facturas")
    for f in datos["facturas"]:
        e = ET.SubElement(lista, f"{{{ESPACIO}}}Factura",
                          {"pedido": str(f["pedido_id"]), "cobro": str(f["pago_id"])})
        _hijo(e, "NumSerieFactura", f["numero_completo"])
        _hijo(e, "Serie", f["serie"])
        _hijo(e, "Ejercicio", f["ejercicio"])
        _hijo(e, "Numero", f["numero"])
        _hijo(e, "TipoFactura", f["tipo_aeat"])
        _hijo(e, "FechaExpedicion", f["fecha_expedicion"])
        if f["fecha_operacion"]:
            _hijo(e, "FechaOperacion", f["fecha_operacion"])
        if f["cliente_nif"] or f["cliente_nombre"]:
            d = _hijo(e, "Destinatario")
            if f["cliente_nif"]:
                _hijo(d, "Nif", f["cliente_nif"])
            if f["cliente_nombre"]:
                _hijo(d, "Nombre", f["cliente_nombre"])
            if f["cliente_direccion"]:
                _hijo(d, "Direccion", f["cliente_direccion"])
        desglose = _hijo(e, "Desglose")
        _hijo(desglose, "TipoImpositivo", euros(f["tipo_impositivo"] * 100))
        _hijo(desglose, "BaseImponible", euros(f["base_cent"]))
        _hijo(desglose, "CuotaRepercutida", euros(f["cuota_cent"]))
        _hijo(e, "ImporteTotal", euros(f["total_cent"]))
        _hijo(e, "Origen", f["origen"])
        if f["huella"]:
            _hijo(e, "Huella", f["huella"])

    t = datos["totales"]
    totales = _hijo(raiz, "Totales")
    _hijo(totales, "Facturas", t["facturas"])
    _hijo(totales, "BaseImponible", euros(t["base_cent"]))
    _hijo(totales, "CuotaRepercutida", euros(t["cuota_cent"]))
    _hijo(totales, "ImporteTotal", euros(t["total_cent"]))

    ET.indent(raiz, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(raiz, encoding="unicode") + "\n"


def esquema() -> str:
    """El XSD, tal cual está en disco: es el contrato y no se genera."""
    return ESQUEMA_XSD.read_text(encoding="utf-8")


# ─────────────── Rutas ───────────────
# Todas de encargado: el libro lleva el NIF y el nombre de cada cliente que pidió factura completa,
# que son datos personales, y la lista entera de lo facturado. Un camarero no tiene nada que hacer
# aquí, y la carta de roles del proyecto (tabla 5 de la memoria) ya dice que la administración es
# del encargado para arriba.
def _descarga(nombre: str, periodo_: dict) -> dict:
    return {"Content-Disposition":
            f'attachment; filename="libro_facturas_{periodo_["desde"]}_{periodo_["hasta"]}.{nombre}"'}


@router.get("/libro")
def ver_libro(desde: str | None = None, hasta: str | None = None,
              u: dict = Depends(exige("encargado"))):
    """El libro en JSON, para pintarlo en pantalla antes de descargarlo."""
    return libro(*periodo(desde, hasta))


@router.get("/libro.csv")
def libro_csv(desde: str | None = None, hasta: str | None = None,
              u: dict = Depends(exige("encargado"))):
    datos = libro(*periodo(desde, hasta))
    return Response(a_csv(datos), media_type="text/csv; charset=utf-8",
                    headers=_descarga("csv", datos["periodo"]))


@router.get("/libro.xml")
def libro_xml(desde: str | None = None, hasta: str | None = None,
              u: dict = Depends(exige("encargado"))):
    datos = libro(*periodo(desde, hasta))
    return Response(a_xml(datos), media_type="application/xml; charset=utf-8",
                    headers=_descarga("xml", datos["periodo"]))


@router.get("/esquema.xsd")
def libro_esquema(u: dict = Depends(exige("encargado"))):
    """El esquema con el que la gestoría valida lo que le llega.

    Va por la misma puerta que el libro para que nadie tenga que buscarlo en el repositorio: un
    esquema que hay que pedir por correo es un esquema que nadie usa.
    """
    return Response(esquema(), media_type="application/xml; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="libro_facturas.xsd"'})
