"""Modificadores y variantes de un producto (36_modificadores.sql).

«Sin cebolla», «poco hecho», «con patatas +1,50». La hamburguesa no es un producto, son nueve, y
hasta ahora eso se apañaba con la nota de la línea: texto libre que no suma al precio, que no puede
obligar a elegir el punto de la carne y que la cocina lee tal y como lo haya escrito quien tomó la
comanda.

**Lo que hay que entender de este módulo, y es una sola cosa**: el precio de los modificadores se
mete DENTRO de `lineas_pedido.precio_cent`, que sigue siendo el precio unitario congelado. No se
suma aparte en ningún sitio. El total del pedido se calcula en seis lugares distintos y todos hacen
`cantidad * precio_cent`; si los extras fueran por su lado habría que acordarse de sumarlos en los
seis. `linea_modificadores` guarda el detalle **para imprimirlo**, no para calcular.

Todo en céntimos enteros y con signo: un modificador puede costar 0 («sin cebolla») o restar («sin
queso, −0,50»), que es como se hace un menú infantil sin duplicar la carta.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import auditoria
from .auth import exige
from .db import conn, q, q1

router = APIRouter(prefix="/api", tags=["modificadores"])


# ─────────────── Lectura: lo que necesita la pantalla para preguntar ───────────────
def de_productos(ids: list[int]) -> dict[int, list[dict]]:
    """Grupos con sus opciones, agrupados por producto. Una consulta, no una por producto.

    Devuelve solo lo activo: la carta que ve el TPV no ofrece un extra dado de baja. Lo que ya se
    vendió con él sigue contándolo, porque eso vive congelado en `linea_modificadores`.
    """
    if not ids:
        return {}
    marcas = ",".join(["%s"] * len(ids))
    filas = q(f"""SELECT g.id AS grupo_id, g.producto_id, g.nombre AS grupo, g.minimo, g.maximo,
                         g.orden AS grupo_orden,
                         m.id, m.nombre, m.precio_cent, m.orden
                  FROM modificador_grupos g
                  LEFT JOIN modificadores m ON m.grupo_id = g.id AND m.activo
                  WHERE g.producto_id IN ({marcas}) AND g.activo
                  ORDER BY g.producto_id, g.orden, g.id, m.orden, m.id""", tuple(ids))
    por_producto: dict[int, list[dict]] = {}
    for f in filas:
        grupos = por_producto.setdefault(f["producto_id"], [])
        if not grupos or grupos[-1]["id"] != f["grupo_id"]:
            grupos.append({"id": f["grupo_id"], "nombre": f["grupo"], "minimo": int(f["minimo"]),
                           "maximo": int(f["maximo"]), "opciones": []})
        if f["id"] is not None:          # el LEFT JOIN deja NULL un grupo todavía sin opciones
            grupos[-1]["opciones"].append({"id": f["id"], "nombre": f["nombre"],
                                           "precio_cent": f["precio_cent"]})
    return por_producto


def de_lineas(lineas: list[dict]) -> list[dict]:
    """Cuelga de cada línea lo que se eligió, en una sola consulta.

    Se usa en los cinco sitios que pintan líneas —TPV, cocina, cuenta por comensal, ticket de un
    cobro y factura—, porque en los cinco hay que ver «sin cebolla» o la comanda vuelve de cocina.
    """
    ids = [l["id"] for l in lineas if l.get("id")]
    if not ids:
        for l in lineas:
            l["modificadores"] = []
        return lineas
    marcas = ",".join(["%s"] * len(ids))
    elegidos: dict[int, list[dict]] = {}
    for f in q(f"""SELECT linea_id, grupo, nombre, precio_cent FROM linea_modificadores
                   WHERE linea_id IN ({marcas}) ORDER BY id""", tuple(ids)):
        elegidos.setdefault(f["linea_id"], []).append(
            {"grupo": f["grupo"], "nombre": f["nombre"], "precio_cent": f["precio_cent"]})
    for l in lineas:
        l["modificadores"] = elegidos.get(l.get("id"), [])
    return lineas


def texto(linea: dict) -> str:
    """Los modificadores de una línea en una sola frase, para la comanda y el ticket impresos."""
    return ", ".join(m["nombre"] for m in linea.get("modificadores") or [])


# ─────────────── Escritura: elegir al añadir la línea ───────────────
def validar(producto_id: int, elegidos: list[int] | None) -> tuple[int, list[dict]]:
    """Comprueba la elección contra la carta y devuelve (extra en céntimos, filas a congelar).

    Lo que se comprueba, y por qué cada cosa:

      · que cada modificador sea **de este producto** — si no, con el identificador de un extra de
        otro plato se le colaría a la hamburguesa un precio que no es suyo;
      · que no venga repetido — «doble de queso» se pide con dos unidades o con su propia opción,
        no mandando el mismo identificador dos veces;
      · que cada grupo tenga entre su `minimo` y su `maximo` — el mínimo es lo que impide mandar a
        cocina una hamburguesa sin punto de la carne, que es el olvido que acaba en plato devuelto.

    Se valida **todo antes de escribir nada**: una línea a medias en cocina es peor que un 422.
    """
    elegidos = list(elegidos or [])
    if len(set(elegidos)) != len(elegidos):
        raise HTTPException(422, "Hay un modificador repetido en la elección")

    grupos = {g["id"]: g for g in de_productos([producto_id]).get(producto_id, [])}
    if not grupos and elegidos:
        raise HTTPException(422, "Ese producto no tiene modificadores")

    por_id = {o["id"]: (g, o) for g in grupos.values() for o in g["opciones"]}
    cuantos: dict[int, int] = {gid: 0 for gid in grupos}
    filas, extra = [], 0
    for mid in elegidos:
        if mid not in por_id:
            raise HTTPException(422, f"El modificador {mid} no es de este producto")
        grupo, opcion = por_id[mid]
        cuantos[grupo["id"]] += 1
        extra += opcion["precio_cent"]
        filas.append({"modificador_id": mid, "grupo": grupo["nombre"],
                      "nombre": opcion["nombre"], "precio_cent": opcion["precio_cent"]})

    for gid, g in grupos.items():
        n = cuantos[gid]
        if n < g["minimo"]:
            raise HTTPException(422, f"«{g['nombre']}» necesita al menos "
                                     f"{g['minimo']} opción(es); has elegido {n}")
        if n > g["maximo"]:
            raise HTTPException(422, f"«{g['nombre']}» admite como mucho "
                                     f"{g['maximo']} opción(es); has elegido {n}")
    return extra, filas


def exige_elegir(producto_id: int) -> bool:
    """¿Este producto tiene algún grupo con `minimo >= 1`? Sin levantar nada.

    Hace falta aparte de `exigir_que_no_haga_falta_elegir` porque hay un camino que **no puede
    lanzar**: la comanda anticipada de una reserva la suelta un vigilante que envuelve su barrido
    en un `except Exception: pass`, así que una excepción ahí no rechaza la línea, se come el resto
    del barrido de ese minuto y vuelve a pasar al siguiente, para siempre. Ese camino pregunta con
    esto, se salta la línea y avisa a la sala.
    """
    return any(g["minimo"] >= 1 for g in de_productos([producto_id]).get(producto_id, []))


def exigir_que_no_haga_falta_elegir(producto_ids, donde: str) -> None:
    """Para los caminos que crean líneas SIN poder preguntar por los modificadores.

    `validar()` solo se llama desde el alta de línea del TPV, que es la única pantalla que pregunta.
    Hay tres caminos más que insertan en `lineas_pedido` —el pedido desde el móvil del cliente,
    aceptar una petición de la sala y soltar una reserva— y los tres se saltaban el mínimo: un
    camarero aceptando una petición colaba una hamburguesa sin punto de la carne, y nadie se
    enteraba hasta que el plato volvía de la mesa.

    Mientras esas pantallas no sepan preguntar, lo que NO pueden hacer es crear una línea inválida
    en silencio: si algún producto exige elegir, se rechaza con un mensaje que dice qué falta y
    desde dónde. Con la siembra de fábrica nada tiene `minimo >= 1`, así que hoy no estorba a nadie;
    el día que un local lo ponga, se entera en vez de servir mal.
    """
    ids = sorted({int(i) for i in producto_ids})
    if not ids:
        return
    exigen = {pid: [g["nombre"] for g in grupos if g["minimo"] >= 1]
              for pid, grupos in de_productos(ids).items()}
    exigen = {pid: g for pid, g in exigen.items() if g}
    if not exigen:
        return
    marcas = ",".join(["%s"] * len(exigen))
    nombres = {f["id"]: f["nombre"]
               for f in q(f"SELECT id, nombre FROM productos WHERE id IN ({marcas})",
                          tuple(exigen))}
    detalle = "; ".join(f"«{nombres.get(pid, pid)}» necesita elegir «" + "», «".join(g) + "»"
                        for pid, g in exigen.items())
    raise HTTPException(422, f"{detalle}. {donde} todavía no sabe preguntarlo, "
                             f"así que el pedido no se puede dar de alta por ahí.")


def guardar(cur, linea_id: int, filas: list[dict]) -> None:
    """Congela lo elegido. Recibe el cursor para ir en la MISMA transacción que la línea: una línea
    sin sus modificadores saldría a cocina diciendo otra cosa de la que se pidió."""
    for f in filas:
        cur.execute("""INSERT INTO linea_modificadores (linea_id, modificador_id, grupo, nombre,
                                                        precio_cent)
                       VALUES (%s,%s,%s,%s,%s)""",
                    (linea_id, f["modificador_id"], f["grupo"], f["nombre"], f["precio_cent"]))


# ─────────────── La carta: dar de alta grupos y opciones ───────────────
class NuevoGrupo(BaseModel):
    nombre: str = Field(min_length=2, max_length=40)
    minimo: int = Field(0, ge=0, le=20)
    maximo: int = Field(1, ge=1, le=20)
    orden: int = Field(0, ge=0, le=127)


class CambioGrupo(BaseModel):
    nombre: str | None = Field(None, min_length=2, max_length=40)
    minimo: int | None = Field(None, ge=0, le=20)
    maximo: int | None = Field(None, ge=1, le=20)
    orden: int | None = Field(None, ge=0, le=127)
    activo: bool | None = None


class NuevaOpcion(BaseModel):
    nombre: str = Field(min_length=1, max_length=40)
    precio_cent: int = Field(0, ge=-10000, le=10000)
    orden: int = Field(0, ge=0, le=127)


class CambioOpcion(BaseModel):
    nombre: str | None = Field(None, min_length=1, max_length=40)
    precio_cent: int | None = Field(None, ge=-10000, le=10000)
    orden: int | None = Field(None, ge=0, le=127)
    activo: bool | None = None


def _grupo(gid: int) -> dict:
    g = q1("SELECT * FROM modificador_grupos WHERE id=%s", (gid,))
    if not g:
        raise HTTPException(404, "Ese grupo de modificadores no existe")
    return g


def _opcion(mid: int) -> dict:
    m = q1("""SELECT m.*, g.nombre AS grupo FROM modificadores m
              JOIN modificador_grupos g ON g.id=m.grupo_id WHERE m.id=%s""", (mid,))
    if not m:
        raise HTTPException(404, "Ese modificador no existe")
    return m


@router.get("/productos/{prid}/modificadores")
def ver_modificadores(prid: int, u: dict = Depends(exige("encargado"))):
    """Los grupos de un producto **incluidos los dados de baja**: es la pantalla de la carta, y
    quien edita tiene que ver lo que apagó para poder volver a encenderlo."""
    if not q1("SELECT id FROM productos WHERE id=%s", (prid,)):
        raise HTTPException(404, "Producto no encontrado")
    grupos = q("""SELECT * FROM modificador_grupos WHERE producto_id=%s
                  ORDER BY orden, id""", (prid,))
    for g in grupos:
        g["opciones"] = q("SELECT * FROM modificadores WHERE grupo_id=%s ORDER BY orden, id",
                          (g["id"],))
    return grupos


@router.post("/productos/{prid}/modificadores", status_code=201)
def crear_grupo(prid: int, d: NuevoGrupo, u: dict = Depends(exige("encargado"))):
    if not q1("SELECT id FROM productos WHERE id=%s", (prid,)):
        raise HTTPException(404, "Producto no encontrado")
    if d.maximo < d.minimo:
        raise HTTPException(422, "El máximo no puede ser menor que el mínimo")
    with conn() as c, c.cursor() as cur:
        cur.execute("""INSERT INTO modificador_grupos (producto_id, nombre, minimo, maximo, orden)
                       VALUES (%s,%s,%s,%s,%s)""",
                    (prid, d.nombre.strip(), d.minimo, d.maximo, d.orden))
        gid = cur.lastrowid
    return _grupo(gid)


@router.patch("/modificador-grupos/{gid}")
def editar_grupo(gid: int, d: CambioGrupo, u: dict = Depends(exige("encargado"))):
    g = _grupo(gid)
    campos = {k: v for k, v in d.model_dump(exclude_unset=True).items() if v is not None}
    minimo = campos.get("minimo", g["minimo"])
    maximo = campos.get("maximo", g["maximo"])
    if maximo < minimo:
        raise HTTPException(422, "El máximo no puede ser menor que el mínimo")
    if campos:
        sets = ", ".join(f"{k}=%s" for k in campos)
        q(f"UPDATE modificador_grupos SET {sets} WHERE id=%s", (*campos.values(), gid))
    return _grupo(gid)


@router.delete("/modificador-grupos/{gid}")
def quitar_grupo(gid: int, u: dict = Depends(exige("encargado"))):
    """Baja lógica, como los productos: lo vendido con ese grupo sigue contándolo."""
    _grupo(gid)
    q("UPDATE modificador_grupos SET activo=0 WHERE id=%s", (gid,))
    return {"ok": True}


@router.post("/modificador-grupos/{gid}/opciones", status_code=201)
def crear_opcion(gid: int, d: NuevaOpcion, u: dict = Depends(exige("encargado"))):
    _grupo(gid)
    with conn() as c, c.cursor() as cur:
        cur.execute("""INSERT INTO modificadores (grupo_id, nombre, precio_cent, orden)
                       VALUES (%s,%s,%s,%s)""", (gid, d.nombre.strip(), d.precio_cent, d.orden))
        mid = cur.lastrowid
    return _opcion(mid)


@router.patch("/modificadores/{mid}")
def editar_opcion(mid: int, d: CambioOpcion, u: dict = Depends(exige("encargado"))):
    antes = _opcion(mid)
    campos = {k: v for k, v in d.model_dump(exclude_unset=True).items() if v is not None}
    if campos:
        sets = ", ".join(f"{k}=%s" for k in campos)
        q(f"UPDATE modificadores SET {sets} WHERE id=%s", (*campos.values(), mid))
    # El precio de un modificador es un precio de la carta: se audita igual que el del producto
    # (mejora 2). Cambiar «Extra de queso» de 1,00 a 2,00 mueve dinero en todas las comandas que
    # vengan después.
    if campos.get("precio_cent") is not None and campos["precio_cent"] != antes["precio_cent"]:
        auditoria.apuntar(u, auditoria.PRECIO_CAMBIADO, "modificadores", mid,
                          antes=auditoria.euros(antes["precio_cent"]),
                          despues=auditoria.euros(campos["precio_cent"]),
                          detalle=f"{antes['grupo']}: {antes['nombre']}")
    return _opcion(mid)


@router.delete("/modificadores/{mid}")
def quitar_opcion(mid: int, u: dict = Depends(exige("encargado"))):
    _opcion(mid)
    q("UPDATE modificadores SET activo=0 WHERE id=%s", (mid,))
    return {"ok": True}
