"""Que ninguna ruta literal quede tapada por una parametrizada (mejora 20).

FastAPI prueba las rutas **en el orden en que se registran** y se queda con la primera que case. Así
que `/api/facturas/{fid}` registrada antes que `/api/facturas/cadena` deja «cadena» como número de
factura: 422 y la ruta buena inalcanzable.

Esto no es teoría: pasó al trocear `main.py`, por dejar un `include_router` al final de la lista en
vez de al principio. Ocho pruebas en rojo y un rato buscando por qué. Con esta prueba se habría visto
al instante y, sobre todo, **se verá la próxima vez que alguien reordene los `include_router`**, que
es un cambio que parece inofensivo y no lo es.
"""
import re

# Cuántas rutas tiene que ver `_rutas()` como mínimo. Es EL SUELO de este fichero, y hace más falta
# aquí que en ningún otro sitio: las dos pruebas de abajo son `assert not tapadas` y
# `assert not repetidas`, que aprueban con la lista vacía. Con `_rutas()` devolviendo nada —porque
# `app.routes` cambie de forma en una versión de FastAPI, o porque alguien toque el extractor— las
# dos se ponen verdes sin haber mirado una sola ruta, y entonces la prueba que este proyecto llama
# «más valiosa que el troceo entero» no vale nada y nadie se entera.
#
# El número, medido el 31/12/2026 por la noche: **183**, y las mismas antes y después del troceo
# (contadas con el mismo guion sobre un `git archive` de HEAD y sobre el árbol de trabajo). El
# mensaje de `e8d9c62` dice 184; esa cifra no se reproduce aquí y se deja dicho en vez de repetirla,
# porque lo que sostenía aquella comprobación —que la tabla de rutas no cambia al trocear— sí se
# reproduce exactamente. Con margen por abajo para un retoque normal.
_SUELO = 180


def _rutas():
    from app.main import app
    return [(getattr(r, "path", ""), sorted(getattr(r, "methods", []) or []))
            for r in app.routes if getattr(r, "path", None)]


def _patron_de(camino: str) -> re.Pattern:
    """El camino parametrizado, como expresión: `/api/facturas/{fid}` casa `/api/facturas/cadena`."""
    return re.compile("^" + re.sub(r"\{[^}]+\}", r"[^/]+", re.escape(camino)
                                   .replace(r"\{", "{").replace(r"\}", "}")) + "$")


def test_ninguna_ruta_literal_queda_tapada_por_una_parametrizada():
    rutas = _rutas()
    assert len(rutas) >= _SUELO, (f"solo se ven {len(rutas)} rutas: con `_rutas()` vacío esta "
                                  f"prueba aprueba sin mirar nada")
    tapadas = []
    for i, (camino, metodos) in enumerate(rutas):
        if "{" in camino:
            continue
        for antes, metodos_antes in rutas[:i]:
            if "{" not in antes:
                continue
            if _patron_de(antes).match(camino) and (set(metodos) & set(metodos_antes)):
                tapadas.append(f"{camino} {metodos} la tapa {antes} {metodos_antes}")
    assert not tapadas, ("rutas inalcanzables porque se registran después de una parametrizada "
                        "que las casa:\n  " + "\n  ".join(tapadas))


def test_la_ruta_que_se_tapo_de_verdad_sigue_viva(cliente, encargado):
    """La que lo provocó, por su nombre, para que no haya dudas de que esto se comprueba de verdad."""
    r = cliente.get("/api/facturas/cadena", headers=encargado)
    assert r.status_code == 200, r.text
    assert "ok" in r.json()


def test_no_hay_dos_rutas_con_el_mismo_camino_y_metodo():
    """Dos iguales no fallan al arrancar: gana la primera y la segunda es código muerto. Al trocear
    un fichero en nueve es justo el error que se puede colar sin enterarse."""
    rutas = _rutas()
    assert len(rutas) >= _SUELO, (f"solo se ven {len(rutas)} rutas: con `_rutas()` vacío esta "
                                  f"prueba aprueba sin mirar nada")
    vistas, repetidas = set(), []
    for camino, metodos in rutas:
        for m in metodos:
            if (camino, m) in vistas:
                repetidas.append(f"{m} {camino}")
            vistas.add((camino, m))
    assert not repetidas, f"rutas repetidas: {repetidas}"
