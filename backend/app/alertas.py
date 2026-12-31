"""Alertas operativas: comanda retrasada, mesa eterna y exceso de anulaciones (39_alertas.sql).

Los tiempos ya se medían —`/api/informe/tiempos` lleva meses diciendo cuánto tarda cada tramo—,
pero un informe es algo que alguien abre **después**, y estas tres cosas hay que verlas **mientras
pasan**. De ahí la mejora: lo que ya se medía, avisando.

── Por qué estas tres y no las que ya había ────────────────────────────────────────────────────

`/api/sala` ya tiene tres alertas y son buenas, pero todas miran el reloj del CLIENTE en la sala:
mesa sin que le tomen nota, cuenta sin cobrar, plato listo que nadie recoge. Las de aquí miran
otra cosa:

  · **comanda retrasada** — un plato que lleva demasiado en el fuego y todavía no está listo. Es
    lo contrario de la alerta del pase, que avisa de lo que YA está hecho y nadie recoge.
  · **mesa abierta demasiado tiempo** — el total, no un tramo. Una mesa puede ir pasando por todos
    los estados sin disparar ninguna de las otras y llevar dos horas abierta, que en un bar casi
    siempre significa una cuenta que se quedó sin cerrar, no una sobremesa.
  · **exceso de anulaciones en el turno** — esta no es de tiempos: es la que detecta que algo va
    mal, en la cocina o en la caja. Diez anulaciones en un turno no son diez despistes.

── Dónde se ven ────────────────────────────────────────────────────────────────────────────────

En la sala y en el pase, que es lo que pide el encargo, y por eso vive en un módulo propio en vez
de dentro de `/api/sala`: las dos pantallas llaman a la misma función y ven exactamente lo mismo.
Que cocina vea «mesa 4 lleva dos horas abierta» no sobra: en una barra, quien está en el pase es
muchas veces quien puede decírselo al que cobra.

── Lo que NO hace ──────────────────────────────────────────────────────────────────────────────

No manda nada a nadie: ni correo, ni mensaje, ni apunte en `avisos_empleado`. Se calculan al
preguntar y se pintan. Un aviso que se guarda hay que marcarlo como visto, y un aviso que hay que
marcar como visto acaba con doscientos sin leer; estos desaparecen solos en cuanto deja de ser
verdad lo que decían, que para esto es lo correcto.
"""
from .db import q, q1

# Lo que se enseña por pantalla, como mucho, por tipo de alerta. Una lista de cuarenta mesas
# retrasadas no se lee: se ignora, que es peor que no avisar.
TOPE_POR_TIPO = 8

POR_DEFECTO = {
    "alerta_comanda_min": 12,      # un plato que lleva 12 min en el fuego sin estar listo
    "alerta_mesa_min": 120,        # dos horas con la mesa abierta
    "alerta_anulaciones": 6,       # anulaciones en el turno a partir de las cuales se avisa
}


def umbrales() -> dict[str, int]:
    """Los umbrales, de `ajustes`, con los de fábrica como respaldo.

    Un valor que no se pueda leer como número no tumba el servicio ni apaga la alerta: cae en el
    de fábrica. Apagarla sería lo peor de los dos mundos, porque nadie se entera de que no avisa.
    """
    puestos = {f["clave"]: f["valor"] for f in
               q("SELECT clave, valor FROM ajustes WHERE clave LIKE 'alerta\\_%%'")}
    salida = {}
    for clave, respaldo in POR_DEFECTO.items():
        try:
            salida[clave] = max(1, int(puestos.get(clave, respaldo)))
        except (TypeError, ValueError):
            salida[clave] = respaldo
    return salida


def _comandas_retrasadas(minutos: int) -> list[dict]:
    """Platos mandados hace rato y todavía sin terminar.

    Se mira `enviada_en` y no la hora del pedido: lo que se le reclama a la cocina es lo que lleva
    EN LA COCINA, no lo que la mesa lleva pidiendo. Y se agrupa por comanda y estación, porque en
    el pase se lee «la 4, plancha, 18 minutos», no una lista de seis líneas de la misma mesa.
    """
    filas = q("""SELECT l.pedido_id, l.estacion, COALESCE(m.nombre, p.cliente, p.tipo) AS donde,
                        COUNT(*) AS platos,
                        MAX(TIMESTAMPDIFF(MINUTE, l.enviada_en, NOW())) AS minutos
                 FROM lineas_pedido l
                 JOIN pedidos p ON p.id = l.pedido_id
                 LEFT JOIN mesas m ON m.id = p.mesa_id
                 WHERE p.estado = 'abierto'
                   AND l.estado IN ('enviada','preparando')
                   AND l.enviada_en IS NOT NULL
                   AND TIMESTAMPDIFF(MINUTE, l.enviada_en, NOW()) >= %s
                 GROUP BY l.pedido_id, l.estacion, donde
                 ORDER BY minutos DESC
                 LIMIT %s""", (minutos, TOPE_POR_TIPO))
    return [{"tipo": "comanda_retrasada", "pedido_id": f["pedido_id"], "estacion": f["estacion"],
             "donde": f["donde"], "minutos": int(f["minutos"]), "cuantos": int(f["platos"]),
             "texto": (f"{f['donde']}: {f['platos']} plato(s) en {f['estacion']} "
                       f"desde hace {int(f['minutos'])} min")}
            for f in filas]


def _mesas_eternas(minutos: int) -> list[dict]:
    """Mesas que llevan demasiado tiempo abiertas, midiendo el total."""
    filas = q("""SELECT p.id AS pedido_id, COALESCE(m.nombre, p.cliente, p.tipo) AS donde,
                        TIMESTAMPDIFF(MINUTE, p.abierto_en, NOW()) AS minutos,
                        COALESCE(v.total_cent, 0) AS total_cent
                 FROM pedidos p
                 LEFT JOIN mesas m ON m.id = p.mesa_id
                 LEFT JOIN v_totales_pedido v ON v.pedido_id = p.id
                 WHERE p.estado = 'abierto'
                   AND TIMESTAMPDIFF(MINUTE, p.abierto_en, NOW()) >= %s
                 ORDER BY minutos DESC
                 LIMIT %s""", (minutos, TOPE_POR_TIPO))
    return [{"tipo": "mesa_eterna", "pedido_id": f["pedido_id"], "donde": f["donde"],
             "minutos": int(f["minutos"]), "importe_cent": int(f["total_cent"]),
             "texto": (f"{f['donde']}: {int(f['minutos'] // 60)} h {int(f['minutos'] % 60):02d} min "
                       f"con la mesa abierta")}
            for f in filas]


def _exceso_de_anulaciones(tope: int) -> list[dict]:
    """Anulaciones del turno, contra el tope.

    **Se cuentan desde la tabla `auditoria` y no desde `lineas_pedido`**, y eso no es un rodeo:
    `lineas_pedido` no guarda cuándo se anuló una línea —no hay columna de fecha para eso—, pero la
    auditoría de la mejora 2 apunta cada anulación con su hora, su autor y su importe, y **no se
    puede borrar**: dos disparadores rechazan el DELETE y el UPDATE. O sea que esta cuenta no la
    puede maquillar nadie, que para una alerta de «algo va mal» es justo lo que hace falta.

    «Turno» es **desde que se abrió la caja**, no «hoy» ni «las últimas horas», porque es lo que
    entiende el local: el turno empieza cuando alguien declara el fondo. Sin caja abierta se cuenta
    desde la medianoche, que es lo único que queda.
    """
    arqueo = q1("""SELECT abierto_en FROM arqueos
                   WHERE fecha = CURDATE() AND estado = 'abierto'""")
    desde = arqueo["abierto_en"] if arqueo else None
    acciones = ("linea_anulada", "pedido_anulado")
    if desde:
        fila = q1("""SELECT COUNT(*) AS n FROM auditoria
                     WHERE accion IN (%s,%s) AND cuando >= %s""", (*acciones, desde))
    else:
        fila = q1("""SELECT COUNT(*) AS n FROM auditoria
                     WHERE accion IN (%s,%s) AND DATE(cuando) = CURDATE()""", acciones)
    cuantas = int(fila["n"]) if fila else 0
    if cuantas < tope:
        return []
    return [{"tipo": "anulaciones", "cuantas": cuantas, "tope": tope, "desde": desde,
             "texto": (f"{cuantas} anulaciones en el turno (el aviso salta a las {tope}): "
                       f"míralo en la auditoría antes de cerrar")}]


def operativas(con_importes: bool = True) -> dict:
    """Las tres alertas, con sus umbrales. Las mismas para la sala y para el pase.

    `con_importes=False` para el pase, y no es un detalle de pintado: el importe de la mesa **viajaba
    en el JSON de `/api/kds`** hacia el rol cocina, y lo único que lo tapaba era que la pantalla no
    lo pintase. Eso no es no enviarlo: cualquiera con la sesión de cocina abierta lo veía pidiendo
    la ruta. Cocina necesita saber que la 4 lleva dos horas abierta —en una barra, quien está en el
    pase es muchas veces quien avisa al que cobra—, pero no cuánto lleva gastado.
    """
    u = umbrales()
    lista = (_comandas_retrasadas(u["alerta_comanda_min"])
             + _mesas_eternas(u["alerta_mesa_min"])
             + _exceso_de_anulaciones(u["alerta_anulaciones"]))
    if not con_importes:
        lista = [{k: v for k, v in a.items() if k != "importe_cent"} for a in lista]
    return {"alertas": lista, "umbrales": u}
