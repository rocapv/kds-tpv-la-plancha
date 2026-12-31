"""Catálogo de idiomas y selector ES/VA (mejora 10).

Lo que una suite puede comprobar de verdad sobre una traducción no es si está bien escrita —eso lo
dice quien habla el idioma—, sino que **el catálogo no se quede atrás**, que es el fallo típico y
el que nadie ve: se añade un botón, nadie toca `va.json`, y medio TPV aparece en castellano sin que
salte ningún error. Eso es lo que miden estas pruebas, en los dos sentidos:

  · que a `va.json` no le falte ninguna cadena de la lista canónica,
  · y que no le sobre ninguna que ya no aparezca en ninguna pantalla (clave muerta).

Más lo que pedía el encargo: catálogo por idioma, selector que recuerda la elección, y las
pantallas `tpv`, `kds` y `carta` traducidas; el resto **enganchado** aunque siga en castellano.
"""
import io
import json
import re
from pathlib import Path

import pytest

FRONT = Path(__file__).resolve().parent.parent.parent / "frontend"
IDIOMAS = ("es", "va")


def _catalogo(codigo):
    return json.loads(io.open(FRONT / "i18n" / f"{codigo}.json", encoding="utf-8").read())


def _cadenas(catalogo):
    """Las cadenas de verdad: las claves que empiezan por `_` son datos del propio fichero."""
    return {k: v for k, v in catalogo.items() if not k.startswith("_")}


def _sin_scripts(html: str) -> str:
    return re.sub(r"<script.*?</script>", "", html, flags=re.S)


# ─────────────── Los ficheros ───────────────
def test_hay_un_fichero_por_idioma_y_es_json_valido():
    for codigo in IDIOMAS:
        f = FRONT / "i18n" / f"{codigo}.json"
        assert f.is_file(), f"falta {f}"
        c = _catalogo(codigo)
        assert c["_codigo"] == codigo
        assert _cadenas(c), "el catálogo está vacío"


def test_el_valenciano_tiene_todas_las_cadenas_de_la_lista_canonica():
    """`es.json` es la lista canónica: cada cadena se traduce a sí misma y sirve justo para esto."""
    es, va = _cadenas(_catalogo("es")), _cadenas(_catalogo("va"))
    faltan = sorted(set(es) - set(va))
    assert not faltan, f"sin traducir al valenciano: {faltan}"
    sobran = sorted(set(va) - set(es))
    assert not sobran, f"en va.json y no en la lista canónica: {sobran}"


def test_en_castellano_cada_cadena_se_traduce_a_si_misma():
    """Si no, el castellano dejaría de ser el original y habría dos sitios donde cambiar un texto."""
    for clave, valor in _cadenas(_catalogo("es")).items():
        assert clave == valor, f"«{clave}» no se traduce a sí misma: «{valor}»"


def test_ninguna_traduccion_esta_vacia_ni_sin_traducir():
    va = _cadenas(_catalogo("va"))
    vacias = [k for k, v in va.items() if not str(v).strip()]
    assert not vacias, f"traducciones vacías: {vacias}"
    # Que algunas coincidan es normal («Total», «Bizum», «KDS»), pero si coincidieran casi todas es
    # que el fichero es una copia y no una traducción.
    iguales = [k for k, v in va.items() if k == v]
    assert len(iguales) < len(va) * 0.4, \
        f"{len(iguales)} de {len(va)} cadenas iguales al castellano: ¿está traducido de verdad?"


def test_no_hay_claves_muertas():
    """Una cadena que ya no aparece en ninguna pantalla es trabajo de traducción tirado, y además
    esconde las que sí importan."""
    todo = "\n".join(io.open(f, encoding="utf-8").read()
                     for f in list(FRONT.glob("*.html")) + list(FRONT.glob("js/*.js")))
    muertas = [k for k in _cadenas(_catalogo("es")) if k not in todo]
    assert not muertas, f"claves que ya no aparecen en ninguna pantalla: {muertas}"


# ─────────────── Lo que pedía el encargo ───────────────
@pytest.mark.parametrize("pantalla, imprescindibles", [
    ("tpv", ["Mesas", "Para llevar", "Enviar a cocina", "Cobrar", "Comensales", "Total",
             "Efectivo", "Tarjeta", "Cancelar", "Añadir"]),
    ("kds", ["KDS", "Activar sonido", "Deshacer lo último (Ctrl+Z)"]),
    ("carta", ["Nuevo producto", "Nueva categoría", "Guardar", "Editar", "Precio", "Nombre",
               "Grupo nuevo", "Este producto no tiene variantes."]),
])
def test_las_tres_pantallas_del_encargo_estan_traducidas(pantalla, imprescindibles):
    va = _cadenas(_catalogo("va"))
    html = _sin_scripts(io.open(FRONT / f"{pantalla}.html", encoding="utf-8").read())
    for cadena in imprescindibles:
        assert cadena in va, f"«{cadena}» no está en el catálogo valenciano"
        assert va[cadena], f"«{cadena}» está vacía"
        # Y que la cadena siga existiendo en esa pantalla, no vaya a ser que se traduzca lo que ya
        # no se usa mientras lo nuevo se queda fuera.
        # Y que la cadena siga existiendo en esa pantalla, mirando también su JavaScript: unas
        # pantallas lo tienen en `js/<nombre>.js` y otras dentro del propio HTML (`carta.html`).
        suelto = FRONT / "js" / f"{pantalla}.js"
        en_el_js = io.open(suelto, encoding="utf-8").read() if suelto.is_file() else ""
        completo = io.open(FRONT / f"{pantalla}.html", encoding="utf-8").read()
        assert cadena in html or cadena in en_el_js or cadena in completo, \
            f"«{cadena}» ya no aparece en la pantalla {pantalla}"


def test_todas_las_pantallas_quedan_enganchadas_al_catalogo():
    """«El resto queda enganchado al catálogo aunque siga en castellano», que era el encargo: en
    cuanto una cadena entra en `va.json` aparece traducida sin tocar más código."""
    sueltas = []
    for f in sorted(FRONT.glob("*.html")):
        texto = io.open(f, encoding="utf-8").read()
        if "comun.js" in texto and "i18n.js" not in texto:
            sueltas.append(f.name)
    assert not sueltas, f"pantallas sin enganchar al catálogo: {sueltas}"


def test_el_selector_recuerda_la_eleccion():
    """No se puede abrir un navegador desde aquí, así que se comprueba lo que sostiene la promesa:
    que la elección se guarda en el almacenamiento del dispositivo y se lee al arrancar."""
    js = io.open(FRONT / "js" / "i18n.js", encoding="utf-8").read()
    assert "localStorage.setItem" in js and "localStorage.getItem" in js
    assert "selector-idioma" in js
    # Y que un navegador con el almacenamiento capado no tumba la pantalla.
    assert js.count("catch") >= 3, "faltan las guardas del almacenamiento"


def test_los_nombres_de_la_base_no_se_traducen():
    """La regla que hace que esto sea seguro: solo se traducen coincidencias EXACTAS del catálogo.

    Los nombres de productos, mesas y empleados vienen de la base y no están en el catálogo, así
    que no se tocan. El día que un bar tenga un plato llamado «Total» habrá que desambiguar, y por
    eso esta prueba vigila que no se cuele en el catálogo una palabra que también sea un producto.
    """
    from app import db
    va = _cadenas(_catalogo("va"))
    productos = {f["nombre"] for f in db.q("SELECT nombre FROM productos")}
    choques = sorted(productos & set(va))
    assert not choques, f"hay productos que se llaman como una cadena del catálogo: {choques}"


# ─────────────── Que el servidor los sirva ───────────────
def test_los_catalogos_se_sirven(cliente):
    """Se piden sin sesión: la pantalla de recogida y la del cliente también están enganchadas."""
    for codigo in IDIOMAS:
        r = cliente.get(f"/i18n/{codigo}.json")
        assert r.status_code == 200, f"/i18n/{codigo}.json no se sirve"
        assert r.json()["_codigo"] == codigo


def test_las_pantallas_cargan_el_catalogo(cliente):
    for pantalla in ("tpv", "kds", "carta"):
        r = cliente.get(f"/{pantalla}.html")
        assert r.status_code == 200
        assert "i18n.js" in r.text, f"{pantalla}.html no carga el catálogo"
