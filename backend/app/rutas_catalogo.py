"""Rutas: catalogo.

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
from . import migraciones          # la versión del esquema que enseña /api/salud (mejora 19)
from . import rutas_seguridad
from .db import conn, q, q1
from .simulacion import simulacion

from .modelos import *         # noqa: F401,F403
from .nucleo import alergenos_de, estaciones_validas, hub, sincronizar_alergenos

router = APIRouter()


@router.get("/api/salud")
def salud():
    """El `SELECT 1` de siempre, más la versión del esquema (mejora 19).

    Lo segundo entra aquí porque esto es lo que consulta `actualizar.sh` nada más reiniciar el
    servicio: si el despliegue ha dejado la base y el código en versiones distintas, se ve en la
    misma respuesta que ya se estaba mirando y no hay que entrar a preguntarlo por SSH. Sigue siendo
    barato: una consulta a una tabla de cuarenta filas y la huella de cuarenta ficheros pequeños.

    `ok` no se toca: sigue siendo «la base contesta». Un esquema atrasado no es un servicio caído
    —el bar cobra igual— y mezclarlo haría que `actualizar.sh` deshiciera despliegues buenos.
    """
    q1("SELECT 1 AS ok")
    return {"ok": True, "hora": datetime.now(), "esquema": migraciones.revision()}




@router.post("/api/login")
def login(d: Login, request: Request, user_agent: str | None = Header(None)):
    """Único sitio donde viajan el PIN o la contraseña. Devuelve el token de la sesión.

    Cada intento, bueno o malo, queda en `empleado_intentos` con su IP (ver `intentos.py`).
    """
    ip = request.client.host if request.client else None
    con_clave = bool(d.contrasena and d.empleado_id)
    if not con_clave and not d.pin:
        raise HTTPException(422, "Hace falta el PIN, o el número de empleado con su contraseña")
    via = "contrasena" if con_clave else "pin"
    # El freno (31_freno_acceso.sql) va ANTES de mirar el PIN o la contraseña: si fuera después,
    # acertar y fallar tardarían cosas distintas y el 429 solo saldría a veces.
    intentos.exigir_paso(ip, d.empleado_id if con_clave else None, via=via)
    try:
        s = (abrir_sesion(None, user_agent, d.empleado_id, d.contrasena) if con_clave
             else abrir_sesion(d.pin, user_agent))
    except HTTPException as e:
        if e.status_code == 401:
            intentos.apuntar(ip, via, False, d.empleado_id if con_clave else None, user_agent)
            intentos.apuntar_el_frenazo(ip, d.empleado_id if con_clave else None)
        raise
    # Un PIN bueno tampoco salta el bloqueo de ESA persona. Con el PIN no se sabe de quién es hasta
    # haberlo comprobado, así que se mira aquí; si está bloqueada, la sesión recién abierta se
    # cierra en el acto y el token no llega a salir del servidor.
    frenado = intentos.freno_de_empleado(s["id"])
    if frenado:
        cerrar_sesion(s["token"])
        # Y queda rastro, que es lo que faltaba: un PIN CORRECTO de alguien bloqueado no aparecía
        # en ninguna parte, ni en el registro de entradas ni en la auditoría, y es justo el suceso
        # que hay que poder ver —alguien sabe un PIN bueno mientras esa persona está bloqueada—.
        # Se apunta con su propia vía (`pin_frenado`) para que no cuente como un fallo más: si
        # contara, cada intento negado alargaría el bloqueo y no saldría nunca.
        intentos.apuntar(ip, "pin_frenado", False, s["id"], user_agent)
        auditoria.apuntar(None, auditoria.ACCESO_BLOQUEADO, "login",
                          antes="PIN correcto", despues="negado por bloqueo",
                          detalle=f"por empleado ({s['nombre']})", empleado_id=s["id"], ip=ip)
        raise intentos.cortado(frenado)
    intentos.apuntar(ip, via, True, s["id"], user_agent)
    return s




@router.get("/api/seguridad/intentos")
def ver_intentos(horas: int = 24, u: dict = Depends(exige("encargado"))):
    """Quién ha intentado entrar como personal, desde dónde y cuántas veces."""
    return intentos.resumen(horas)




@router.post("/api/logout")
def logout(u: dict = Depends(usuario)):
    cerrar_sesion(u["token"])
    return {"ok": True}




@router.get("/api/sesiones")
def sesiones_abiertas(u: dict = Depends(exige("encargado"))):
    return q("""SELECT s.token, s.creada_en, s.ultimo_uso, s.caduca_en, s.agente,
                       e.nombre, e.rol
                FROM sesiones s JOIN empleados e ON e.id=s.empleado_id
                WHERE s.caduca_en > NOW() ORDER BY s.ultimo_uso DESC""")




@router.delete("/api/sesiones/{token}")
def cerrar_otra_sesion(token: str, u: dict = Depends(exige("encargado"))):
    cerrar_sesion(token)
    return {"ok": True}




@router.get("/api/catalogo")
def catalogo(todo: bool = False, u: dict = Depends(usuario)):
    """La carta. Con todo=true incluye bajas y agotados (lo usa la app de carta)."""
    cats = q("SELECT * FROM categorias" + ("" if todo else " WHERE activa") + " ORDER BY orden, id")
    prods = q("SELECT * FROM productos" + ("" if todo else " WHERE activo") + " ORDER BY categoria_id, orden, id")
    marcados = {}
    for f in q("SELECT producto_id, alergeno FROM producto_alergenos"):
        marcados.setdefault(f["producto_id"], []).append(f["alergeno"])
    grupos = modificadores.de_productos([p["id"] for p in prods])
    for p in prods:
        p["alergenos_claves"] = marcados.get(p["id"], [])
        p["foto_url"] = p.get("foto") or f"/api/productos/{p['id']}/foto.svg"
        # Los grupos de modificadores viajan con la carta para que el TPV pueda preguntar sin una
        # petición por producto: con la cocina llena, cada ida y vuelta se nota en el dedo.
        p["modificadores"] = grupos.get(p["id"], [])
    for c in cats:
        c["productos"] = [p for p in prods if p["categoria_id"] == c["id"]]
    return cats


@router.post("/api/categorias", status_code=201)
async def crear_categoria(d: NuevaCategoria, u: dict = Depends(exige("encargado"))):
    with conn() as c, c.cursor() as cur:
        cur.execute("INSERT INTO categorias (nombre, color, orden) VALUES (%s,%s,%s)",
                    (d.nombre.strip(), d.color, d.orden))
        cid = cur.lastrowid
    await hub.emitir("carta")
    return q1("SELECT * FROM categorias WHERE id=%s", (cid,))




@router.patch("/api/categorias/{cid}")
async def editar_categoria(cid: int, d: CambioCategoria, u: dict = Depends(exige("encargado"))):
    if not q1("SELECT id FROM categorias WHERE id=%s", (cid,)):
        raise HTTPException(404, "Categoría no encontrada")
    campos = {k: v for k, v in d.model_dump().items() if v is not None}
    if campos:
        sets = ", ".join(f"{k}=%s" for k in campos)
        q(f"UPDATE categorias SET {sets} WHERE id=%s", (*campos.values(), cid))
    await hub.emitir("carta")
    return q1("SELECT * FROM categorias WHERE id=%s", (cid,))




@router.post("/api/productos", status_code=201)
async def crear_producto(d: NuevoProducto, u: dict = Depends(exige("encargado"))):
    if d.estacion not in estaciones_validas():
        raise HTTPException(422, "Estación desconocida")
    if not q1("SELECT id FROM categorias WHERE id=%s", (d.categoria_id,)):
        raise HTTPException(404, "Categoría no encontrada")
    with conn() as c, c.cursor() as cur:
        cur.execute("""INSERT INTO productos (categoria_id, nombre, precio_cent, estacion, alergenos, orden)
                       VALUES (%s,%s,%s,%s,%s,%s)""",
                    (d.categoria_id, d.nombre.strip(), d.precio_cent, d.estacion, d.alergenos, d.orden))
        pid = cur.lastrowid
    sincronizar_alergenos(pid, d.alergenos_claves)
    if d.inventario_id or d.foto:
        q("UPDATE productos SET inventario_id=%s, foto=%s WHERE id=%s",
          (d.inventario_id, d.foto, pid))
    await hub.emitir("carta")
    return {**q1("SELECT * FROM productos WHERE id=%s", (pid,)), "alergenos_claves": alergenos_de(pid)}




@router.patch("/api/productos/{prid}")
async def editar_producto(prid: int, d: CambioProducto, u: dict = Depends(exige("encargado"))):
    antes = q1("SELECT id, nombre, precio_cent FROM productos WHERE id=%s", (prid,))
    if not antes:
        raise HTTPException(404, "Producto no encontrado")
    if d.estacion and d.estacion not in estaciones_validas():
        raise HTTPException(422, "Estación desconocida")
    enviados = d.model_dump(exclude_unset=True)
    claves = enviados.pop("alergenos_claves", None)
    # alergenos es el unico campo que se puede vaciar: un null explicito lo borra.
    campos = {k: v for k, v in enviados.items() if v is not None or k == "alergenos"}
    if campos:
        sets = ", ".join(f"{k}=%s" for k in campos)
        q(f"UPDATE productos SET {sets} WHERE id=%s", (*campos.values(), prid))
    # Solo se audita el PRECIO, no cualquier retoque de la ficha: cambiar una foto o un alérgeno no
    # mueve dinero, y una auditoría llena de ruido es una auditoría que nadie mira.
    if campos.get("precio_cent") is not None and campos["precio_cent"] != antes["precio_cent"]:
        auditoria.apuntar(u, auditoria.PRECIO_CAMBIADO, "productos", prid,
                          antes=auditoria.euros(antes["precio_cent"]),
                          despues=auditoria.euros(campos["precio_cent"]),
                          detalle=antes["nombre"])
    sincronizar_alergenos(prid, claves)
    await hub.emitir("carta")
    return {**q1("SELECT * FROM productos WHERE id=%s", (prid,)),
            "alergenos_claves": alergenos_de(prid)}




@router.delete("/api/productos/{prid}")
async def quitar_producto(prid: int, u: dict = Depends(exige("encargado"))):
    """Baja lógica: los pedidos antiguos deben seguir enseñando qué se vendió."""
    pr = q1("SELECT id, nombre, activo FROM productos WHERE id=%s", (prid,))
    if not pr:
        raise HTTPException(404, "Producto no encontrado")
    q("UPDATE productos SET activo=0 WHERE id=%s", (prid,))
    auditoria.apuntar(u, auditoria.PRODUCTO_BAJA, "productos", prid,
                      antes="activo" if pr["activo"] else "ya estaba de baja", despues="baja",
                      detalle=pr["nombre"])
    await hub.emitir("carta")
    return {"ok": True}
