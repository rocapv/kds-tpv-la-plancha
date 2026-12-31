"""Registro de auditoría: qué se tocó, quién y desde dónde (30_auditoria.sql).

El registro de entradas (`intentos.py`) dice quién abrió sesión; esto dice qué hizo después. Se
apunta lo que quita dinero de la cuenta o cambia quién manda:

  · anular una línea o un pedido entero,
  · deshacer un cobro o borrar un movimiento del cajón,
  · cambiar un precio de la carta,
  · emparejar o revocar una pantalla de cocina,
  · abrir el cajón sin que haya un cobro detrás,
  · cambiar el rol, el escalafón o el puesto de alguien, o regenerarle la contraseña,
  · cambiar un ajuste del local,
  · dar de baja un producto o un empleado,
  · y, desde la mejora 4, los frenos y bloqueos del acceso.

**Quién** sale de la sesión, nunca del cuerpo de la petición: `apuntar()` recibe el `u` que
devuelve `auth.usuario()`, con su empleado y su IP ya dentro.

**El apunte no es atómico, y conviene decirlo sin adornos.** `db.q()` abre su propia conexión y
confirma al salir, así que cuando se llama a `apuntar()` la operación ya está confirmada: si el
INSERT del apunte fallara, el dato se habría ido sin dejar renglón. No se envuelve en un `try` que
se trague el error —así, al menos, la petición termina en 500 y alguien se entera—, pero eso no es
lo mismo que atomicidad y no hay que venderlo como tal.

Hacerlo atómico de verdad significa pasar la operación y su apunte por una misma `conn()`, y eso
es reescribir los nueve sitios que hoy usan `q()` suelto; está apuntado en `docs/PENDIENTES.md`.
Mientras tanto, la ventana es esta: una caída de MariaDB justo entre el UPDATE y el INSERT. Es
estrecha, pero existe.
"""
from datetime import datetime

from fastapi import HTTPException

from .db import q, q1

# Los verbos. Son valores que se filtran y se pintan en pantalla, así que viven en un sitio y no
# repartidos por `main.py` como cadenas sueltas.
LINEA_ANULADA = "linea_anulada"
PEDIDO_ANULADO = "pedido_anulado"
PAGO_ANULADO = "pago_anulado"
MOVIMIENTO_BORRADO = "movimiento_borrado"
PRECIO_CAMBIADO = "precio_cambiado"
ROL_CAMBIADO = "rol_cambiado"
PRODUCTO_BAJA = "producto_baja"
EMPLEADO_BAJA = "empleado_baja"
AJUSTE_CAMBIADO = "ajuste_cambiado"
PUESTO_CAMBIADO = "puesto_cambiado"
CONTRASENA_REGENERADA = "contrasena_regenerada"
PANTALLA_EMPAREJADA = "pantalla_emparejada"
PANTALLA_REVOCADA = "pantalla_revocada"
CAJON_ABIERTO = "cajon_abierto"
CAJON_FALLIDO = "cajon_fallido"
ACCESO_FRENADO = "acceso_frenado"
ACCESO_BLOQUEADO = "acceso_bloqueado"

# Lo que entiende la pantalla. El castellano va aquí y no en el JavaScript para que el filtro y la
# lista hablen del mismo catálogo.
NOMBRES = {
    LINEA_ANULADA: "Línea anulada",
    PEDIDO_ANULADO: "Pedido anulado",
    PAGO_ANULADO: "Cobro deshecho",
    MOVIMIENTO_BORRADO: "Movimiento de caja borrado",
    PRECIO_CAMBIADO: "Precio cambiado",
    ROL_CAMBIADO: "Rol o escalafón cambiado",
    PRODUCTO_BAJA: "Producto dado de baja",
    EMPLEADO_BAJA: "Empleado dado de baja",
    AJUSTE_CAMBIADO: "Ajuste del local cambiado",
    PUESTO_CAMBIADO: "Puesto cambiado",
    CONTRASENA_REGENERADA: "Contraseña regenerada",
    PANTALLA_EMPAREJADA: "Pantalla de cocina emparejada",
    PANTALLA_REVOCADA: "Pantalla de cocina revocada",
    CAJON_ABIERTO: "Cajón abierto sin cobro",
    CAJON_FALLIDO: "El cajón no se abrió",
    ACCESO_FRENADO: "Entrada frenada por fallos",
    ACCESO_BLOQUEADO: "Entrada bloqueada",
}

_TOPE_TEXTO = 255


def _corto(valor) -> str | None:
    if valor is None:
        return None
    return str(valor)[:_TOPE_TEXTO]


def apuntar(u: dict | None, accion: str, objeto: str, objeto_id: int | None = None, *,
            antes=None, despues=None, detalle: str | None = None,
            empleado_id: int | None = None, ip: str | None = None) -> None:
    """Deja el apunte. `u` es la sesión; `empleado_id`/`ip` solo se pasan cuando no hay sesión.

    El caso sin sesión es el de la mejora 4: un bloqueo de acceso ocurre justamente porque nadie ha
    conseguido entrar, así que el empleado es «el número que se dijo» y la IP la de la petición.
    """
    q("""INSERT INTO auditoria (empleado_id, accion, objeto, objeto_id, antes, despues, detalle, ip)
         VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
      (u["id"] if u else empleado_id, accion, objeto, objeto_id,
       _corto(antes), _corto(despues), _corto(detalle),
       (u.get("ip") if u else ip)))


def euros(cent: int | None) -> str:
    """Importes como los lee una persona: «12,50 €». La auditoría la mira el encargado, no un
    programa, y «1250» no se entiende de un vistazo en una lista de cincuenta filas."""
    if cent is None:
        return "—"
    signo = "−" if cent < 0 else ""
    cent = abs(int(cent))
    return f"{signo}{cent // 100},{cent % 100:02d} €"


def consultar(fecha: str | None = None, empleado_id: int | None = None,
              accion: str | None = None, limite: int = 200) -> dict:
    """Lo que ve el encargado, filtrando por día, por empleado y por tipo de acción.

    Sin fecha se enseña **hoy**, que es lo que se mira el 99 % de las veces; para ver más atrás se
    pide el día. El tope existe porque un turno de viernes puede dejar cientos de apuntes y la
    pantalla no es un volcado.
    """
    limite = max(1, min(int(limite), 1000))
    dia = fecha or datetime.now().strftime("%Y-%m-%d")
    # La fecha se valida aquí y no se deja llegar a la base: viene de la barra de direcciones, y
    # una cadena cualquiera dentro de un `DATE(...)=` no es un fallo de seguridad (va como
    # parámetro) pero sí una consulta que no devuelve nada sin decir por qué.
    try:
        dia = datetime.strptime(dia, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise HTTPException(422, "La fecha se escribe como aaaa-mm-dd")
    # Un rango en vez de `DATE(a.cuando)=%s`: envolver la columna en una función impide a MariaDB
    # usar `ix_cuando`, así que con un año de apuntes la consulta pasaba a leerse la tabla entera.
    donde = ["a.cuando >= %s AND a.cuando < %s + INTERVAL 1 DAY"]
    args = [dia, dia]
    if empleado_id:
        donde.append("a.empleado_id=%s")
        args.append(int(empleado_id))
    if accion:
        donde.append("a.accion=%s")
        args.append(accion)
    # `filtro` se monta solo con trozos escritos aquí arriba; todo lo que viene de fuera viaja
    # como parámetro, el tope incluido.
    filtro = " AND ".join(donde)
    entradas = q(f"""SELECT a.*, e.nombre, e.apellidos FROM auditoria a
                     LEFT JOIN empleados e ON e.id=a.empleado_id
                     WHERE {filtro} ORDER BY a.id DESC LIMIT %s""", [*args, limite])
    for f in entradas:
        f["accion_nombre"] = NOMBRES.get(f["accion"], f["accion"])
    resumen = q(f"""SELECT a.accion, COUNT(*) AS veces FROM auditoria a
                    WHERE {filtro} GROUP BY a.accion ORDER BY veces DESC""", args)
    for f in resumen:
        f["accion_nombre"] = NOMBRES.get(f["accion"], f["accion"])
    total = q1(f"SELECT COUNT(*) AS n FROM auditoria a WHERE {filtro}", args)["n"]
    return {"fecha": dia, "empleado_id": empleado_id, "accion": accion,
            "total": int(total), "mostradas": len(entradas), "limite": limite,
            "por_accion": resumen, "acciones": NOMBRES, "entradas": entradas}
