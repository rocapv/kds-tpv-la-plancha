"""Rutas de consulta de seguridad y de integridad fiscal.

Van en un módulo propio y no en `main.py` porque `main.py` son 3.751 líneas que están tocando
varias manos a la vez; y porque esto es, de hecho, el primer trozo de lo que la mejora 20 va a
acabar partiendo en routers por área.

Son **solo de lectura**. La cadena de huellas no tiene ruta para escribir ni para borrar: se sella
al emitir la factura (`facturacion.emitir`) y aquí solo se comprueba. Poner una puerta de escritura
sería poner justamente la puerta que la cadena existe para que no haya.

Cuidado con el orden: `/api/facturas/cadena` tiene que quedar registrada **antes** que la
`/api/facturas/{fid}` de `main.py`, o «cadena» se intentaría leer como número de factura. Por eso
el `include_router` va en `main.py` justo después de crear la aplicación, y no al final. Lo fija
`test_huella.py::test_la_ruta_de_la_cadena_no_tapa_la_de_una_factura`.
"""
from fastapi import APIRouter, Depends

from . import facturacion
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
