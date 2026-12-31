"""Rutas de consulta de seguridad y de integridad fiscal.

Van en un módulo propio y no en `main.py` porque `main.py` son 3.751 líneas que están tocando
varias manos a la vez; y porque esto es, de hecho, el primer trozo de lo que la mejora 20 va a
acabar partiendo en routers por área.

Son **solo de lectura**, las tres. Ni la cadena de huellas ni el registro de auditoría tienen ruta
para escribir ni para borrar: la cadena se sella al emitir la factura (`facturacion.emitir`) y la
auditoría la escribe cada operación en su sitio. Poner aquí una puerta de escritura sería poner la
puerta que estas dos cosas existen para que no haya.

Cuidado con el orden: `/api/facturas/cadena` tiene que quedar registrada **antes** que la
`/api/facturas/{fid}` de `main.py`, o «cadena» se intentaría leer como número de factura. Por eso
el `include_router` va en `main.py` justo después de crear la aplicación, y no al final. Lo fija
`test_huella.py::test_la_ruta_de_la_cadena_no_tapa_la_de_una_factura`.
"""
from fastapi import APIRouter, Depends

from . import auditoria, facturacion, intentos
from .auth import exige

router = APIRouter(prefix="/api", tags=["seguridad"])


@router.get("/facturas/cadena")
def verificar_cadena_de_facturas(u: dict = Depends(exige("encargado"))):
    """Comprueba la huella encadenada de toda la serie y señala la primera rotura.

    Esto NO manda nada a la AEAT: es la comprobación local de que ninguna factura emitida se ha
    reescrito ni ha desaparecido de la serie (RD 1007/2023). Lo lee gestión, que es quien responde
    de la serie fiscal.
    """
    return facturacion.verificar_cadena()


@router.get("/seguridad/auditoria")
def ver_auditoria(fecha: str | None = None, empleado_id: int | None = None,
                  accion: str | None = None, limite: int = 200,
                  u: dict = Depends(exige("encargado"))):
    """El registro de auditoría de un día, filtrable por empleado y por tipo de acción.

    Solo se lee. No hay —ni va a haber— ruta para borrar de aquí: la tabla lo impide con un
    disparador, para que nadie pueda quitar sus propias huellas ni desde el cliente de MariaDB.
    """
    return auditoria.consultar(fecha, empleado_id, accion, limite)


@router.get("/seguridad/freno")
def ver_freno(u: dict = Depends(exige("encargado"))):
    """Cómo está puesto el freno del acceso y a quién está frenando ahora mismo.

    Los umbrales son ajustes porque se calibran con datos (ver `31_freno_acceso.sql`), así que el
    encargado tiene que poder ver con qué números está trabajando sin abrir la base de datos.
    """
    return intentos.estado_del_freno()
