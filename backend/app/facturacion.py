"""La factura: quién la pide, de qué parte de la cuenta, y hasta cuándo se emite sola.

Hasta aquí la factura era cosa del TPV: el camarero pulsaba y salía. Lo que se añade es que la
pida **el cliente desde su teléfono**, y eso obliga a escribir tres reglas que antes vivían en la
cabeza de quien estaba en la caja.

**De qué parte.** Una mesa de cuatro que paga a escote genera cuatro cobros. La factura de Ana no
es la de la mesa: es lo que puso Ana. Por eso `facturas.pago_id` —con `0` cuando la factura cubre
la cuenta entera— y por eso la regla que no se puede romper: *o una por cabeza, o una de todos*.
Las dos cosas a la vez serían cobrar dos veces lo mismo sobre el papel.

**Hasta cuándo sola.** Que la app emita facturas de días cerrados descuadra el arqueo de aquel día,
así que mientras la caja del día siga abierta la factura sale sin que intervenga nadie, y después
no. Pero «después ya no se puede» es falso: el Reglamento de facturación (RD 1619/2012) obliga a
expedirla cuando el cliente la pide, y permite hacer una factura completa a partir de una
simplificada ya emitida. Así que después **sí se puede, la emite el encargado**, y el documento
lleva las dos fechas: la de expedición y la de la operación. La app, en vez de decir que es
imposible, dice a qué teléfono o correo hay que pedirla.

**Qué ve el cliente.** `publica()` devuelve el documento sin nada de dentro: ni camarero, ni
estación de cocina, ni el resto de la mesa. Y con el detalle cuadrado, porque en una factura la
suma de las líneas tiene que ser el total; cuando alguien paga su parte de lo compartido, esa parte
aparece como una línea con su nombre y no como un céntimo que falta.

**Que no se pueda reescribir.** La clave única impide repetir un número, pero no impedía cambiar
los importes de una factura ya emitida. Desde `29_huella_facturas.sql` cada factura se sella con una
huella SHA-256 de sus datos obligatorios **más la huella de la anterior**, como manda el RD
1007/2023; tocar una rompe la cadena de ahí en adelante y `verificar_cadena()` dice exactamente
dónde. El envío a la AEAT no entra aquí: esto es la cadena y el registro.
"""
import hashlib
from datetime import datetime

from fastapi import HTTPException

from . import modificadores
from .db import conn, q, q1

CUENTA_ENTERA = 0          # `pago_id` de la factura que cubre todo el pedido

# Tipos de factura de la AEAT: F1 = factura completa, F2 = simplificada (ticket).
TIPO_AEAT = {"completa": "F1", "simplificada": "F2"}


# ─────────────── Lecturas ───────────────
def _ajuste(clave: str, por_defecto: str = "") -> str:
    fila = q1("SELECT valor FROM ajustes WHERE clave=%s", (clave,))
    return str(fila["valor"]) if fila else por_defecto


def iva_pct() -> int:
    try:
        return int(_ajuste("iva_pct", "10"))
    except ValueError:
        return 10


def datos_del_local() -> dict:
    """Lo del local que va impreso, y solo eso.

    `ajustes` tiene dentro topes de pedido y minutos de aviso; nada de eso pinta en una factura ni
    tiene por qué salir a internet.
    """
    return {c: _ajuste(f"local_{c}") for c in ("nombre", "nif", "direccion", "telefono", "email")}


def numero_completo(f: dict) -> str:
    return f"{f['serie']}{f['ejercicio']}/{f['numero']:05d}"


def fila(fid: int) -> dict:
    f = q1("SELECT * FROM facturas WHERE id=%s", (fid,))
    if not f:
        raise HTTPException(404, "Factura no encontrada")
    f["numero_completo"] = numero_completo(f)
    f["fuera_de_fecha"] = fuera_de_fecha(f)
    return f


def fuera_de_fecha(f: dict) -> bool:
    """¿Se expidió un día distinto del de la operación?

    Cuando es así hay que decirlo en el documento; es lo que distingue una factura emitida en el
    momento de una emitida tres semanas después a petición del cliente.
    """
    if not f.get("operacion_en") or not f.get("emitida_en"):
        return False
    return f["operacion_en"].date() != f["emitida_en"].date()


def de_pedido(pedido_id: int) -> dict | None:
    """La factura de la cuenta entera, si la hay."""
    f = q1("SELECT id FROM facturas WHERE pedido_id=%s AND pago_id=%s",
           (pedido_id, CUENTA_ENTERA))
    return fila(f["id"]) if f else None


def de_pago(pago_id: int) -> dict | None:
    f = q1("SELECT id FROM facturas WHERE pago_id=%s", (pago_id,))
    return fila(f["id"]) if f else None


def del_pedido_por_cabezas(pedido_id: int) -> list[dict]:
    """Las facturas de cobros sueltos de este pedido.

    Lleva el número montado porque quien pregunta esto es una pantalla que tiene que **decir** qué
    facturas hay —«este cobro ya tiene la A2026/00042»— y no solo contarlas.
    """
    return q("""SELECT id, pago_id,
                       CONCAT(serie, ejercicio, '/', LPAD(numero, 5, '0')) AS numero_completo
                FROM facturas WHERE pedido_id=%s AND pago_id<>%s ORDER BY id""",
             (pedido_id, CUENTA_ENTERA))


# ─────────────── El plazo ───────────────
def _hoy() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def plazo(operacion_en: datetime | None) -> dict:
    """¿Puede la app emitirla sola, o hay que pedírsela al local?

    Abierto solo si la operación es **de hoy** y la caja de hoy no está cerrada. Un día que no es
    hoy ya está contado, aunque nadie haya pulsado el cierre Z: emitir contra él cambiaría un
    arqueo que alguien ya dio por bueno.
    """
    local = datos_del_local()
    como = f"Llama al {local['telefono']}" if local.get("telefono") else "Llama al restaurante"
    if local.get("email"):
        como += f" o escribe a {local['email']}"
    if not operacion_en:
        return {"abierto": False, "motivo": "Esta cuenta todavía no está cobrada", "como_pedirla": como}
    dia = operacion_en.strftime("%Y-%m-%d")
    if dia != _hoy():
        return {"abierto": False, "dia": dia, "como_pedirla": como,
                "motivo": "Esa cuenta es de otro día y su caja ya está cerrada"}
    a = q1("SELECT estado FROM arqueos WHERE fecha=%s", (dia,))
    if a and a["estado"] == "cerrado":
        return {"abierto": False, "dia": dia, "como_pedirla": como,
                "motivo": "La caja del día ya está cerrada"}
    return {"abierto": True, "dia": dia, "motivo": None, "como_pedirla": como}


def app_activa() -> bool:
    return _ajuste("factura_app", "si").strip().lower() in ("si", "sí", "1", "true")


# ─────────────── La huella encadenada (RD 1007/2023) ───────────────
# La fórmula no se improvisa ni se deduce. Sale, campo por campo, de:
#
#   AEAT, «Detalle de las especificaciones técnicas para generación de la huella o hash de los
#   registros de facturación», aplicación VERI*FACTU, versión 0.1.2, 27/08/2024
#   (apartado 3 «Datos de entrada», caso a: registros de facturación de alta; apartado 5, formato
#   de salida; apartado 6.1, ejemplo).
#
# De ahí, literalmente: los ocho campos van **en ese orden**, concatenados como
# `nombreCampo1=valorCampo1&nombreCampo2=valorCampo2&…` —sin separador al final—, con los valores
# «eliminando los espacios al inicio y al final»; un campo sin valor va como `nombre=` y nada
# detrás (que es el caso de `Huella` en el primer registro); la cadena se codifica en UTF-8; y la
# huella se escribe «en sistema hexadecimal» y «en mayúsculas», con SHA-256.
#
# Y no se da por buena porque lo parezca: `test_huella.py` la pasa por los **dos ejemplos de registro
# de alta publicados por la AEAT** en el apartado 6 de ese documento y tiene que reproducir sus dos
# huellas carácter a carácter. Si se tocara el orden, el separador, el formato de la fecha, el de
# los importes, la codificación o las mayúsculas, esa prueba dejaría de pasar.
#
# Un matiz del documento que conviene no descubrir tarde: en los campos numéricos la AEAT acepta
# «indistintamente los valores con una o dos posiciones en los decimales, sin tener relevancia los
# ceros a la derecha», o sea que `123.1` y `123.10` son los dos válidos **como entrada**. Aquí se
# escriben siempre con dos decimales, que es una de las formas buenas y es la de los ejemplos; lo
# que no se puede suponer es lo contrario: si algún día hubiera que comprobar la huella de un
# registro hecho por OTRO sistema, habría que probar las dos formas, porque el mismo importe con
# uno o con dos decimales da hashes distintos aunque los dos sean correctos.
def _dos_decimales(cent: int) -> str:
    """Céntimos a «123.45». Con enteros, nunca con coma flotante: la huella de un importe mal
    redondeado es una huella distinta, y aquí un céntimo invalida el documento entero."""
    signo = "-" if cent < 0 else ""
    cent = abs(int(cent))
    return f"{signo}{cent // 100}.{cent % 100:02d}"


def valores_de_huella(f: dict) -> list[tuple[str, str]]:
    """Los ocho campos del cálculo, en el orden del documento de la AEAT y ya recortados.

    Todo sale de la propia fila, incluidos el NIF del emisor y el instante de generación del
    registro: por eso se congelaron al sellar (ver `29_huella_facturas.sql`).
    """
    return [(clave, str(valor).strip()) for clave, valor in (
        ("IDEmisorFactura", f.get("huella_nif") or ""),
        ("NumSerieFactura", numero_completo(f)),
        ("FechaExpedicionFactura", f["emitida_en"].strftime("%d-%m-%Y")),
        ("TipoFactura", TIPO_AEAT.get(f["tipo"], "F2")),
        ("CuotaTotal", _dos_decimales(f["iva_cent"])),
        ("ImporteTotal", _dos_decimales(f["total_cent"])),
        ("Huella", f.get("huella_anterior") or ""),
        ("FechaHoraHusoGenRegistro", f.get("huella_momento") or ""),
    )]


def cadena_de(valores: list[tuple[str, str]]) -> str:
    """Los ocho campos ya elegidos, montados como manda el documento: `clave=valor` unidos por `&`.

    Va suelta de la factura a propósito, para poder pasarle los ejemplos de la AEAT tal cual vienen
    publicados —con su NIF y su número de serie, que no son los de este local— y comprobar que el
    cálculo reproduce sus huellas. Una fórmula fiscal que solo se compara consigo misma no está
    comprobada.
    """
    return "&".join(f"{clave}={valor}" for clave, valor in valores)


def huella_de_valores(valores: list[tuple[str, str]]) -> str:
    return hashlib.sha256(cadena_de(valores).encode("utf-8")).hexdigest().upper()


def cadena_de_huella(f: dict) -> str:
    return cadena_de(valores_de_huella(f))


def huella_de(f: dict) -> str:
    """La huella que le corresponde a esa fila **con los datos que tiene ahora**.

    Comparar esto con la columna `huella` es toda la verificación: si alguien cambió un importe, un
    tipo o una fecha, el recálculo deja de coincidir.
    """
    return huella_de_valores(valores_de_huella(f))


CAMPOS_CADENA = """id, serie, ejercicio, numero, tipo, iva_cent, total_cent, emitida_en,
                   huella, huella_anterior, huella_momento, huella_nif"""


def _momento_de_registro(cuando: datetime) -> str:
    """`FechaHoraHusoGenRegistro`: aaaa-mm-ddThh:mm:ss+hh:mm, con el huso de la máquina.

    Es un dato del registro, no de la factura, y por eso se guarda tal cual se usó: el huso puede
    cambiar (verano/invierno) y recomponerlo más tarde daría otra cadena.
    """
    return cuando.astimezone().replace(microsecond=0).isoformat()


def verificar_cadena() -> dict:
    """Recorre la serie entera y devuelve dónde se rompe, si se rompe.

    Tres comprobaciones, que cazan cosas distintas:

      · el eslabón guardado tiene que ser la huella de la factura inmediatamente anterior — eso
        detecta que **falta una** (borrada) o que se ha colado una en medio;
      · la huella guardada tiene que coincidir con el recálculo de sus propios datos — eso detecta
        que **se ha reescrito** una factura emitida;
      · una vez empezada la cadena, ninguna factura puede estar sin sellar — si no, bastaría con
        poner la huella a NULL para sacar una factura del recorrido.

    Las anteriores al arranque de la cadena (instalación que ya facturaba antes de la migración) se
    cuentan aparte y no se verifican: no tienen con qué.

    Se para en la primera rotura, porque a partir de ahí todo lo que sigue está roto por arrastre y
    señalarlo no añade información: lo que hay que mirar es la primera.
    """
    filas = q(f"SELECT {CAMPOS_CADENA} FROM facturas ORDER BY id")
    # Los dos extremos, guardados fuera de la tabla (ver 34_cadena_y_freno.sql). Sin ellos, la
    # verificación solo podía comparar la tabla consigo misma, y había dos maneras de callarla:
    # vaciar todos los sellos (no queda cadena que comprobar) y borrar la última factura de la
    # serie (no hay nadie detrás que la eche en falta). Las dos daban «ok».
    primera_sellada = _ajuste("cadena_primera")
    ultima_emitida = _ajuste("cadena_ultima")
    primera = next((i for i, f in enumerate(filas) if f["huella"]), None)
    if primera is None:
        if ultima_emitida:
            return {"ok": False, "facturas": len(filas), "sin_huella": len(filas),
                    "rotura": {"factura_id": None, "numero_completo": primera_sellada or "—",
                               "clase": "sellos_borrados",
                               "motivo": "No queda ninguna factura sellada, pero esta instalación "
                                         "ha emitido facturas con huella: han borrado los sellos.",
                               "esperado": ultima_emitida, "encontrado": "",
                               "emitida_en": None}}
        return {"ok": True, "facturas": len(filas), "encadenadas": 0, "sin_huella": len(filas),
                "desde": None, "ultima_huella": None, "rotura": None}
    anteriores = filas[:primera]
    cadena = filas[primera:]
    anterior, ultima = "", None
    for f in cadena:
        total = len(filas)
        if not f["huella"]:
            return _rotura(f, total, len(anteriores), "sin_sellar",
                           "Esta factura está dentro de la cadena y no tiene huella: se la ha "
                           "borrado después de emitirla.",
                           esperado="una huella", encontrado="")
        guardado = f["huella_anterior"] or ""
        if guardado != anterior:
            return _rotura(f, total, len(anteriores), "no_encadena",
                           "El eslabón guardado no es la huella de la factura anterior: falta un "
                           "registro de la serie o se ha intercalado uno.",
                           esperado=anterior, encontrado=guardado)
        recalculada = huella_de(f)
        if recalculada != f["huella"]:
            return _rotura(f, total, len(anteriores), "huella_alterada",
                           "La huella sellada no coincide con los datos de la factura: algo se ha "
                           "cambiado después de emitirla.",
                           esperado=recalculada, encontrado=f["huella"])
        anterior = ultima = f["huella"]

    desde = numero_completo(cadena[0])
    # Los dos extremos, que es lo que la tabla sola no puede contradecir.
    if primera_sellada and desde != primera_sellada:
        return _rotura(cadena[0], len(filas), len(anteriores), "falta_el_arranque",
                       "La cadena no empieza donde debería: han desaparecido las primeras "
                       "facturas selladas de la serie.",
                       esperado=primera_sellada, encontrado=desde)
    if ultima_emitida and ultima != ultima_emitida:
        return _rotura(cadena[-1], len(filas), len(anteriores), "falta_el_final",
                       "La última huella emitida no es la de la última factura que queda: han "
                       "borrado el final de la serie.",
                       esperado=ultima_emitida, encontrado=ultima or "")
    return {"ok": True, "facturas": len(filas), "encadenadas": len(cadena),
            "sin_huella": len(anteriores), "desde": desde,
            "ultima_huella": ultima, "rotura": None}


def _rotura(f: dict, total: int, sin_huella: int, clase: str, motivo: str,
            esperado: str, encontrado: str) -> dict:
    return {"ok": False, "facturas": total, "sin_huella": sin_huella,
            "rotura": {"factura_id": f["id"], "numero_completo": numero_completo(f),
                       "clase": clase, "motivo": motivo,
                       "esperado": esperado, "encontrado": encontrado,
                       "emitida_en": f["emitida_en"]}}


# ─────────────── Emitir ───────────────
def emitir(*, pedido_id: int, total_cent: int, operacion_en: datetime | None,
           pago_id: int = CUENTA_ENTERA, tipo: str = "simplificada",
           nif: str | None = None, nombre: str | None = None, direccion: str | None = None,
           pedida_por: str = "local", cliente_id: int | None = None) -> dict:
    """Emite la factura, o devuelve la que ya había.

    Un ticket solo puede dar lugar a una factura: la segunda petición devuelve la primera, no una
    nueva. Eso ya lo garantizaba la clave única de la tabla, pero hay que devolverla en vez de
    reventar, porque el cliente que pulsa dos veces no está haciendo nada mal.
    """
    if tipo not in ("simplificada", "completa"):
        raise HTTPException(422, "El tipo de factura solo puede ser simplificada o completa")
    ya = q1("SELECT id FROM facturas WHERE pedido_id=%s AND pago_id=%s", (pedido_id, pago_id))
    if ya:
        return fila(ya["id"])

    # O una por cabeza, o una de todos. Nunca las dos: la suma de los justificantes es la cuenta.
    if pago_id == CUENTA_ENTERA:
        por_cabezas = del_pedido_por_cabezas(pedido_id)
        if por_cabezas:
            raise HTTPException(409, f"Esta mesa ya tiene {len(por_cabezas)} factura(s) por cabeza; "
                                     "una de la cuenta entera cobraría dos veces lo mismo")
    elif de_pedido(pedido_id):
        raise HTTPException(409, "Esta mesa ya tiene factura de la cuenta entera; "
                                 "para separarla hay que rectificar aquella")

    if tipo == "completa" and not (nif and nombre):
        raise HTTPException(422, "La factura completa necesita NIF y nombre del cliente")
    if total_cent <= 0:
        raise HTTPException(409, "No se factura un importe de cero")

    pct = iva_pct()
    base = round(total_cent / (1 + pct / 100))
    # La fecha de expedición entra en la huella, así que se decide aquí y se guarda tal cual: si se
    # dejara al valor por omisión de la columna, el cálculo usaría una hora y la tabla otra.
    ahora = datetime.now().replace(microsecond=0)
    ejercicio = ahora.year                   # la numeración va por año de expedición
    registro = {"serie": "A", "ejercicio": ejercicio, "tipo": tipo, "emitida_en": ahora,
                "iva_cent": total_cent - base, "total_cent": total_cent,
                "huella_momento": _momento_de_registro(ahora), "huella_nif": _ajuste("local_nif")}
    with conn() as c, c.cursor() as cur:
        # EL CANDADO VA PRIMERO, y sobre una fila común a toda la serie.
        #
        # Antes se tomaba con el `MAX(numero)+1 … FOR UPDATE`, y ese candado solo serializa dentro
        # del MISMO ejercicio: en el cambio de año, una factura de 2026 y otra de 2027 no se ven
        # entre sí y pueden colgar las dos del mismo eslabón. Una fila sentinela
        # (`cadena_candado`) no tiene ejercicio, así que a la serie se entra de uno en uno siempre.
        cur.execute("SELECT id FROM cadena_candado WHERE id=1 FOR UPDATE")
        cur.execute("""SELECT COALESCE(MAX(numero), 0) + 1 AS n FROM facturas
                       WHERE serie='A' AND ejercicio=%s FOR UPDATE""", (ejercicio,))
        registro["numero"] = numero = cur.fetchone()["n"]
        # El eslabón sale de `ajustes.cadena_ultima` y no de la última fila de la tabla. Es la
        # misma huella, pero guardada fuera: así, si alguien borra la última factura de la serie,
        # el final de la cadena sigue dicho en otro sitio y la verificación lo nota. Deducirlo de
        # la tabla era deducirlo justamente de lo que se quiere vigilar.
        cur.execute("SELECT valor FROM ajustes WHERE clave='cadena_ultima' FOR UPDATE")
        extremo = cur.fetchone()
        registro["huella_anterior"] = (extremo["valor"] if extremo else "") or ""
        registro["huella"] = huella_de(registro)
        cur.execute("""INSERT INTO facturas (serie, ejercicio, numero, pedido_id, pago_id, tipo,
                         pedida_por, cliente_nif, cliente_nombre, cliente_direccion, cliente_id,
                         base_cent, iva_cent, total_cent, emitida_en, operacion_en,
                         huella, huella_anterior, huella_momento, huella_nif)
                       VALUES ('A',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (ejercicio, numero, pedido_id, pago_id, tipo, pedida_por,
                     nif, nombre, direccion, cliente_id,
                     base, total_cent - base, total_cent, ahora, operacion_en,
                     registro["huella"], registro["huella_anterior"],
                     registro["huella_momento"], registro["huella_nif"]))
        fid = cur.lastrowid
        # Los dos extremos de la cadena, en la MISMA transacción que la factura: no pueden quedar
        # uno sin el otro. `cadena_primera` solo se escribe la primera vez (de ahí el `valor=''`).
        cur.execute("UPDATE ajustes SET valor=%s WHERE clave='cadena_ultima'",
                    (registro["huella"],))
        cur.execute("UPDATE ajustes SET valor=%s WHERE clave='cadena_primera' AND valor=''",
                    (numero_completo(registro),))
    return fila(fid)


# ─────────────── El documento que ve el cliente ───────────────
def _lineas_de(f: dict) -> list[dict]:
    """El detalle, cuadrado con el total.

    Cuando alguien paga su parte de lo compartido, las líneas compartidas **no** se marcan con su
    pago (siguen abiertas para los demás), así que las suyas no suman lo que puso. La diferencia se
    escribe con su nombre: en una factura no puede faltar un céntimo sin explicación.
    """
    if f["pago_id"] == CUENTA_ENTERA:
        lineas = modificadores.de_lineas(
            q("""SELECT l.id, l.cantidad, l.precio_cent, pr.nombre AS producto
                 FROM lineas_pedido l JOIN productos pr ON pr.id=l.producto_id
                 WHERE l.pedido_id=%s AND l.estado<>'anulada' ORDER BY l.id""",
              (f["pedido_id"],)))
    else:
        lineas = modificadores.de_lineas(
            q("""SELECT l.id, l.cantidad, l.precio_cent, pr.nombre AS producto
                 FROM lineas_pedido l JOIN productos pr ON pr.id=l.producto_id
                 WHERE l.pago_id=%s ORDER BY l.id""", (f["pago_id"],)))
    detalle = [{"cantidad": l["cantidad"], "producto": l["producto"],
                "precio_cent": l["precio_cent"],
                # Lo elegido va en la propia línea de la factura: el cliente tiene que poder ver
                # por qué su hamburguesa costó 11,50 y no 10,50 (mejora 5).
                "modificadores": [m["nombre"] for m in l.get("modificadores") or []],
                "importe_cent": l["cantidad"] * l["precio_cent"]} for l in lineas]
    resto = f["total_cent"] - sum(l["importe_cent"] for l in detalle)
    if resto > 0:
        detalle.append({"cantidad": 1, "producto": "Parte de lo que compartía la mesa",
                        "precio_cent": resto, "importe_cent": resto})
    return detalle


def publica(f: dict | int) -> dict:
    """La factura como la ve el teléfono: el documento y nada de la cocina.

    Ni quién la sirvió, ni en qué plancha se hizo, ni lo que pidieron los demás. Un cliente tiene
    derecho a su factura, no al parte de trabajo del local.
    """
    f = fila(f) if isinstance(f, int) else f
    p = q1("""SELECT p.cerrado_en, m.nombre AS mesa FROM pedidos p
              LEFT JOIN mesas m ON m.id=p.mesa_id WHERE p.id=%s""", (f["pedido_id"],))
    return {"id": f["id"], "numero_completo": f["numero_completo"], "tipo": f["tipo"],
            "emitida_en": f["emitida_en"], "operacion_en": f["operacion_en"],
            "fuera_de_fecha": f["fuera_de_fecha"],
            "alcance": "mesa" if f["pago_id"] == CUENTA_ENTERA else "mio",
            "cliente_nif": f["cliente_nif"], "cliente_nombre": f["cliente_nombre"],
            "cliente_direccion": f["cliente_direccion"],
            "base_cent": f["base_cent"], "iva_cent": f["iva_cent"],
            "total_cent": f["total_cent"], "iva_pct": iva_pct(),
            "local": datos_del_local(), "mesa": p["mesa"] if p else None,
            "lineas": _lineas_de(f)}
