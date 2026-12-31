"""Rutas: sala.

Esto salió de `main.py` al trocearlo (mejora 20). **No se cambió una línea de código: se movió.**
Lo que decidió el corte fueron las cabeceras de sección que ya tenía el fichero.
"""
import asyncio
import json
import secrets
from datetime import datetime
from pathlib import Path

from fastapi import (APIRouter, Depends, FastAPI, Header, HTTPException, Request,
                     WebSocket, WebSocketDisconnect)
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .red import es_de_la_lan
from .auth import (abrir_sesion, cerrar_sesion, cifrar_clave, exige, exige_nivel,
                   usuario, usuario_de_token)
from . import almacen, clientes, comensales, cuenta, facturacion, mesaqr, pedido_cliente, reservas
from . import alertas as alertas_op   # `alertas` a secas choca con una variable de `sala()`
from . import auditoria, comanda, gestoria, intentos, modificadores, pantallas_kds, parque
from . import pasarela
from .db import conn, q, q1
from .simulacion import simulacion

from .modelos import *         # noqa: F401,F403
from .nucleo import _empleado_de_guardia, _minutos, empleado, exigir_abierto, hub, mesas, pedido_completo

router = APIRouter()


TIPOS_PLANO = ("muro", "zona", "mesa", "equipo", "puerta", "barra")




def _se_pisan(a: dict, b: dict) -> bool:
    return (a["x"] < b["x"] + b["ancho"] and a["x"] + a["ancho"] > b["x"]
            and a["y"] < b["y"] + b["alto"] and a["y"] + a["alto"] > b["y"])




def comprobar_sitio(elem: dict, excluir: int | None = None) -> None:
    """Lo que ocupa sitio físico (mesas, equipos, barra) no puede quedar dentro de un muro.
    Es la regla que pidió el encargado: no se coloca una silla en mitad de un tabique."""
    if elem["tipo"] in ("muro", "zona", "puerta"):
        return
    for muro in q("SELECT * FROM plano_elementos WHERE tipo='muro'"):
        if excluir and muro["id"] == excluir:
            continue
        if _se_pisan(elem, muro):
            raise HTTPException(422, f"Ahí hay un muro ({muro['nombre'] or 'sin nombre'}): "
                                     "eso no se puede colocar dentro de la pared")




@router.get("/api/plano")
def ver_plano(u: dict = Depends(usuario)):
    """El plano entero, con las mesas enlazadas y su estado de ocupación."""
    elementos = q("SELECT * FROM plano_elementos ORDER BY z, id")
    ocupadas = {m["mesa_id"]: m for m in q("""SELECT p.mesa_id, p.id AS pedido_id, p.abierto_en
                                              FROM pedidos p WHERE p.estado='abierto' AND p.mesa_id IS NOT NULL""")}
    mesas = {m["id"]: m for m in q("SELECT * FROM mesas")}
    for e in elementos:
        if e["tipo"] == "mesa" and e["mesa_id"] in mesas:
            m = mesas[e["mesa_id"]]
            e["mesa"] = {"nombre": m["nombre"], "zona": m["zona"], "plazas": m["plazas"],
                         "pedido_id": (ocupadas.get(m["id"]) or {}).get("pedido_id")}
    return {"elementos": elementos,
            "mesas_sin_colocar": [m for m in mesas.values()
                                  if m["id"] not in {e["mesa_id"] for e in elementos}]}




@router.post("/api/plano/elementos", status_code=201)
async def crear_elemento(d: ElementoPlano, u: dict = Depends(exige("encargado"))):
    if d.tipo not in TIPOS_PLANO:
        raise HTTPException(422, "Tipo de elemento desconocido")
    comprobar_sitio(d.model_dump())
    with conn() as c, c.cursor() as cur:
        cur.execute("""INSERT INTO plano_elementos
                       (tipo, nombre, mesa_id, puesto, x, y, ancho, alto, forma, icono, color, z)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (d.tipo, d.nombre, d.mesa_id, d.puesto, d.x, d.y, d.ancho, d.alto,
                     d.forma, d.icono, d.color, d.z))
        eid = cur.lastrowid
    await hub.emitir("plano")
    return q1("SELECT * FROM plano_elementos WHERE id=%s", (eid,))




@router.patch("/api/plano/elementos/{eid}")
async def mover_elemento(eid: int, d: CambioElemento, u: dict = Depends(exige("encargado"))):
    actual = q1("SELECT * FROM plano_elementos WHERE id=%s", (eid,))
    if not actual:
        raise HTTPException(404, "Elemento no encontrado")
    campos = {k: v for k, v in d.model_dump(exclude_unset=True).items() if v is not None}
    comprobar_sitio({**actual, **campos}, excluir=eid)
    if campos:
        q(f"UPDATE plano_elementos SET {', '.join(f'{k}=%s' for k in campos)} WHERE id=%s",
          (*campos.values(), eid))
    await hub.emitir("plano")
    return q1("SELECT * FROM plano_elementos WHERE id=%s", (eid,))




@router.delete("/api/plano/elementos/{eid}")
async def borrar_elemento(eid: int, u: dict = Depends(exige("encargado"))):
    q("DELETE FROM plano_elementos WHERE id=%s", (eid,))
    await hub.emitir("plano")
    return {"ok": True}




@router.post("/api/plano/generar")
async def generar_plano(u: dict = Depends(exige("encargado"))):
    """Dibuja un local entero de partida y reparte dentro las mesas que ya existen.

    Es el plano de un local de verdad leído desde arriba: fachada con su puerta, comedor a la
    izquierda, mirador acristalado abajo, atraque (barra) en el centro, cocina al fondo a la
    derecha con sus equipos, y el paso entre sala y cocina. A partir de aquí se arrastra.
    """
    q("DELETE FROM plano_elementos")
    muro = "#4a5160"
    piezas = [
        # perímetro
        ("muro", "Fachada norte", None, None, 10, 10, 980, 14, "rect", "", muro, 0),
        ("muro", "Fachada sur", None, None, 10, 976, 980, 14, "rect", "", muro, 0),
        ("muro", "Muro oeste", None, None, 10, 10, 14, 980, "rect", "", muro, 0),
        ("muro", "Muro este", None, None, 976, 10, 14, 980, "rect", "", muro, 0),
        # tabique de cocina y su paso
        ("muro", "Tabique de cocina", None, None, 620, 24, 14, 470, "rect", "", muro, 0),
        ("puerta", "Paso a cocina", None, None, 620, 494, 14, 120, "rect", "↔", "#f1c40f", 1),
        ("puerta", "Entrada", None, None, 120, 976, 120, 14, "rect", "⇕", "#f1c40f", 1),
        # zonas
        ("zona", "Comedor presurizado", None, "comedor", 24, 24, 380, 470, "rect", "", "#2471a3", 0),
        ("zona", "Mirador de la fractura", None, "mirador", 24, 510, 380, 460, "rect", "", "#1f618d", 0),
        ("zona", "Atraque", None, "atraque", 420, 24, 190, 946, "rect", "", "#5499c7", 0),
        ("zona", "Cocina", None, None, 640, 24, 336, 700, "rect", "", "#7d6608", 0),
        ("zona", "Oficina", None, "oficina", 640, 740, 160, 230, "rect", "", "#566573", 0),
        ("zona", "Recogida", None, "recogida", 812, 740, 164, 230, "rect", "", "#b9770e", 0),
        # mobiliario fijo
        ("barra", "Barra", None, "caja", 440, 60, 150, 300, "rect", "▤", "#117864", 2),
        # equipos de cocina, cada uno atado a su sección
        ("equipo", "Placa térmica", None, "plancha", 660, 60, 140, 110, "rect", "🍔", "#c0392b", 2),
        ("equipo", "Fritura", None, "freidora", 820, 60, 140, 110, "rect", "🍟", "#d68910", 2),
        ("equipo", "Cámara fría", None, "frios", 660, 200, 140, 110, "rect", "🥗", "#8e44ad", 2),
        ("equipo", "Barra de oxígeno", None, "barra", 820, 200, 140, 110, "rect", "🥤", "#229954", 2),
        ("equipo", "Pase", None, "pase", 660, 340, 300, 90, "rect", "🔔", "#7d6608", 2),
        ("equipo", "Lavado", None, None, 660, 450, 140, 100, "rect", "🚿", "#34495e", 2),
        ("equipo", "Cámara de despensa", None, None, 820, 450, 140, 100, "rect", "📦", "#34495e", 2),
    ]
    with conn() as c, c.cursor() as cur:
        cur.executemany("""INSERT INTO plano_elementos
            (tipo, nombre, mesa_id, puesto, x, y, ancho, alto, forma, icono, color, z)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", piezas)
        # Las mesas de verdad, repartidas dentro de la zona que les toca por su `zona`.
        cajas = {"sala": (60, 70, 330, 400), "terraza": (60, 560, 330, 380), "barra": (455, 400, 120, 520)}
        contador = {k: 0 for k in cajas}
        for m in q("SELECT * FROM mesas ORDER BY zona, id"):
            x0, y0, anchura, altura = cajas.get(m["zona"], cajas["sala"])
            i = contador.get(m["zona"], 0)
            contador[m["zona"]] = i + 1
            columnas = max(1, anchura // 120)
            cx = x0 + (i % columnas) * 120
            cy = y0 + (i // columnas) * 120
            cy = min(cy, y0 + max(0, altura - 90))
            cur.execute("""INSERT INTO plano_elementos
                (tipo, nombre, mesa_id, puesto, x, y, ancho, alto, forma, icono, color, z)
                VALUES ('mesa',%s,%s,NULL,%s,%s,%s,%s,%s,'',%s,3)""",
                        (m["nombre"], m["id"], cx, cy, 86, 86,
                         "circ" if m["zona"] != "barra" else "rect",
                         "#2b2f36"))
        c.commit()
    await hub.emitir("plano")
    return ver_plano(u)




@router.get("/api/puestos")
def listar_puestos(u: dict = Depends(usuario)):
    """El plano: cajas, colores y a qué pantalla entra quien esté en cada una."""
    return q("SELECT * FROM puestos ORDER BY orden, clave")




@router.get("/api/plantilla")
def plantilla(u: dict = Depends(exige("encargado"))):
    """Quién está en cada puesto ahora mismo, con la sesión abierta si la tiene."""
    return q("""SELECT e.id, e.nombre, e.rol, e.puesto, e.mapa_x, e.mapa_y,
                       p.nombre AS puesto_nombre, p.gui, p.rol_operativo,
                       MAX(s.ultimo_uso) AS ultimo_uso
                FROM empleados e
                LEFT JOIN puestos p ON p.clave = e.puesto
                LEFT JOIN sesiones s ON s.empleado_id = e.id AND s.caduca_en > NOW()
                WHERE e.activo
                GROUP BY e.id, p.nombre, p.gui, p.rol_operativo
                ORDER BY e.nombre""")




@router.put("/api/empleados/{eid}/puesto")
async def mover_empleado(eid: int, d: Destino, u: dict = Depends(exige("encargado"))):
    """Suelta la ficha de un empleado en un puesto del plano. Sus pantallas se enteran
    por el WebSocket y se van solas a la GUI que les toca."""
    e = q1("SELECT id, nombre FROM empleados WHERE id=%s AND activo", (eid,))
    if not e:
        raise HTTPException(404, "Empleado no encontrado")
    if d.puesto and not q1("SELECT clave FROM puestos WHERE clave=%s", (d.puesto,)):
        raise HTTPException(422, "Ese puesto no está en el plano")
    antes = q1("""SELECT p.nombre FROM empleados e LEFT JOIN puestos p ON p.clave=e.puesto
                  WHERE e.id=%s""", (eid,))
    q("UPDATE empleados SET puesto=%s, mapa_x=%s, mapa_y=%s WHERE id=%s",
      (d.puesto, d.x, d.y, eid))
    nuevo_puesto = q1("SELECT nombre, gui FROM puestos WHERE clave=%s", (d.puesto,)) if d.puesto else None

    # El aviso se GUARDA, no solo se emite: a quien cambian de puesto casi nunca está mirando
    # la pantalla en ese segundo —lo mueven precisamente porque hace falta en otro sitio—, así
    # que el aviso tiene que esperarle y seguir ahí cuando llegue. Y va firmado: saber quién te
    # ha movido es la mitad del aviso.
    if (antes or {}).get("nombre") != (nuevo_puesto or {}).get("nombre"):
        q("""INSERT INTO avisos_empleado (empleado_id, texto, detalle, de_quien)
             VALUES (%s,%s,%s,%s)""",
          (eid,
           f"{u['nombre']} te ha puesto en {nuevo_puesto['nombre']}" if nuevo_puesto
           else f"{u['nombre']} te ha dejado fuera de servicio",
           f"Tu pantalla ahora es {nuevo_puesto['gui']}" if nuevo_puesto and nuevo_puesto.get("gui")
           else "Sin pantalla asignada: solo verás el menú",
           u["id"]))
    # Cambiar de puesto es repartir permisos: el puesto lleva la `gui` y el `rol_operativo`, así
    # que mover a alguien decide a qué pantalla entra. Se audita por lo mismo que el rol.
    if (antes or {}).get("nombre") != (nuevo_puesto or {}).get("nombre"):
        auditoria.apuntar(u, auditoria.PUESTO_CAMBIADO, "empleados", eid,
                          antes=(antes or {}).get("nombre") or "fuera de servicio",
                          despues=(nuevo_puesto or {}).get("nombre") or "fuera de servicio",
                          detalle=f"{e['nombre']}"
                                  + (f" → {nuevo_puesto['gui']}"
                                     if nuevo_puesto and nuevo_puesto.get("gui") else ""))
    await hub.emitir("plantilla", empleado_id=eid, puesto=d.puesto)
    return q1("""SELECT e.id, e.nombre, e.rol, e.puesto, e.mapa_x, e.mapa_y,
                        p.nombre AS puesto_nombre, p.gui, p.rol_operativo
                 FROM empleados e LEFT JOIN puestos p ON p.clave=e.puesto
                 WHERE e.id=%s""", (eid,))




def sitio_en_puesto(p: dict, n: int) -> tuple[int, int]:
    """Dónde cae la ficha número `n` dentro de la caja de un puesto: dos por fila, sin pisarse."""
    x = p["x"] + 3 + (n % 2) * max(6, p["ancho"] // 2)
    y = p["y"] + 9 + (n // 2) * 8
    return (min(x, p["x"] + p["ancho"] - 4), min(y, p["y"] + p["alto"] - 3))




@router.get("/api/mis-avisos")
def mis_avisos(u: dict = Depends(usuario)):
    """Lo que esta persona tiene sin leer. Se pide al entrar y cuando algo cambia."""
    return q("""SELECT a.id, a.texto, a.detalle, a.creado_en, e.nombre AS de_quien
                FROM avisos_empleado a LEFT JOIN empleados e ON e.id = a.de_quien
                WHERE a.empleado_id=%s AND a.visto_en IS NULL
                ORDER BY a.id""", (u["id"],))




@router.post("/api/mis-avisos/{aid}/visto")
def marcar_aviso(aid: int, u: dict = Depends(usuario)):
    """«Enterado». Solo se pueden marcar los avisos propios."""
    n = q("UPDATE avisos_empleado SET visto_en=NOW() WHERE id=%s AND empleado_id=%s AND visto_en IS NULL",
          (aid, u["id"]))
    return {"ok": True}




@router.put("/api/puestos/{clave}")
async def editar_puesto(clave: str, d: CajaPuesto, u: dict = Depends(exige("encargado"))):
    """Mueve, estira o renombra la caja de un puesto en el mapa de la cantina.

    El mapa no es un dibujo bonito: dice qué puede hacer cada persona según dónde esté su
    ficha. Por eso se puede reordenar cuando cambia la sala, y por eso lo guarda el servidor.
    """
    p = q1("SELECT * FROM puestos WHERE clave=%s", (clave,))
    if not p:
        raise HTTPException(404, "Ese puesto no existe")
    campos = {k: v for k, v in d.model_dump().items() if v is not None}
    if not campos:
        return p
    if campos.get("x", p["x"]) + campos.get("ancho", p["ancho"]) > 100 or \
       campos.get("y", p["y"]) + campos.get("alto", p["alto"]) > 100:
        raise HTTPException(422, "La caja se sale del plano")
    sets = ", ".join(f"{k}=%s" for k in campos)
    q(f"UPDATE puestos SET {sets} WHERE clave=%s", (*campos.values(), clave))
    # Solo cuando cambia lo que REPARTE PERMISOS (la pantalla o el rol del puesto), no cuando se
    # mueve o se estira la caja en el plano: eso es colocar muebles y no da acceso a nada.
    reparten = [c for c in ("gui", "rol_operativo") if c in campos and campos[c] != p[c]]
    if reparten:
        auditoria.apuntar(u, auditoria.PUESTO_CAMBIADO, "puestos", None,
                          antes=", ".join(f"{c}={p[c]}" for c in reparten),
                          despues=", ".join(f"{c}={campos[c]}" for c in reparten),
                          detalle=f"puesto {clave}")
    await hub.emitir("plantilla", puesto=clave)
    return q1("SELECT * FROM puestos WHERE clave=%s", (clave,))




@router.post("/api/plantilla/reparto")
async def repartir_plantilla(u: dict = Depends(exige("encargado"))):
    """Coloca a todo el mundo en su sitio de un botón: cada rol a sus puestos, por turnos,
    para que no se amontonen todos en la plancha. Es un punto de partida razonable para
    abrir el servicio; luego el encargado arrastra lo que quiera."""
    puestos = q("SELECT * FROM puestos ORDER BY orden, clave")
    por_rol = {"camarero": [p for p in puestos if p["rol_operativo"] == "camarero"],
               "cocina":   [p for p in puestos if p["rol_operativo"] == "cocina"]}
    oficina = next((p for p in puestos if p["clave"] == "oficina"), None)
    descanso = next((p for p in puestos if p["clave"] == "descanso"), None)
    empleados = q("SELECT id, nombre, rol FROM empleados WHERE activo ORDER BY rol, id")
    turno = {"camarero": 0, "cocina": 0}
    ocupacion: dict[str, int] = {}
    colocados = 0
    for e in empleados:
        if e["rol"] == "encargado":
            destino = oficina
        else:
            sitios = por_rol.get(e["rol"]) or []
            if not sitios:
                destino = descanso
            else:
                destino = sitios[turno[e["rol"]] % len(sitios)]
                turno[e["rol"]] += 1
        if not destino:
            continue
        n = ocupacion.get(destino["clave"], 0)
        ocupacion[destino["clave"]] = n + 1
        x, y = sitio_en_puesto(destino, n)
        q("UPDATE empleados SET puesto=%s, mapa_x=%s, mapa_y=%s WHERE id=%s",
          (destino["clave"], x, y, e["id"]))
        colocados += 1
    await hub.emitir("plantilla", reparto=True)
    return {"colocados": colocados, "plantilla": plantilla(u)}




@router.patch("/api/pedidos/{pid}/comensales")
async def poner_comensales(pid: int, d: Comensales, u: dict = Depends(exige("camarero", "encargado"))):
    exigir_abierto(pid)
    q("UPDATE pedidos SET comensales=%s WHERE id=%s", (d.comensales, pid))
    await hub.emitir("mesas")
    return pedido_completo(pid)




@router.get("/api/sala")
def sala(u: dict = Depends(exige("camarero", "encargado"))):
    """Foto del servicio ahora mismo: ocupación y quién lleva esperando.

    Las alertas no miran el reloj del plato, sino el del cliente: una mesa a la que nadie ha
    tomado nota, una cuenta que nadie cobra o un plato listo que nadie recoge. Un plato puede
    salir en seis minutos y el cliente llevar veinte esperando; eso es lo que aquí se ve.
    """
    espera_nota = _minutos("sala_espera_nota", 6)
    espera_cuenta = _minutos("sala_espera_cuenta", 8)
    espera_pase = _minutos("sala_espera_pase", 5)

    mesas = q("""SELECT m.id, m.nombre, m.zona, m.plazas,
                        p.id AS pedido_id, p.abierto_en, p.comensales, e.nombre AS camarero,
                        v.total_cent,
                        TIMESTAMPDIFF(MINUTE, p.abierto_en, NOW()) AS minutos
                 FROM mesas m
                 LEFT JOIN pedidos p ON p.mesa_id=m.id AND p.estado='abierto'
                 LEFT JOIN empleados e ON e.id=p.empleado_id
                 LEFT JOIN v_totales_pedido v ON v.pedido_id=p.id
                 ORDER BY m.zona, m.id""")

    estados = {}
    for f in q("""SELECT l.pedido_id, l.estado, COUNT(*) n,
                         MAX(TIMESTAMPDIFF(MINUTE, l.lista_en, NOW())) AS min_listo
                  FROM lineas_pedido l JOIN pedidos p ON p.id=l.pedido_id
                  WHERE p.estado='abierto' AND l.estado<>'anulada'
                  GROUP BY l.pedido_id, l.estado"""):
        estados.setdefault(f["pedido_id"], {})[f["estado"]] = f

    alertas, ocupadas, comensales = [], 0, 0
    for m in mesas:
        if not m["pedido_id"]:
            m["estado"] = "libre"
            continue
        ocupadas += 1
        comensales += m["comensales"] or 0
        por_estado = estados.get(m["pedido_id"], {})
        m["lineas"] = {k: v["n"] for k, v in por_estado.items()}
        if not por_estado:
            m["estado"] = "sin_pedir"
            if m["minutos"] >= espera_nota:
                alertas.append({"tipo": "sin_nota", "mesa": m["nombre"], "pedido_id": m["pedido_id"],
                                "minutos": m["minutos"],
                                "texto": f"Mesa {m['nombre']}: {m['minutos']} min sentados y nadie les ha tomado nota"})
        elif set(por_estado) <= {"servida"}:
            m["estado"] = "esperando_cuenta"
            if m["minutos"] >= espera_cuenta:
                alertas.append({"tipo": "cuenta", "mesa": m["nombre"], "pedido_id": m["pedido_id"],
                                "minutos": m["minutos"], "importe_cent": m["total_cent"],
                                "texto": f"Mesa {m['nombre']}: todo servido y la cuenta sin cobrar"})
        elif "lista" in por_estado:
            m["estado"] = "pase"
            espera = por_estado["lista"].get("min_listo") or 0
            if espera >= espera_pase:
                alertas.append({"tipo": "pase", "mesa": m["nombre"], "pedido_id": m["pedido_id"],
                                "minutos": espera,
                                "texto": f"Mesa {m['nombre']}: hay {por_estado['lista']['n']} plato(s) listos desde hace {espera} min"})
        elif "pendiente" in por_estado:
            m["estado"] = "tomando_nota"
        else:
            m["estado"] = "en_cocina"

    alertas.sort(key=lambda a: a["minutos"], reverse=True)
    operativas = alertas_op.operativas()
    llevar = q("""SELECT COUNT(*) n FROM pedidos WHERE estado='abierto' AND tipo='llevar'""")[0]["n"]
    return {
        "ahora": datetime.now(),
        "mesas": mesas,
        "libres": len(mesas) - ocupadas,
        "ocupadas": ocupadas,
        "comensales": comensales,
        "por_mesa": round(comensales / ocupadas, 1) if ocupadas and comensales else None,
        "para_llevar": llevar,
        "alertas": alertas,
        # Las operativas (mejora 9) van APARTE y no mezcladas con las de arriba: aquellas miran el
        # reloj del cliente en la sala y estas la cocina y la caja. Juntarlas haría una lista en la
        # que no se distingue «a la 4 nadie le ha tomado nota» de «la 4 lleva dos horas abierta»,
        # que piden cosas distintas a personas distintas.
        "operativas": operativas["alertas"],
        "umbrales": {"nota": espera_nota, "cuenta": espera_cuenta, "pase": espera_pase,
                     **operativas["umbrales"]},
    }




@router.get("/api/informe/tiempos")
def informe_tiempos(fecha: str | None = None, u: dict = Depends(exige("encargado"))):
    """Cuánto dura cada tramo de la visita, con las marcas de tiempo que ya existen.

    abrir mesa → tomar nota → cocina → recoger del pase → cobrar. Medir solo la cocina engaña:
    un plato de seis minutos no salva una mesa que esperó veinte a que la atendieran.
    """
    dia = fecha or datetime.now().strftime("%Y-%m-%d")
    tramos = q1("""SELECT
        COUNT(DISTINCT p.id) AS visitas,
        ROUND(AVG(TIMESTAMPDIFF(SECOND, p.abierto_en, l.primera))) AS seg_nota,
        ROUND(AVG(TIMESTAMPDIFF(SECOND, l.primera, l.ultima_lista))) AS seg_cocina,
        ROUND(AVG(TIMESTAMPDIFF(SECOND, l.ultima_lista, p.cerrado_en))) AS seg_mesa,
        ROUND(AVG(TIMESTAMPDIFF(SECOND, p.abierto_en, p.cerrado_en))) AS seg_visita,
        ROUND(AVG(p.comensales), 1) AS comensales_medios
      FROM pedidos p
      JOIN (SELECT pedido_id, MIN(enviada_en) AS primera, MAX(lista_en) AS ultima_lista
            FROM lineas_pedido WHERE estado<>'anulada' GROUP BY pedido_id) l ON l.pedido_id=p.id
      WHERE p.estado='cobrado' AND DATE(p.cerrado_en)=%s AND l.primera IS NOT NULL""", (dia,))

    por_franja = q("""SELECT HOUR(p.abierto_en) AS hora, COUNT(*) AS visitas,
                             ROUND(AVG(TIMESTAMPDIFF(SECOND, p.abierto_en, p.cerrado_en))/60) AS min_visita
                      FROM pedidos p WHERE p.estado='cobrado' AND DATE(p.cerrado_en)=%s
                      GROUP BY hora ORDER BY hora""", (dia,))

    lentas = q("""SELECT p.id, m.nombre AS mesa, e.nombre AS camarero,
                         TIMESTAMPDIFF(MINUTE, p.abierto_en, p.cerrado_en) AS minutos,
                         v.total_cent
                  FROM pedidos p LEFT JOIN mesas m ON m.id=p.mesa_id
                  JOIN empleados e ON e.id=p.empleado_id
                  JOIN v_totales_pedido v ON v.pedido_id=p.id
                  WHERE p.estado='cobrado' AND DATE(p.cerrado_en)=%s
                  ORDER BY minutos DESC LIMIT 5""", (dia,))
    return {"fecha": dia, "tramos": tramos, "por_franja": por_franja, "mas_lentas": lentas}


@router.get("/api/solicitudes")
def listar_solicitudes(u: dict = Depends(exige("camarero", "encargado"))):
    filas = q("""SELECT s.*, m.nombre AS mesa FROM solicitudes s
                 LEFT JOIN mesas m ON m.id=s.mesa_id
                 WHERE s.estado='pendiente' ORDER BY s.creada_en""")
    # `motivo_retencion` ya viene en s.*: es lo primero que mira quien va a resolverla.
    for f in filas:
        # `sl.id` hace falta para poder corregir la cantidad antes de aceptar: sin él, la
        # pantalla no sabe a qué línea se refiere.
        f["lineas"] = q("""SELECT sl.id, sl.cantidad, sl.notas, sl.producto_id,
                                  p.nombre, p.precio_cent
                           FROM solicitud_lineas sl JOIN productos p ON p.id=sl.producto_id
                           WHERE sl.solicitud_id=%s""", (f["id"],))
        f["total_cent"] = sum(l["cantidad"] * l["precio_cent"] for l in f["lineas"])
    return filas




@router.post("/api/solicitudes/{sid}/aceptar")
async def aceptar_solicitud(sid: int, d: ResolucionSolicitud | None = None,
                            u: dict = Depends(exige("camarero", "encargado"))):
    """La convierte en pedido de verdad: a partir de aquí es una comanda como cualquier otra.

    Se pueden **corregir las cantidades** antes de aceptar, que es lo que hace falta cuando el
    cliente ha pedido once aguas queriendo una: se ajusta a una y entra. Cantidad 0 quita la
    línea; si no queda ninguna, es que lo que tocaba era rechazarla.
    """
    s = q1("SELECT * FROM solicitudes WHERE id=%s", (sid,))
    if not s:
        raise HTTPException(404, "Solicitud no encontrada")
    if s["estado"] != "pendiente":
        raise HTTPException(409, f"Esa solicitud ya está {s['estado']}")
    for ajuste in (d.lineas if d else []):
        if ajuste.cantidad == 0:
            q("DELETE FROM solicitud_lineas WHERE id=%s AND solicitud_id=%s", (ajuste.id, sid))
        else:
            q("UPDATE solicitud_lineas SET cantidad=%s WHERE id=%s AND solicitud_id=%s",
              (ajuste.cantidad, ajuste.id, sid))
    if not q1("SELECT COUNT(*) n FROM solicitud_lineas WHERE solicitud_id=%s", (sid,))["n"]:
        raise HTTPException(409, "No queda ninguna línea; recházala en vez de aceptarla")
    lineas = q("""SELECT sl.*, p.precio_cent, p.estacion, p.disponible, p.nombre
                  FROM solicitud_lineas sl JOIN productos p ON p.id=sl.producto_id
                  WHERE sl.solicitud_id=%s""", (sid,))
    agotados = [l["nombre"] for l in lineas if not l["disponible"]]
    if agotados:
        raise HTTPException(409, "Se ha agotado: " + ", ".join(agotados))
    # El mínimo de los modificadores también manda aquí (mejora 5): esta pantalla no pregunta, así
    # que si algún plato exige elegir, se rechaza en vez de colarlo sin elegir.
    modificadores.exigir_que_no_haga_falta_elegir([l["producto_id"] for l in lineas],
                                                 "Aceptar una petición de la sala")

    abierto = q1("SELECT id FROM pedidos WHERE mesa_id=%s AND estado='abierto'", (s["mesa_id"],)) \
        if s["mesa_id"] else None
    with conn() as c, c.cursor() as cur:
        if abierto:
            pid = abierto["id"]                               # se suma a lo que ya tiene la mesa
        else:
            cur.execute("""INSERT INTO pedidos (tipo, mesa_id, empleado_id, cliente)
                           VALUES (%s,%s,%s,%s)""",
                        ("sala" if s["mesa_id"] else "llevar", s["mesa_id"], u["id"], s["cliente"]))
            pid = cur.lastrowid
        for l in lineas:
            cur.execute("""INSERT INTO lineas_pedido
                           (pedido_id, producto_id, cantidad, precio_cent, notas, estacion)
                           VALUES (%s,%s,%s,%s,%s,%s)""",
                        (pid, l["producto_id"], l["cantidad"], l["precio_cent"],
                         l["notas"], l["estacion"]))
        cur.execute("""UPDATE solicitudes SET estado='aceptada', pedido_id=%s,
                       atendida_por=%s, resuelta_en=NOW() WHERE id=%s""", (pid, u["id"], sid))
    await hub.emitir("mesas")
    await hub.emitir("solicitudes", solicitud_id=sid)
    # El teléfono del cliente escucha el canal público, que no lleva datos: solo «vuelve a
    # mirar». Así ve que su comanda ha sido confirmada sin esperar al siguiente sondeo.
    await hub.emitir_publico("solicitud")
    return pedido_completo(pid)




@router.post("/api/solicitudes/{sid}/rechazar")
async def rechazar_solicitud(sid: int, d: ResolucionSolicitud | None = None,
                             u: dict = Depends(exige("camarero", "encargado"))):
    """Se rechaza **con motivo**, y el motivo llega al teléfono del cliente.

    Un pedido que desaparece sin explicación hace que el cliente lo repita, o que llame al
    camarero para preguntar: las dos cosas dan más trabajo que escribir «no nos queda».
    """
    s = q1("SELECT estado FROM solicitudes WHERE id=%s", (sid,))
    if not s:
        raise HTTPException(404, "Solicitud no encontrada")
    if s["estado"] != "pendiente":
        raise HTTPException(409, f"Esa solicitud ya está {s['estado']}")
    q("UPDATE solicitudes SET motivo_rechazo=%s WHERE id=%s",
      ((d.motivo.strip() if d and d.motivo else None), sid))
    q("""UPDATE solicitudes SET estado='rechazada', atendida_por=%s, resuelta_en=NOW()
         WHERE id=%s""", (u["id"], sid))
    await hub.emitir("solicitudes", solicitud_id=sid)
    await hub.emitir_publico("solicitud")
    return {"ok": True}




def _reserva_publica(r: dict) -> dict:
    """Lo que puede ver quien tiene el enlace: lo suyo y nada más.

    Ni el teléfono de otro, ni quién la cogió, ni el resto de la agenda del local.
    """
    return {"id": r["id"], "hora": r["hora"], "comensales": r["comensales"],
            "nombre": r["nombre"], "mesa": r["mesa"], "estado": r["estado"],
            "nota": r["nota"], "token": r["token"], "total_cent": r["total_cent"],
            "soltada_en": r["soltada_en"],
            "lineas": [{"nombre": l["nombre"], "cantidad": l["cantidad"],
                        "precio_cent": l["precio_cent"], "notas": l["notas"]}
                       for l in r["lineas"]]}




def _guardar_reserva(d: NuevaReserva, mesa: dict, ip: str | None, empleado_id: int | None) -> int:
    lineas = []
    for l in d.lineas:
        pr = q1("SELECT id, nombre, disponible FROM productos WHERE id=%s AND activo",
                (l.producto_id,))
        if not pr:
            raise HTTPException(404, "Ese producto ya no está en la carta")
        lineas.append(l)
    token = reservas.nuevo_token()
    with conn() as c, c.cursor() as cur:
        cur.execute("""INSERT INTO reservas (mesa_id, zona, hora, comensales, nombre, telefono,
                                             nota, token, origen_ip, creada_por, estado)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (mesa["id"], d.zona, d.hora, d.comensales, d.nombre.strip(), d.telefono,
                     d.nota, token, ip, empleado_id,
                     "confirmada" if empleado_id else "pendiente"))
        rid = cur.lastrowid
        for l in lineas:
            cur.execute("""INSERT INTO reserva_lineas (reserva_id, producto_id, cantidad, notas)
                           VALUES (%s,%s,%s,%s)""", (rid, l.producto_id, l.cantidad, l.notas))
    return rid




async def _soltar_reserva(rid: int, empleado_id: int) -> dict | None:
    """Manda a cocina el pedido adelantado de una reserva. Devuelve el pedido, o None si no
    había nada que soltar.

    La mesa puede estar ocupada todavía por quien se va a ir en cinco minutos: el pedido se crea
    igual, porque lo que importa es que cocina empiece. Al sentar a la reserva se le engancha.
    """
    r = reservas.completa(rid)
    if not r or not r["lineas"] or r["soltada_en"]:
        return None
    agotados = [l["nombre"] for l in r["lineas"] if not l["disponible"]]
    # Platos que EXIGEN elegir algo (mejora 5) y que este camino no sabe preguntar. Se calcula
    # aquí, de una vez y fuera de la transacción, y **no se lanza nada**: este camino lo recorre
    # `_vigilar_reservas()`, que envuelve el barrido entero en un `except Exception: pass`. Una
    # excepción aquí no solo dejaba esta reserva sin entrar en cocina: se llevaba por delante el
    # resto del barrido de ese minuto —las demás reservas y el cierre de visitas QR— y, como la
    # reserva seguía pendiente, volvía a reventar en el mismo sitio al minuto siguiente, para
    # siempre, sin dejar rastro en ningún lado. Se salta la línea y se avisa, igual que con lo
    # agotado.
    sin_elegir = [l["nombre"] for l in r["lineas"]
                  if l["disponible"] and modificadores.exige_elegir(l["producto_id"])]
    with conn() as c, c.cursor() as cur:
        if r["pedido_id"]:
            pid = r["pedido_id"]
        else:
            cur.execute("""INSERT INTO pedidos (tipo, mesa_id, comensales, empleado_id, cliente)
                           VALUES ('sala',%s,%s,%s,%s)""",
                        (r["mesa_id"], r["comensales"], empleado_id, r["nombre"]))
            pid = cur.lastrowid
        for l in r["lineas"]:
            if not l["disponible"]:
                continue                      # lo agotado no se manda: se avisa a la sala
            if l["nombre"] in sin_elegir:
                continue                      # hay que elegir algo y aquí no se puede: se avisa
            cur.execute("""INSERT INTO lineas_pedido
                           (pedido_id, producto_id, cantidad, precio_cent, notas, estacion,
                            estado, enviada_en)
                           VALUES (%s,%s,%s,%s,%s,%s,'enviada',NOW())""",
                        (pid, l["producto_id"], l["cantidad"], l["precio_cent"],
                         l["notas"], l["estacion"]))
        cur.execute("""UPDATE reservas SET pedido_id=%s, soltada_en=NOW() WHERE id=%s""",
                    (pid, rid))
    almacen.consumir_pedido(pid, empleado_id)
    for motivo, cuales in (("agotado", agotados), ("hay que elegir en el TPV", sin_elegir)):
        if not cuales:
            continue
        for e in q("SELECT id FROM empleados WHERE activo AND rol='encargado'"):
            q("""INSERT INTO avisos_empleado (empleado_id, texto, detalle)
                 VALUES (%s,%s,%s)""",
              (e["id"], f"Reserva de {r['nombre']} ({r['hora']:%H:%M}): {motivo}",
               ", ".join(cuales)[:200]))
    await hub.emitir("kds", pedido_id=pid)
    await hub.emitir("mesas")
    await hub.emitir("reservas", reserva_id=rid)
    await hub.emitir("carta")
    return pedido_completo(pid)




# ESTA RUTA TIENE QUE QUEDAR ANTES QUE `/api/publico/reservas/{token}`, unas líneas más abajo: son
# las dos del mismo nivel y FastAPI se queda con la primera que case, así que si se adelanta la del
# parámetro, «huecos» llega como testigo de reserva y esta queda inalcanzable. Es una restricción
# DENTRO de este fichero, no del orden de los `include_router`, y por eso se dice aquí: el día que
# se parta `rutas_sala.py` en dos (lo propone `docs/PENDIENTES.md`), las dos tienen que acabar en el
# mismo router o en este orden. `test_rutas.py` lo caza, pero enterarse antes sale más barato.
@router.get("/api/publico/reservas/huecos")
def publico_huecos(fecha: str, comensales: int = 2, zona: str | None = None):
    """Las horas libres de un día para ese grupo. Sin decir cuántas mesas hay ni quién tiene qué."""
    cfg = reservas.config()
    if not cfg["activas"]:
        raise HTTPException(409, "Ahora mismo no se admiten reservas")
    try:
        dia = datetime.fromisoformat(fecha)
    except ValueError:
        raise HTTPException(422, "Fecha mal escrita; se espera AAAA-MM-DD")
    if comensales < 1 or comensales > 30:
        raise HTTPException(422, "Número de comensales fuera de rango")
    libres = reservas.huecos(dia, comensales, zona, cfg)
    return {"fecha": dia.date(), "antelacion_min": cfg["antelacion_min"],
            "horario": cfg["horario"],
            "horas": [{"hora": h["hora"], "zona": h["zona"]} for h in libres]}




@router.post("/api/publico/reservas", status_code=201)
async def publico_reservar(d: NuevaReserva, request: Request):
    cfg = reservas.config()
    try:
        mesa = reservas.revisar(d.hora, d.comensales, d.zona, cfg)
    except reservas.NoSePuede as e:
        raise HTTPException(e.codigo, e.motivo)
    rid = _guardar_reserva(d, mesa, request.client.host if request.client else None, None)
    await hub.emitir("reservas", reserva_id=rid)
    return _reserva_publica(reservas.completa(rid))




@router.get("/api/publico/reservas/{token}")
def publico_ver_reserva(token: str):
    r = reservas.por_token(token)
    if not r:
        raise HTTPException(404, "No encuentro esa reserva")
    return _reserva_publica(r)




@router.post("/api/publico/reservas/{token}/anular")
async def publico_anular_reserva(token: str):
    r = reservas.por_token(token)
    if not r:
        raise HTTPException(404, "No encuentro esa reserva")
    if r["estado"] in ("sentada", "anulada", "no_show"):
        raise HTTPException(409, f"Esa reserva ya está {r['estado']}")
    q("UPDATE reservas SET estado='anulada', resuelta_en=NOW() WHERE id=%s", (r["id"],))
    await hub.emitir("reservas", reserva_id=r["id"])
    return {"id": r["id"], "estado": "anulada"}




@router.get("/api/reservas")
def listar_reservas(fecha: str | None = None, u: dict = Depends(exige("camarero", "encargado"))):
    dia = datetime.fromisoformat(fecha) if fecha else datetime.now()
    cfg = reservas.config()
    return {"fecha": dia.date(), "config": cfg, "reservas": reservas.agenda(dia)}




@router.post("/api/reservas", status_code=201)
async def crear_reserva_en_sala(d: NuevaReserva, u: dict = Depends(exige("camarero", "encargado"))):
    """La que coge un camarero por teléfono: se salta los quince minutos, porque el cliente
    puede estar en la puerta, pero no el solape: la mesa sigue sin poder estar en dos sitios."""
    cfg = reservas.config()
    try:
        mesa = reservas.revisar(d.hora, d.comensales, d.zona, cfg, saltar_antelacion=True,
                                mesa_id=d.mesa_id)
    except reservas.NoSePuede as e:
        raise HTTPException(e.codigo, e.motivo)
    rid = _guardar_reserva(d, mesa, None, u["id"])
    await hub.emitir("reservas", reserva_id=rid)
    return reservas.completa(rid)




@router.patch("/api/reservas/{rid}/mesa")
async def cambiar_mesa_de_reserva(rid: int, d: MesaDeReserva,
                                  u: dict = Depends(exige("camarero", "encargado"))):
    """«Os cambio a la M2».

    Pasa en toda sala: la mesa asignada se alarga, o llega un grupo mayor. Se comprueba que en
    la nueva quepan y que no haya otra reserva encima, y si el pedido adelantado ya estaba en
    cocina se muda con ellos.
    """
    r = reservas.completa(rid)
    if not r:
        raise HTTPException(404, "Reserva no encontrada")
    if r["estado"] in ("anulada", "no_show"):
        raise HTTPException(409, f"Esa reserva está {r['estado']}")
    mesa = q1("SELECT id, nombre, plazas FROM mesas WHERE id=%s", (d.mesa_id,))
    if not mesa:
        raise HTTPException(404, "Esa mesa no existe")
    if mesa["plazas"] < r["comensales"]:
        raise HTTPException(409, f"En la {mesa['nombre']} caben {mesa['plazas']}, "
                                 f"y son {r['comensales']}")
    if reservas.mesa_ocupada(mesa["id"], r["hora"], reservas.config(), excluir=rid):
        raise HTTPException(409, f"La {mesa['nombre']} ya está reservada a esa hora")
    q("UPDATE reservas SET mesa_id=%s WHERE id=%s", (mesa["id"], rid))
    if r["pedido_id"]:
        q("UPDATE pedidos SET mesa_id=%s WHERE id=%s AND estado='abierto'",
          (mesa["id"], r["pedido_id"]))
    await hub.emitir("reservas", reserva_id=rid)
    await hub.emitir("mesas")
    return reservas.completa(rid)




@router.post("/api/reservas/{rid}/{accion}")
async def mandar_reserva(rid: int, accion: str,
                         u: dict = Depends(exige("camarero", "encargado"))):
    """confirmar · sentar · soltar · no_show · anular."""
    r = reservas.completa(rid)
    if not r:
        raise HTTPException(404, "Reserva no encontrada")
    cfg = reservas.config()

    if accion == "confirmar":
        if r["estado"] != "pendiente":
            raise HTTPException(409, f"Esa reserva ya está {r['estado']}")
        q("UPDATE reservas SET estado='confirmada' WHERE id=%s", (rid,))

    elif accion == "soltar":
        if r["estado"] in ("anulada", "no_show"):
            raise HTTPException(409, f"Esa reserva está {r['estado']}")
        if not r["lineas"]:
            raise HTTPException(409, "Esa reserva no trae pedido adelantado")
        if r["soltada_en"]:
            raise HTTPException(409, "El pedido adelantado ya está en cocina")
        await _soltar_reserva(rid, u["id"])

    elif accion == "sentar":
        if r["estado"] in ("anulada", "no_show", "sentada"):
            raise HTTPException(409, f"Esa reserva está {r['estado']}")
        # Entre la reserva y ahora puede haber entrado alguien por la puerta: si la mesa está
        # ocupada por otro pedido, se dice y la sala decide dónde sentarlos.
        ocupada = q1("""SELECT id FROM pedidos WHERE mesa_id=%s AND estado='abierto'
                        AND (%s IS NULL OR id<>%s)""",
                     (r["mesa_id"], r["pedido_id"], r["pedido_id"]))
        if ocupada:
            raise HTTPException(409, f"La mesa {r['mesa']} tiene un pedido abierto (#{ocupada['id']})")
        if r["lineas"] and not r["soltada_en"]:
            await _soltar_reserva(rid, u["id"])
            r = reservas.completa(rid)
        pid = r["pedido_id"]
        if not pid:
            with conn() as c, c.cursor() as cur:
                cur.execute("""INSERT INTO pedidos (tipo, mesa_id, comensales, empleado_id, cliente)
                               VALUES ('sala',%s,%s,%s,%s)""",
                            (r["mesa_id"], r["comensales"], u["id"], r["nombre"]))
                pid = cur.lastrowid
        q("""UPDATE reservas SET estado='sentada', pedido_id=%s, resuelta_en=NOW()
             WHERE id=%s""", (pid, rid))
        await hub.emitir("mesas")

    elif accion in ("no_show", "anular"):
        if r["estado"] == "sentada":
            raise HTTPException(409, "Esa reserva ya está sentada")
        estado = "no_show" if accion == "no_show" else "anulada"
        q("UPDATE reservas SET estado=%s, resuelta_en=NOW() WHERE id=%s", (estado, rid))

    else:
        raise HTTPException(422, "Acción desconocida: confirmar, sentar, soltar, no_show o anular")

    await hub.emitir("reservas", reserva_id=rid)
    return reservas.completa(rid)




async def _vigilar_reservas() -> None:
    """Cada minuto mira si toca mandar algún pedido adelantado a cocina.

    Va en el servidor y no en una pantalla a propósito: el pedido de las nueve tiene que entrar
    en cocina aunque esa noche nadie haya abierto la agenda de reservas.
    """
    while True:
        try:
            cfg = reservas.config()
            empleado = _empleado_de_guardia()
            if empleado:
                for fila in reservas.pendientes_de_soltar(cfg):
                    await _soltar_reserva(fila["id"], empleado)
            # De paso, las mesas que ya se pueden cerrar: cuenta saldada y pasado el rato de
            # cortesía, o abandonadas hace horas. Una mesa con saldo pendiente NO se cierra sola.
            cfg_qr = mesaqr.config()
            for v in mesaqr.cerrables(cfg_qr):
                mesaqr.cerrar(v["id"])
                await hub.emitir("visitas", visita_id=v["id"])
        except asyncio.CancelledError:
            raise
        except Exception:
            pass          # un fallo aquí no puede tumbar el servicio; se reintenta al minuto
        await asyncio.sleep(60)
