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


def _normaliza(texto: str) -> str:
    """La misma clave canónica que usa `i18n.js`: recortada y con los blancos colapsados."""
    return re.sub(r"\s+", " ", str(texto)).strip()


# Lo que no es texto de interfaz y no tiene que estar en el catálogo: números, importes, símbolos
# sueltos y marcas de plantilla.
_NO_ES_TEXTO = re.compile(r"^[\s\d.,:;·…€%+\-/()\[\]{}|<>#*=~—–]*$")
_ATRIBUTOS_QUE_SE_LEEN = ("title", "placeholder", "aria-label")
_NO_ENTRAR = {"script", "style", "code", "pre"}


# Cuántas cadenas tiene que ver el extractor como mínimo en cada sitio. Son el SUELO de las pruebas
# de cobertura: sin ellos, `assert not faltan` aprueba cuando el extractor no ve nada, y la red se
# apagaría sola el día que el HTML cambie de forma o el JavaScript se mueva de fichero. Los números
# salen de medirlo hoy, con un margen por abajo; si al crecer una pantalla molestan, se suben.
# Medido el 31/12/2026: tpv 45/28, kds 6/11, carta 33/15. Se deja un margen por abajo para que un
# retoque normal no haga saltar la prueba, pero no tanto como para que quepa una red apagada.
#
# `kds.html` va SIN margen, a 6, que es lo que mide: con seis cadenas, un suelo de 5 solo pilla la
# red apagada del todo —justo el caso que menos falta hace vigilar— y deja pasar que el extractor
# pierda cinco de las seis. Cuando el margen vale menos que lo que mide, no hay margen que poner.
_SUELO_HTML = {"tpv": 40, "kds": 6, "carta": 28}
_SUELO_JS = {"tpv": 24, "kds": 9, "carta": 12}


def _texto_visible(pantalla: str) -> set[str]:
    """Todo lo que se lee en esa pantalla: nodos de texto y atributos que el navegador enseña.

    Esta es la prueba que faltaba, y el caso que la justifica está en `kds.html`: el **título** del
    botón de deshacer estaba en el catálogo y era una de las cadenas que la lista escrita a mano
    exigía, pero la **etiqueta que se lee** no estaba. Una lista escogida a mano comprueba lo que
    alguien se acordó de poner; esto comprueba lo que de verdad hay en pantalla.
    """
    import lxml.html
    arbol = lxml.html.fromstring(io.open(FRONT / f"{pantalla}.html", encoding="utf-8").read())
    salida = set()
    for el in arbol.iter():
        if not isinstance(el.tag, str):
            continue
        # El `.tail` entra SIEMPRE, también el de un `<script>` o un `<code>`: en el DOM ese texto
        # es hermano del elemento, no hijo, así que no es «lo de dentro» y sí se lee. Solo se salta
        # el `.text` de esos elementos, que es su contenido.
        trozos = [el.tail] if el.tag.lower() in _NO_ENTRAR else [el.text, el.tail]
        for trozo in trozos:
            if (trozo and trozo.strip() and not _NO_ES_TEXTO.match(trozo)
                    and "${" not in trozo and "__V__" not in trozo):
                salida.add(_normaliza(trozo))
        for atributo in _ATRIBUTOS_QUE_SE_LEEN:
            valor = el.get(atributo)
            if valor and valor.strip() and not _NO_ES_TEXTO.match(valor) and "${" not in valor:
                salida.add(_normaliza(valor))
        # Y el `value` de un botón, que `i18n.js` sí traduce: si el extractor no lo mira, el día que
        # alguien ponga un `<input type="submit" value="Guardar">` se queda fuera sin avisar.
        if (el.tag.lower() == "input" and (el.get("type") or "").lower() in
                ("button", "submit", "reset") and el.get("value")):
            salida.add(_normaliza(el.get("value")))
    # Un texto SIN NINGUNA LETRA no es texto de interfaz: es un pictograma o un número («📲», «·»,
    # «12,50 €»). No se traduce y no tiene que estar en el catálogo. Lo que sí lleva letras además
    # del icono («🔔 off», «↶ Deshacer») entra, porque ahí hay una palabra que leer.
    return {t for t in salida if t and any(c.isalpha() for c in t)}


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
    plano = _normaliza(todo)
    muertas = [k for k in _cadenas(_catalogo("es")) if k not in todo and k not in plano]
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
    for cadena in imprescindibles:
        assert cadena in va, f"«{cadena}» no está en el catálogo valenciano"
        assert va[cadena], f"«{cadena}» está vacía"
        # Y que la cadena siga existiendo en esa pantalla, no vaya a ser que se traduzca lo que ya
        # no se usa mientras lo nuevo se queda fuera. Se mira también su JavaScript: unas pantallas
        # lo tienen en `js/<nombre>.js` y otras dentro del propio HTML (`carta.html`).
        #
        # Son DOS sitios y no tres: el HTML entero (`completo`) y el JavaScript suelto. Había una
        # tercera rama, `cadena in html`, con `html = _sin_scripts(completo)`; como `html` es un
        # trozo de `completo`, esa rama no podía aprobar nada que la otra no aprobara ya. Una
        # aserción con una rama que no puede decidir nada es la que engaña al que la lee.
        suelto = FRONT / "js" / f"{pantalla}.js"
        en_el_js = io.open(suelto, encoding="utf-8").read() if suelto.is_file() else ""
        completo = io.open(FRONT / f"{pantalla}.html", encoding="utf-8").read()
        assert cadena in completo or cadena in en_el_js, \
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


# ─────────────── El texto que pinta el JavaScript ───────────────
# En estas tres pantallas **el HTML es la parte pequeña**: las 380 líneas de `kds.js` pintan el pase
# entero. Sin esto, el fallo que este fichero dice vigilar —«se añade un botón y nadie toca
# `va.json`»— seguía entero justo donde más importa, y de hecho estaba: «🔔 off» estaba en el
# catálogo y «🔔 on» no, el mismo botón en el otro estado.
#
# QUÉ MIRA Y QUÉ NO, dicho claro para que nadie se confíe de más:
#
#   · Mira **literales sin interpolación** que llegan a la pantalla: plantillas con marcado dentro
#     y cadenas asignadas a `textContent`, `innerHTML`, `title`, `placeholder` o `aria-label`.
#     Esos son exactamente los que la pasada del catálogo puede casar, porque casa textos enteros.
#   · NO mira las cadenas interpoladas (`` `Mesa ${n}` ``). No es un olvido: una cadena con un dato
#     dentro no la puede traducir un catálogo de textos enteros, así que exigirla aquí sería pedir
#     algo imposible. Para esas, la solución es `traducirTexto()` en el código —que es lo que hacen
#     ahora el título del KDS, el botón de deshacer, los alérgenos del TPV y «Variantes de»— y eso
#     esta prueba no lo puede comprobar sola.
#   · Y no es un analizador de JavaScript. Quita los comentarios para no pedir que se traduzca
#     «appendChild», cuenta las llaves para no destrozar las plantillas anidadas, y descarta rutas
#     de API, nombres de fichero, CSS y palabras sueltas en minúscula (nombres de clase).
# A la pantalla se llega por más sitios que una asignación: `aviso()` mete un `<div>` en el
# documento —así que el observador del catálogo SÍ lo traduce, si la cadena está— y `confirm`,
# `prompt` y `alert` no pasan por el documento nunca, así que su texto tiene que pedirse al catálogo
# en el propio sitio. Las cuatro estaban fuera de la red: 25 cadenas visibles sin vigilancia, entre
# ellas «Comanda enviada a cocina» y «¿Anular el pedido completo?».
_SUMIDEROS_JS = re.compile(r"(?:textContent|innerText|innerHTML|\.title|placeholder|ariaLabel)\s*=\s*")
# Los diálogos van aparte y con un patrón más estrecho: de ellos interesa SOLO el primer argumento,
# que es el mensaje. Leer «hasta el punto y coma», como en una asignación, se trae lo que venga
# detrás —`method: 'DELETE'` incluido— y acaba pidiendo que se traduzca un verbo HTTP.
#
# **Y las plantillas con acento grave también**, que es por donde se escapó el `confirm` de
# `kds.js`. Dicho con precisión, porque la mitad importa: una plantilla SIN datos dentro ya la veía
# la pasada de `_plantillas`, así que el acento grave aquí cierra el patrón pero no era el agujero;
# el agujero era el `${...}`. Una plantilla interpolada se descarta a propósito en todas partes
# —un catálogo de textos enteros no la puede casar— y para el texto de la pantalla eso está bien,
# porque ahí el observador del documento todavía alcanza lo que no se interpola. En un `confirm` no:
# **no pasa por el documento nunca**, así que descartarla es dejarla sin vigilancia de ninguna clase.
# Eso lo mira `test_ningun_dialogo_arma_el_mensaje_con_texto_interpolado`, aquí abajo, que es la
# prueba que de verdad habría cazado el `confirm` de `kds.js`.
_DIALOGOS_JS = re.compile(r"\b(?:aviso|alert|confirm|prompt)\(\s*"
                          r"('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`(?:[^`\\]|\\.)*`)")
_RUIDO_JS = re.compile(r"^/|\.(js|html|css|json)$|^--|^[a-zA-Z]+\.[a-zA-Z]+$|^[a-z]+\([^)]*\)$")
_ES_CSS = re.compile(r"^[a-z-]+\s*:\s*[^;]*;?$|^[\d.]+(px|em|rem|%)$")
_ES_IDENTIFICADOR = re.compile(r"^[a-z][a-z0-9_-]*$")
_ES_LOCALE = re.compile(r"^[a-z]{2}(-[A-Z]{2})?$")
# El hueco que deja un `${...}` al quitarlo. **No puede ser un byte NUL**: libxml2 los borra al
# parsear, así que «(incluye ${x} de la mesa)» volvía como una sola cadena y la prueba la pedía
# traducida entera, que es imposible. Se usa un carácter de uso privado, que no aparece en un texto
# de verdad y que el parser conserva.
HUECO = "\ue000"


def _sin_comentarios(codigo: str) -> str:
    """Fuera los comentarios, respetando las cadenas (una plantilla puede llevar `//` dentro)."""
    salida, i, n = [], 0, len(codigo)
    while i < n:
        c = codigo[i]
        if c in "'\"`":
            j = i + 1
            while j < n and codigo[j] != c:
                j += 2 if codigo[j] == "\\" else 1
            salida.append(codigo[i:j + 1]); i = j + 1
        elif codigo.startswith("//", i):
            j = codigo.find("\n", i); i = n if j < 0 else j
        elif codigo.startswith("/*", i):
            j = codigo.find("*/", i); i = n if j < 0 else j + 2
        else:
            salida.append(c); i += 1
    return "".join(salida)


def _sin_interpolaciones(texto: str) -> str:
    """Quita los `${...}` CONTANDO LLAVES: con una expresión regular se destroza un `.map()`."""
    salida, i = [], 0
    while i < len(texto):
        if texto.startswith("${", i):
            prof, j = 1, i + 2
            while j < len(texto) and prof:
                if texto[j] == "{": prof += 1
                elif texto[j] == "}": prof -= 1
                j += 1
            salida.append(HUECO); i = j
        else:
            salida.append(texto[i]); i += 1
    return "".join(salida)


def _plantillas(codigo: str):
    """Las plantillas de primer nivel, saltándose las que viven dentro de un `${...}`."""
    i, n = 0, len(codigo)
    while i < n:
        c = codigo[i]
        if c in "'\"":
            j = i + 1
            while j < n and codigo[j] != c:
                j += 2 if codigo[j] == "\\" else 1
            i = j + 1
        elif c == "`":
            prof, j = 0, i + 1
            while j < n:
                if codigo[j] == "\\": j += 2; continue
                if codigo[j] == "`" and not prof: break
                if codigo.startswith("${", j): prof += 1; j += 2; continue
                if codigo[j] == "}" and prof: prof -= 1
                j += 1
            yield codigo[i + 1:j]
            i = j + 1
        else:
            i += 1


def _texto_de_marcado(trozo: str) -> set[str]:
    import lxml.html
    limpio = _sin_interpolaciones(trozo)
    if "<" not in limpio:
        return {limpio}
    try:
        arbol = lxml.html.fragment_fromstring(limpio, create_parent="div")
    except Exception as e:
        # NO se descarta en silencio. Hoy no salta en ninguna de las 94 plantillas de las tres
        # pantallas, así que es latente; el día que salte se llevaría por delante las cadenas de esa
        # plantilla y la red se apagaría un poco sin que nadie lo notara, que es justo el patrón que
        # más daño ha hecho en este proyecto.
        raise AssertionError(f"no se ha podido leer una plantilla como marcado: {e}\n"
                             f"{limpio[:200]}") from e
    salida = set()
    for el in arbol.iter():
        if not isinstance(el.tag, str):
            continue
        trozos = [el.tail] if el.tag.lower() in _NO_ENTRAR else [el.text, el.tail]
        for a in _ATRIBUTOS_QUE_SE_LEEN:
            trozos.append(el.get(a))
        if (el.tag.lower() == "input" and (el.get("type") or "").lower() in
                ("button", "submit", "reset")):
            trozos.append(el.get("value"))
        for t in trozos:
            # Un texto con un hueco dentro se descarta ENTERO, no se parte en pedazos: «(incluye
            # ${importe} de la mesa)» no la puede traducir un catálogo de textos enteros, y pedir
            # «(incluye» y «de la mesa)» por separado sería pedir que se traduzca media frase.
            if t and HUECO not in t:
                salida.add(t)
    return salida


def _texto_visible_js(pantalla: str) -> set[str]:
    """Lo que pinta el JavaScript de esa pantalla, sea un fichero suelto o esté dentro del HTML."""
    suelto = FRONT / "js" / f"{pantalla}.js"
    if suelto.is_file():
        codigo = io.open(suelto, encoding="utf-8").read()
    else:
        html = io.open(FRONT / f"{pantalla}.html", encoding="utf-8").read()
        codigo = "\n".join(re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S))
    codigo = _sin_comentarios(codigo)

    bruto = set()
    for plantilla in _plantillas(codigo):
        bruto |= _texto_de_marcado(plantilla)
    for m in _SUMIDEROS_JS.finditer(codigo):
        resto = codigo[m.end():m.end() + 400].split(";")[0]
        for lit in re.finditer(r"'([^'\\\n]*(?:\\.[^'\\\n]*)*)'"
                               r'|"([^"\\\n]*(?:\\.[^"\\\n]*)*)"', resto):
            bruto |= _texto_de_marcado(next(g for g in lit.groups() if g is not None))
    for m in _DIALOGOS_JS.finditer(codigo):
        # Por el hueco, para que una plantilla con `${...}` se descarte abajo como cualquier otra
        # interpolada en vez de pedirse traducida entera, que sería pedir un imposible.
        bruto.add(_sin_interpolaciones(m.group(1)[1:-1]))

    limpia = set()
    for t in bruto:
        if HUECO in t:
            continue                 # interpolada: ver la nota de arriba
        t = _normaliza(t).strip(" ·")
        if not t or not any(c.isalpha() for c in t):                      continue
        if _RUIDO_JS.match(t) or _ES_CSS.match(t):                        continue
        if _ES_LOCALE.match(t) or _ES_IDENTIFICADOR.match(t):             continue
        limpia.add(t)
    return limpia


# ─────────────── La cobertura de verdad ───────────────
@pytest.mark.parametrize("pantalla", ["tpv", "kds", "carta"])
def test_el_catalogo_cubre_todo_el_texto_visible_de_las_tres_pantallas(pantalla):
    """La prueba que importa, y la que faltaba.

    `test_las_tres_pantallas_del_encargo_estan_traducidas` mira una lista de cadenas escogida a mano
    y `test_no_hay_claves_muertas` solo mira la dirección contraria. Entre las dos dejaban entero el
    fallo que este fichero dice vigilar —«se añade un botón y nadie toca `va.json`»— justo en las
    tres pantallas donde más importa. Esto extrae el texto que se lee de verdad y exige entrada.

    Si falla, no hay que tocar la prueba: hay que traducir la cadena que dice, o dejarla fuera a
    propósito añadiéndola a `NO_SE_TRADUCEN` con el motivo escrito.
    """
    # Lo que se queda en castellano a propósito, con su porqué. La lista es corta y tiene que
    # seguir siéndolo: cada línea de aquí es una cadena que el cliente verá en castellano.
    NO_SE_TRADUCEN = {
        "La Plancha",               # el nombre del local, que no se traduce en ningún idioma
    }
    visible = _texto_visible(pantalla)
    # SUELO. `assert not faltan` aprueba con el conjunto vacío: si mañana el extractor deja de casar
    # —porque el HTML cambia de forma o los `<script>` se mueven— la red se apagaría sola y la suite
    # seguiría en verde. Es el patrón que más daño ha hecho aquí, así que se fija cuánto tiene que
    # ver como mínimo. Si este número molesta al crecer la pantalla, se sube; si baja de golpe, algo
    # se ha roto en el extractor y hay que mirarlo antes de tocar el número.
    assert len(visible) >= _SUELO_HTML[pantalla], (
        f"el extractor solo ve {len(visible)} cadenas en {pantalla}.html: la red se ha apagado")
    faltan = sorted(visible - set(_cadenas(_catalogo("es"))) - NO_SE_TRADUCEN)
    assert not faltan, (f"texto visible de {pantalla}.html que no está en el catálogo "
                        f"({len(faltan)}): {faltan}")


@pytest.mark.parametrize("pantalla", ["tpv", "kds", "carta"])
def test_el_catalogo_cubre_tambien_lo_que_pinta_el_javascript(pantalla):
    """La otra mitad, y la grande: en estas tres pantallas el HTML es lo de menos.

    El extractor del HTML saca seis cadenas de `kds.html`; las 380 líneas de `kds.js` que pintan el
    pase entero no las miraba nadie. Y había un caso que lo retrata, gemelo exacto del que esta
    mejora presumía de haber cazado: «🔔 off» estaba en el catálogo y «🔔 on» no. El mismo botón, el
    otro estado: en cuanto cocina activaba el sonido, volvía al castellano.

    Lo que esta prueba NO cubre está escrito en la cabecera de `_texto_visible_js`, y conviene
    leerlo antes de confiarse: las cadenas interpoladas quedan fuera a propósito, porque un catálogo
    de textos enteros no puede casarlas, y para esas la solución es `traducirTexto()` en el código.
    """
    NO_SE_TRADUCEN = {
        "La Plancha",           # el nombre del local
    }
    visible = _texto_visible_js(pantalla)
    assert len(visible) >= _SUELO_JS[pantalla], (
        f"el extractor solo ve {len(visible)} cadenas en el JavaScript de {pantalla}: la red se ha "
        f"apagado (¿se ha movido el código a otro fichero?)")
    faltan = sorted(visible - set(_cadenas(_catalogo("es"))) - NO_SE_TRADUCEN)
    assert not faltan, (f"texto que pinta el JavaScript de {pantalla} y no está en el catálogo "
                        f"({len(faltan)}): {faltan}")


# Un diálogo del navegador cuyo mensaje se arma con una plantilla interpolada. Se mira con una
# expresión y no con el extractor a propósito: el extractor DESCARTA lo interpolado, que es
# precisamente el motivo de que este caso no lo viera nadie.
_DIALOGO_CON_DATOS = re.compile(r"\b(?:alert|confirm|prompt)\(\s*(`(?:[^`\\]|\\.)*`)")
_LLAMADA_DE_DIALOGO = re.compile(r"\b(?:alert|confirm|prompt)\(")
# Dónde se exige. Son las tres pantallas del encargo, las únicas traducidas; en las demás el
# castellano es correcto hasta que se traduzcan (y entonces hay tres que arreglar, anotadas en
# `PENDIENTES.md`: `arqueo.js`, `plano.js` y `usuarios.html`).
_PANTALLAS_TRADUCIDAS = ("js/tpv.js", "js/kds.js", "carta.html")


def test_ningun_dialogo_arma_el_mensaje_con_texto_interpolado():
    """`confirm`, `prompt` y `alert` **no pasan por el documento**, así que el observador del
    catálogo no los alcanza: su texto se traduce donde se escribe o no se traduce nunca.

    Y si ese texto se arma con una plantilla interpolada, no hay manera: un catálogo de textos
    enteros no puede casar «¿Anular el pedido #7 entero?», así que la cadena se queda en castellano
    **en silencio y para siempre**. No es un olvido del catálogo, es un diálogo mal armado, y por eso
    la salida no es traducir nada: es sacar el dato de la frase, como hace ahora `kds.js`
    —`traducirTexto('¿Anular el pedido entero? …') + '\\n\\n#' + id`—.

    Este es el caso que se escapó de verdad: el extractor descarta lo interpolado a propósito, el
    observador no llega a un `confirm`, y entre las dos cosas esa frase no la vigilaba nadie.
    """
    culpables = []
    vistas = 0
    for nombre in _PANTALLAS_TRADUCIDAS:
        codigo = _sin_comentarios(io.open(FRONT / nombre, encoding="utf-8").read())
        vistas += len(_LLAMADA_DE_DIALOGO.findall(codigo))
        for m in _DIALOGO_CON_DATOS.finditer(codigo):
            if "${" in m.group(1):
                culpables.append(f"{nombre}: {_normaliza(m.group(1))[:90]}")
    # SUELO, por lo de siempre: sin él, el día que estos ficheros se renombren o el código se mueva,
    # `assert not culpables` aprueba sin haber mirado una sola línea.
    assert vistas >= 12, (f"solo se han visto {vistas} llamadas a confirm/prompt/alert en "
                          f"{_PANTALLAS_TRADUCIDAS}: la prueba se ha quedado sin nada que mirar")
    assert not culpables, ("diálogos con el dato dentro de la frase, que no se pueden traducir:\n  "
                           + "\n  ".join(culpables))


def test_ninguna_clave_del_catalogo_lleva_una_secuencia_de_escape():
    """Una clave con `\\n` dentro **no puede casar nunca en marcha**, y además aprobaba las pruebas.

    Estaban las dos: `«¿Por qué? El cliente lo verá en su teléfono.\\n\\n»` y `«¿Cómo paga?\\n\\n1
    efectivo · 2 tarjeta · 3 bizum»`. El motivo de que pasaran desapercibidas es fino y conviene
    dejarlo escrito: **las pruebas comparan el CÓDIGO FUENTE y el navegador compara el texto**. En el
    fuente, `'…teléfono.\\n\\n'` son dos caracteres —barra y ene— y en el catálogo había exactamente
    esos dos, así que casaba y la prueba se ponía verde; en marcha, el navegador le pasa a
    `traducirTexto` un salto de línea de verdad, que no está en el catálogo, y la cadena volvía sin
    traducir. Dos entradas del catálogo traducidas al valenciano que no se veían jamás.

    Se arregla sacando los saltos fuera (`traducirTexto('¿Cómo paga?') + '\\n\\n' + …`), y se vigila
    aquí para que no vuelva a entrar ninguna.
    """
    for codigo in IDIOMAS:
        con_escape = sorted(k for k in _cadenas(_catalogo(codigo)) if "\\" in k)
        assert not con_escape, (
            f"claves de {codigo}.json con una secuencia de escape dentro, que no casan en marcha: "
            f"{con_escape}")


def test_las_cadenas_que_el_codigo_pide_al_catalogo_existen():
    """`traducirTexto('...')` con una cadena que no está en el catálogo es una llamada que no hace
    nada: se ve igual que si no se hubiera puesto, y por eso no se nota.

    Esta es la contrapartida de la prueba de arriba: aquella vigila lo que se pinta sin pasar por el
    catálogo, y esta lo que se le pide al catálogo sin estar en él.
    """
    claves = set(_cadenas(_catalogo("es")))
    pedidas, sin_catalogo = set(), []
    for f in list(FRONT.glob("js/*.js")) + list(FRONT.glob("*.html")):
        texto = io.open(f, encoding="utf-8").read()
        for m in re.finditer(r"traducirTexto\(\s*'([^']+)'|traducirTexto\(\s*\"([^\"]+)\"", texto):
            pedidas.add(next(g for g in m.groups() if g is not None))
    assert pedidas, "nadie usa `traducirTexto`: o sobra, o hay texto concatenado sin traducir"
    for cadena in sorted(pedidas):
        if cadena not in claves:
            sin_catalogo.append(cadena)
    assert not sin_catalogo, f"se le piden al catálogo y no están: {sin_catalogo}"


def test_el_titulo_de_la_pestana_tambien_se_traduce():
    """Vive en la cabecera, fuera del cuerpo, así que el recorrido no lo alcanzaba.

    **Esta prueba estaba en verde sobre un comportamiento roto**, y es justo el tipo de prueba que
    el commit que la trajo criticaba: comprobaba que el mecanismo existe (`document.title` aparece
    en `i18n.js`) y que el título está en el catálogo, pero en el KDS el título **no se traducía**,
    porque `kds.js` lo pisa después con texto construido en JavaScript. Validaba el mecanismo, no el
    resultado. Ahora se comprueba también que nadie lo pisa sin pasar por el catálogo.
    """
    js = io.open(FRONT / "js" / "i18n.js", encoding="utf-8").read()
    assert "document.title" in js
    va = _cadenas(_catalogo("va"))
    for pantalla in ("tpv", "kds", "carta"):
        html = io.open(FRONT / f"{pantalla}.html", encoding="utf-8").read()
        titulo = _normaliza(re.search(r"<title>(.*?)</title>", html, re.S).group(1))
        assert titulo in va, f"el título de {pantalla} no está en el catálogo: «{titulo}»"

    # Y quien lo reescriba desde el JavaScript, que lo haga por el catálogo. Solo en las tres
    # pantallas del encargo: las otras sobrescriben su título en castellano y eso es correcto
    # mientras no estén traducidas (`cliente.js` es una de ellas; queda anotado en `PENDIENTES.md`).
    for suelto in (FRONT / "js" / "tpv.js", FRONT / "js" / "kds.js"):
        texto = _sin_comentarios(io.open(suelto, encoding="utf-8").read())
        for m in re.finditer(r"document\.title\s*=\s*([^;\n]+)", texto):
            linea = m.group(1)
            # `traducirTexto` o el alias `t(...)` de `kds.js`, pero no «cualquier función acabada
            # en t»: `format(`, `get(` y `print(` satisfacían el `"t(" in linea` de antes.
            assert "traducirTexto" in linea or re.search(r"(?<![A-Za-z_])t\(", linea), \
                f"{suelto.name} pisa el título sin pasar por el catálogo: {linea.strip()}"
