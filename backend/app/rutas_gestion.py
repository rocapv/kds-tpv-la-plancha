"""Rutas: gestion.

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
from . import rutas_seguridad
from .db import conn, q, q1
from .simulacion import simulacion

from .modelos import *         # noqa: F401,F403
from .nucleo import CAMPOS_EMPLEADO, ajustes_dict, empleado, hub

router = APIRouter()


@router.get("/api/informe")
def informe(fecha: str | None = None, u: dict = Depends(exige("encargado"))):
    dia = fecha or datetime.now().strftime("%Y-%m-%d")
    resumen = q1("""SELECT COUNT(*) AS tickets, COALESCE(SUM(importe_cent),0) AS total_cent
                    FROM pagos WHERE DATE(pagado_en)=%s""", (dia,))
    por_metodo = q("""SELECT metodo, COUNT(*) AS tickets, SUM(importe_cent) AS total_cent
                      FROM pagos WHERE DATE(pagado_en)=%s GROUP BY metodo""", (dia,))
    top = q("""SELECT pr.nombre, SUM(l.cantidad) AS unidades, SUM(l.cantidad*l.precio_cent) AS total_cent
               FROM lineas_pedido l JOIN productos pr ON pr.id=l.producto_id
               JOIN pedidos p ON p.id=l.pedido_id
               WHERE p.estado='cobrado' AND DATE(p.cerrado_en)=%s AND l.estado<>'anulada'
               GROUP BY pr.id ORDER BY unidades DESC LIMIT 10""", (dia,))
    por_hora = q("""SELECT HOUR(pagado_en) AS hora, SUM(importe_cent) AS total_cent
                    FROM pagos WHERE DATE(pagado_en)=%s GROUP BY hora ORDER BY hora""", (dia,))
    cocina = q("""SELECT estacion, COUNT(*) AS lineas,
                         ROUND(AVG(TIMESTAMPDIFF(SECOND, enviada_en, lista_en))) AS seg_medio
                  FROM lineas_pedido WHERE lista_en IS NOT NULL AND DATE(lista_en)=%s
                  GROUP BY estacion""", (dia,))
    # IVA incluido en precio (10 % hostelería): base = total / 1,10
    total = int(resumen["total_cent"])
    base = round(total / 1.10)
    return {"fecha": dia, "tickets": resumen["tickets"], "total_cent": total,
            "base_cent": base, "iva_cent": total - base,
            "ticket_medio_cent": round(total / resumen["tickets"]) if resumen["tickets"] else 0,
            "por_metodo": por_metodo, "top": top, "por_hora": por_hora, "cocina": cocina}


ROLES = ("camarero", "cocina", "encargado")



# Para el botón de «invéntame un nombre». Cantina de una estación minera: mezcla de todo.
NOMBRES_PILA = ["Ada", "Iker", "Nerea", "Hugo", "Yuki", "Omar", "Lucía", "Bram", "Noa", "Teo",
                "Amaia", "Rashid", "Sonia", "Dmitri", "Carme", "Iván", "Leire", "Nico"]


APELLIDOS = ["Vega", "Ortiz", "Kowalski", "Serra", "Ibáñez", "Nakamura", "Duarte", "Okonkwo",
             "Pardo", "Lindqvist", "Salinas", "Ferreiro", "Bauer", "Mendoza", "Roca"]




def pin_libre() -> str:
    usados = {f["pin"] for f in q("SELECT pin FROM empleados")}
    for _ in range(500):
        p = f"{secrets.randbelow(10000):04d}"
        if p not in usados:
            return p
    raise HTTPException(409, "No quedan PIN de cuatro cifras libres")




def contrasena_legible() -> str:
    """Contraseña generada que se pueda dictar por teléfono: dos palabras y dos cifras."""
    return (f"{secrets.choice(APELLIDOS).lower()}-{secrets.choice(NOMBRES_PILA).lower()}"
            f"-{secrets.randbelow(100):02d}")




@router.get("/api/escalafones")
def listar_escalafones(u: dict = Depends(usuario)):
    return q("SELECT * FROM escalafones ORDER BY nivel")




@router.get("/api/empleados/sugerencia")
def sugerir_datos(u: dict = Depends(exige("encargado"))):
    """Nombre, apellidos, PIN y contraseña propuestos: el alta de un empleado no debería
    obligar a inventarse nada."""
    return {"nombre": secrets.choice(NOMBRES_PILA),
            "apellidos": f"{secrets.choice(APELLIDOS)} {secrets.choice(APELLIDOS)}",
            "pin": pin_libre(), "contrasena": contrasena_legible()}




@router.get("/api/empleados")
def listar_empleados(todos: bool = False, u: dict = Depends(exige("encargado"))):
    return q(f"""SELECT {CAMPOS_EMPLEADO} FROM empleados e
                 LEFT JOIN escalafones es ON es.clave = e.escalafon
                 {'' if todos else 'WHERE e.activo'}
                 ORDER BY es.nivel, e.nombre""")




def exigir_mando_sobre(u: dict, escalafon: str | None, verbo: str):
    """Nadie reparte galones por encima del suyo. Recordatorio de la escala: **a menor número,
    más mando** (1 = administrador), así que «estar por encima» es tener un número MENOR."""
    if not escalafon:
        return
    destino = q1("SELECT nivel, nombre FROM escalafones WHERE clave=%s", (escalafon,))
    if not destino:
        raise HTTPException(422, "Ese escalafón no existe")
    nivel = int(destino["nivel"])
    if nivel <= 3 and u["nivel"] > 2:            # tocar gestión es cosa de gerencia
        raise HTTPException(403, f"{verbo} un {destino['nombre']} es cosa del gerente o del "
                                 f"administrador; tú eres {u['escalafon_nombre']}")
    if nivel <= u["nivel"] and u["nivel"] > 1:   # ni a tu mismo escalafón ni por encima
        raise HTTPException(403, f"No puedes {verbo.lower()} a alguien de tu mismo escalafón o "
                                 "por encima")




@router.post("/api/empleados", status_code=201)
def crear_empleado(d: NuevoEmpleado, u: dict = Depends(exige("encargado"))):
    if d.rol not in ROLES:
        raise HTTPException(422, "Rol no válido")
    exigir_mando_sobre(u, d.escalafon, "Crear")
    pin = d.pin or pin_libre()
    if q1("SELECT id FROM empleados WHERE pin=%s", (pin,)):
        raise HTTPException(409, "Ese PIN ya está en uso")
    clara = d.contrasena or contrasena_legible()
    with conn() as c, c.cursor() as cur:
        cur.execute("""INSERT INTO empleados (nombre, apellidos, rol, escalafon, pin, contrasena,
                                              activo, alta_en)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,CURDATE())""",
                    (d.nombre.strip(), (d.apellidos or "").strip() or None, d.rol, d.escalafon,
                     pin, cifrar_clave(clara), d.activo))
        eid = cur.lastrowid
    # La contraseña en claro se enseña UNA vez, al crearla: después ya solo se puede regenerar.
    return {**empleado(eid), "contrasena_en_claro": clara}




@router.patch("/api/empleados/{eid}")
def editar_empleado(eid: int, d: CambioEmpleado, u: dict = Depends(exige("encargado"))):
    actual = q1("SELECT id, nombre, rol, escalafon FROM empleados WHERE id=%s", (eid,))
    if not actual:
        raise HTTPException(404, "Empleado no encontrado")
    if d.rol and d.rol not in ROLES:
        raise HTTPException(422, "Rol no válido")
    if d.escalafon:
        exigir_mando_sobre(u, d.escalafon, "Ascender a")
        exigir_mando_sobre(u, actual["escalafon"], "Tocar a")
    if d.pin and q1("SELECT id FROM empleados WHERE pin=%s AND id<>%s", (d.pin, eid)):
        raise HTTPException(409, "Ese PIN ya está en uso")
    campos = {k: v for k, v in d.model_dump(exclude_unset=True).items() if v is not None}
    clara = campos.pop("contrasena", None)
    if clara:
        campos["contrasena"] = cifrar_clave(clara)
    if campos:
        q(f"UPDATE empleados SET {', '.join(f'{k}=%s' for k in campos)} WHERE id=%s",
          (*campos.values(), eid))
    # Quién manda es lo que se audita: el rol decide a qué pantallas entra y el escalafón, si toca
    # la gestión. Un cambio de nombre o de PIN no reparte permisos y no ensucia el registro.
    cambios = [(c, actual[c], campos[c]) for c in ("rol", "escalafon")
               if campos.get(c) is not None and campos[c] != actual[c]]
    if cambios:
        auditoria.apuntar(u, auditoria.ROL_CAMBIADO, "empleados", eid,
                          antes=", ".join(f"{c}={v}" for c, v, _ in cambios),
                          despues=", ".join(f"{c}={n}" for c, _, n in cambios),
                          detalle=actual["nombre"])
    return empleado(eid)




@router.post("/api/empleados/{eid}/contrasena")
def regenerar_contrasena(eid: int, u: dict = Depends(exige("encargado"))):
    """Devuelve una contraseña nueva en claro una sola vez; en la base solo queda el resumen."""
    actual = q1("SELECT id, escalafon FROM empleados WHERE id=%s", (eid,))
    if not actual:
        raise HTTPException(404, "Empleado no encontrado")
    exigir_mando_sobre(u, actual["escalafon"], "Cambiar la contraseña de")
    clara = contrasena_legible()
    q("UPDATE empleados SET contrasena=%s WHERE id=%s", (cifrar_clave(clara), eid))
    # Se excluyó al principio metiéndolo en el saco de «un cambio de nombre o de PIN no reparte
    # permisos». Era un error: regenerar la contraseña de otro es poder entrar como él, y además
    # la nueva se enseña una vez a quien pulsa el botón. La contraseña NO se apunta, claro.
    auditoria.apuntar(u, auditoria.CONTRASENA_REGENERADA, "empleados", eid,
                      antes="contraseña anterior", despues="contraseña nueva",
                      detalle=q1("SELECT nombre FROM empleados WHERE id=%s", (eid,))["nombre"])
    return {"id": eid, "contrasena_en_claro": clara}




@router.get("/api/nomina")
def nomina(u: dict = Depends(exige_nivel(2, "La nómina"))):
    """Lo que cobra cada escalafón sobre el sueldo del junior. El junior es el primer año:
    el 5 % del empleado base se ve aquí, no en un papel aparte."""
    base = int(ajustes_dict().get("sueldo_junior_cent", "120000"))
    filas = q("""SELECT es.clave, es.nombre, es.nivel, es.plus_pct, COUNT(e.id) AS personas
                 FROM escalafones es LEFT JOIN empleados e ON e.escalafon=es.clave AND e.activo
                 GROUP BY es.clave, es.nombre, es.nivel, es.plus_pct ORDER BY es.nivel""")
    for f in filas:
        f["sueldo_cent"] = round(base * (1 + float(f["plus_pct"]) / 100))
    return {"sueldo_junior_cent": base, "escalafones": filas}




@router.delete("/api/empleados/{eid}")
def baja_empleado(eid: int, u: dict = Depends(exige("encargado"))):
    """No se borra: se da de baja. Sus pedidos históricos deben seguir teniendo autor."""
    e = q1("SELECT id, nombre, rol, escalafon, activo FROM empleados WHERE id=%s", (eid,))
    if not e:
        raise HTTPException(404, "Empleado no encontrado")
    exigir_mando_sobre(u, e["escalafon"], "Dar de baja a")
    quedan = q1("""SELECT COUNT(*) n FROM empleados e JOIN escalafones es ON es.clave=e.escalafon
                   WHERE e.activo AND es.gestion AND e.id<>%s""", (eid,))["n"]
    if quedan == 0:
        raise HTTPException(409, "Debe quedar al menos una persona de gestión activa")
    q("UPDATE empleados SET activo=0 WHERE id=%s", (eid,))
    auditoria.apuntar(u, auditoria.EMPLEADO_BAJA, "empleados", eid,
                      antes="activo" if e["activo"] else "ya estaba de baja", despues="baja",
                      detalle=f"{e['nombre']} ({e['rol']}, {e['escalafon']})")
    return {"ok": True}




@router.get("/api/ajustes")
def ver_ajustes(u: dict = Depends(usuario)):
    return ajustes_dict()




@router.put("/api/ajustes/{clave}")
def poner_ajuste(clave: str, d: Ajuste, u: dict = Depends(exige("encargado"))):
    antes = q1("SELECT valor FROM ajustes WHERE clave=%s", (clave,))
    if not antes:
        raise HTTPException(404, "Ajuste desconocido")
    q("UPDATE ajustes SET valor=%s WHERE clave=%s", (d.valor, clave))
    # Este es el apunte que más falta hacía y el que faltaba. En `ajustes` viven los umbrales del
    # freno del acceso, el NIF del emisor —que entra en la huella de las facturas— y el tipo de
    # IVA: sin esta línea se podía apagar el freno o cambiar el NIF sin dejar un renglón, que es
    # justo lo primero que haría quien quisiera trabajar sin que se notara.
    if antes["valor"] != d.valor:
        auditoria.apuntar(u, auditoria.AJUSTE_CAMBIADO, "ajustes", None,
                          antes=antes["valor"], despues=d.valor, detalle=clave)
    return {clave: d.valor}




GRAVEDADES = ("leve", "grave", "muy_grave")




@router.get("/api/alergenos")
def listar_alergenos(u: dict = Depends(usuario)):
    """El catálogo entero, con su protocolo. Lo puede leer cualquiera con sesión: el camarero
    que tiene delante a alguien con una reacción no está para pedir permisos."""
    return q("SELECT * FROM alergenos ORDER BY orden, nombre")




@router.get("/api/protocolo")
def protocolo(u: dict = Depends(usuario)):
    return {"general": ajustes_dict().get("protocolo_general", ""),
            "alergenos": q("SELECT * FROM alergenos ORDER BY orden, nombre")}




@router.post("/api/alergenos", status_code=201)
async def crear_alergeno(d: NuevoAlergeno, u: dict = Depends(exige("encargado"))):
    if d.gravedad not in GRAVEDADES:
        raise HTTPException(422, "Gravedad no válida")
    if q1("SELECT clave FROM alergenos WHERE clave=%s", (d.clave,)):
        raise HTTPException(409, "Ya existe ese alérgeno")
    q("""INSERT INTO alergenos (clave, nombre, icono, gravedad, presente_en, protocolo, orden)
         VALUES (%s,%s,%s,%s,%s,%s,%s)""",
      (d.clave, d.nombre.strip(), d.icono, d.gravedad, d.presente_en, d.protocolo, d.orden))
    await hub.emitir("carta")
    return q1("SELECT * FROM alergenos WHERE clave=%s", (d.clave,))




@router.patch("/api/alergenos/{clave}")
async def editar_alergeno(clave: str, d: CambioAlergeno, u: dict = Depends(exige("encargado"))):
    if not q1("SELECT clave FROM alergenos WHERE clave=%s", (clave,)):
        raise HTTPException(404, "Alérgeno no encontrado")
    if d.gravedad and d.gravedad not in GRAVEDADES:
        raise HTTPException(422, "Gravedad no válida")
    campos = {k: v for k, v in d.model_dump(exclude_unset=True).items() if v is not None}
    if campos:
        q(f"UPDATE alergenos SET {', '.join(f'{k}=%s' for k in campos)} WHERE clave=%s",
          (*campos.values(), clave))
    await hub.emitir("carta")
    return q1("SELECT * FROM alergenos WHERE clave=%s", (clave,))




@router.get("/api/almacen")
def almacen_listado(u: dict = Depends(exige("encargado"))):
    """Los artículos con su saldo, su mínimo y para cuántos platos da cada uno."""
    filas = almacen.listado()
    for f in filas:
        f["cuadra"] = almacen.saldo_cuadra(f["id"])["cuadra"]
    return {"articulos": filas,
            "descuento_activo": almacen.ajuste_si("inventario_descontar"),
            "agota_carta": almacen.ajuste_si("inventario_agota_carta")}




@router.get("/api/almacen/{aid}/movimientos")
def almacen_movimientos(aid: int, limite: int = 50, u: dict = Depends(exige("encargado"))):
    """La historia de un artículo: de dónde salió cada kilo que entró y cada uno que salió."""
    art = q1("SELECT * FROM inventario WHERE id=%s", (aid,))
    if not art:
        raise HTTPException(404, "Ese artículo no existe")
    movs = q("""SELECT m.*, e.nombre AS quien, a.proveedor, a.numero AS documento
                FROM movimientos_inventario m
                JOIN empleados e ON e.id = m.empleado_id
                LEFT JOIN albaranes a ON a.id = m.albaran_id
                WHERE m.inventario_id=%s ORDER BY m.id DESC LIMIT %s""",
             (aid, max(1, min(limite, 500))))
    return {"articulo": art, "movimientos": movs, **almacen.saldo_cuadra(aid)}




@router.post("/api/almacen/entrada", status_code=201)
async def almacen_entrada(d: EntradaAlmacen, u: dict = Depends(exige("encargado"))):
    """Entra género: un albarán de proveedor con sus líneas. Es la mitad que faltaba.

    Sin entradas no hay inventario que valga: el saldo solo baja y al tercer día todo está
    agotado. Si el albarán trae un coste distinto, se actualiza el del artículo (el escandallo
    y los precios sugeridos se calculan con él).
    """
    for l in d.lineas:
        if not q1("SELECT id FROM inventario WHERE id=%s AND activo", (l.inventario_id,)):
            raise HTTPException(422, f"El artículo {l.inventario_id} no existe")
    with conn() as c, c.cursor() as cur:
        # `numero` y `creado_por` son los nombres que ya tenía la tabla (nació para los
        # albaranes leídos de una foto); un albarán tecleado a mano es el mismo documento.
        cur.execute("""INSERT INTO albaranes (proveedor, numero, fecha, creado_por, estado,
                                              aplicado_por, aplicado_en)
                       VALUES (%s,%s,CURDATE(),%s,'aplicado',%s,NOW())""",
                    (d.proveedor, d.documento, u["id"], u["id"]))
        albaran_id = cur.lastrowid
        for l in d.lineas:
            almacen.apuntar(cur, l.inventario_id, l.cantidad, "albaran", u["id"],
                            f"Albarán de {d.proveedor}", albaran_id)
            if l.coste_cent is not None:
                cur.execute("UPDATE inventario SET coste_cent=%s WHERE id=%s",
                            (l.coste_cent, l.inventario_id))
    cambios = almacen.revisar_carta()
    if cambios["repuestos"] or cambios["agotados"]:
        await hub.emitir("carta")
    return {"albaran_id": albaran_id, "lineas": len(d.lineas), **cambios}




@router.post("/api/almacen/{aid}/ajuste", status_code=201)
async def almacen_ajuste(aid: int, d: AjusteAlmacen, u: dict = Depends(exige("encargado"))):
    """Merma, recuento o corrección. Todo queda apuntado con su motivo y su nota."""
    if d.motivo not in ("merma", "ajuste", "recuento"):
        raise HTTPException(422, "Motivo no válido")
    art = q1("SELECT * FROM inventario WHERE id=%s AND activo", (aid,))
    if not art:
        raise HTTPException(404, "Ese artículo no existe")
    cantidad = d.cantidad
    if d.motivo == "recuento":
        # En un recuento se dice lo que HAY, no lo que cambia: el apunte es la diferencia.
        cantidad = float(d.cantidad) - float(art["stock"])
    if cantidad == 0:
        return {"ok": True, "sin_cambios": True, "stock": art["stock"]}
    with conn() as c, c.cursor() as cur:
        almacen.apuntar(cur, aid, cantidad, d.motivo, u["id"], d.nota)
    cambios = almacen.revisar_carta()
    if cambios["repuestos"] or cambios["agotados"]:
        await hub.emitir("carta")
    return {"ok": True, "movido": cantidad,
            "stock": q1("SELECT stock FROM inventario WHERE id=%s", (aid,))["stock"], **cambios}




@router.get("/api/productos/{prid}/receta")
def ver_receta(prid: int, u: dict = Depends(exige("encargado"))):
    """Qué gasta este plato y para cuántas unidades da el almacén."""
    if not q1("SELECT id FROM productos WHERE id=%s", (prid,)):
        raise HTTPException(404, "Producto no encontrado")
    return {"lineas": almacen.receta(prid), "posibles": almacen.unidades_posibles(prid)}




@router.put("/api/productos/{prid}/receta")
async def poner_receta(prid: int, d: Receta, u: dict = Depends(exige("encargado"))):
    """Se guarda la receta entera de una vez: lo que no viene, se quita."""
    if not q1("SELECT id FROM productos WHERE id=%s", (prid,)):
        raise HTTPException(404, "Producto no encontrado")
    for l in d.lineas:
        if not q1("SELECT id FROM inventario WHERE id=%s AND activo", (l.inventario_id,)):
            raise HTTPException(422, f"El artículo {l.inventario_id} no existe")
    with conn() as c, c.cursor() as cur:
        cur.execute("DELETE FROM producto_receta WHERE producto_id=%s", (prid,))
        for l in d.lineas:
            cur.execute("""INSERT INTO producto_receta (producto_id, inventario_id, cantidad)
                           VALUES (%s,%s,%s)""", (prid, l.inventario_id, l.cantidad))
    cambios = almacen.revisar_carta()
    await hub.emitir("carta")
    return {"lineas": len(d.lineas), "posibles": almacen.unidades_posibles(prid), **cambios}




@router.get("/api/inventario")
def buscar_inventario(buscar: str | None = None, u: dict = Depends(usuario)):
    """Búsqueda para el autocompletado de la carta. Desde tres caracteres, que es cuando la
    consulta empieza a decir algo; con menos se devuelve el principio del catálogo."""
    if buscar and len(buscar.strip()) >= 3:
        patron = f"%{buscar.strip()}%"
        return q("""SELECT * FROM inventario WHERE activo AND (nombre LIKE %s OR sku LIKE %s)
                    ORDER BY nombre LIMIT 25""", (patron, patron))
    return q("SELECT * FROM inventario WHERE activo ORDER BY nombre LIMIT 25")




def precio_sugerido(coste_cent: int) -> int:
    """Precio de carta a partir del coste: x3,2 (escandallo de barra) y redondeo a los 95
    céntimos de siempre, que es como se ponen los precios en una carta de verdad."""
    bruto = max(150, int(coste_cent * 3.2))
    return ((bruto + 99) // 100) * 100 - 5




@router.post("/api/carta/precios")
async def generar_precios(todos: bool = False, u: dict = Depends(exige("encargado"))):
    """Pone precio a la carta de un golpe. Por defecto solo a lo que está a cero; con
    `todos=true` recalcula la carta entera desde el coste del inventario."""
    filas = q("""SELECT p.id, p.precio_cent, i.coste_cent
                 FROM productos p LEFT JOIN inventario i ON i.id = p.inventario_id
                 WHERE p.activo""" + ("" if todos else " AND p.precio_cent = 0"))
    tocados = 0
    for f in filas:
        coste = f["coste_cent"] or 0
        nuevo = precio_sugerido(coste) if coste else max(295, f["precio_cent"] or 295)
        if nuevo != f["precio_cent"]:
            q("UPDATE productos SET precio_cent=%s WHERE id=%s", (nuevo, f["id"]))
            # Un apunte por producto, no uno por tacada: lo que hay que poder contestar meses
            # después es «¿cuánto valía ESTE plato el día 14?», y un «cambiados: 21» no lo contesta.
            auditoria.apuntar(u, auditoria.PRECIO_CAMBIADO, "productos", f["id"],
                              antes=auditoria.euros(f["precio_cent"]),
                              despues=auditoria.euros(nuevo),
                              detalle="recálculo de la carta desde el coste")
            tocados += 1
    await hub.emitir("carta")
    return {"revisados": len(filas), "cambiados": tocados}




# Colores estables por nombre: el mismo plato sale siempre con la misma pinta.
def _tono(semilla: int, base: int) -> str:
    return f"hsl({(semilla * 47 + base) % 360} 65% 55%)"




@router.get("/api/productos/{prid}/foto.svg")
def foto_producto(prid: int):
    """Foto generada: si nadie ha subido una, el sistema dibuja el plato. Es comida de una
    cantina minera, así que un cuenco con formas raras es más honrado que una foto de stock."""
    pr = q1("SELECT id, nombre FROM productos WHERE id=%s", (prid,))
    if not pr:
        raise HTTPException(404, "Producto no encontrado")
    semilla = sum(ord(c) for c in pr["nombre"])
    trozos = []
    for i in range(3 + semilla % 4):
        cx = 60 + (semilla * (i + 3) % 80)
        cy = 95 + (semilla * (i + 7) % 35)
        r = 12 + (semilla * (i + 2) % 16)
        trozos.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{_tono(semilla, i * 60)}" '
                      f'opacity="0.9"/>')
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 160" width="200" height="160">
  <rect width="200" height="160" fill="#1e2127"/>
  <ellipse cx="100" cy="115" rx="86" ry="34" fill="#2b2f36"/>
  <ellipse cx="100" cy="110" rx="74" ry="27" fill="{_tono(semilla, 200)}" opacity="0.25"/>
  {''.join(trozos)}
  <path d="M30 60 Q100 20 170 60" stroke="{_tono(semilla, 120)}" stroke-width="5" fill="none"
        opacity="0.6"/>
  <text x="100" y="150" text-anchor="middle" font-family="sans-serif" font-size="12"
        fill="#9aa3b2">{esc_xml(pr['nombre'])}</text>
</svg>"""
    return Response(content=svg, media_type="image/svg+xml",
                    headers={"Cache-Control": "public, max-age=3600"})




def esc_xml(t: str) -> str:
    return (t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))[:28]


@router.get("/api/simulacion")
def ver_simulacion(u: dict = Depends(usuario)):
    return simulacion.resumen()




@router.post("/api/simulacion/{accion}")
async def mandar_simulacion(accion: str, ritmo: float | None = None,
                            u: dict = Depends(exige("encargado"))):
    """play arranca o reanuda, pause congela, reset para y borra lo que la simulación creó."""
    if accion == "play":
        return await simulacion.play(ritmo)
    if accion == "pause":
        return await simulacion.pause()
    if accion == "reset":
        return await simulacion.reset()
    raise HTTPException(422, "Acción desconocida: play, pause o reset")
