"""Dos scripts de la misma pantalla no pueden declarar el mismo nombre de primer nivel.

POR QUÉ EXISTE ESTA PRUEBA, que es lo que importa aquí.

El 01/01/2027 el TPV del bar estuvo hora y media **en blanco**. `i18n.js` declaraba
`let catalogo = {}` (el catálogo de traducciones) y `tpv.js` declaraba `let catalogo = []` (la
carta). Los dos de primer nivel, los dos cargados como `<script>` clásico en `tpv.html`, o sea
**en el mismo ámbito global**. Eso no es una advertencia ni una variable que se pisa: es un
`SyntaxError` en tiempo de instanciación que impide que el segundo fichero **se ejecute entero**.
El TPV no arrancaba.

Y la suite de 565 pruebas no lo veía, porque mide el servidor: pide rutas, comprueba respuestas y
cuadra importes. Nadie cargaba las pantallas con un navegador. `deploy/qa_gui.py` sí lo habría
cazado —lo cazó, al final—, pero ese guion necesita Playwright, un navegador y la aplicación en
marcha, así que no corre en la suite y se lanza a mano de vez en cuando. Entre «de vez en cuando»
y «en cada despliegue» hubo hora y media de bar sin TPV.

Esto mide lo mismo sin navegador: lee los `<script src>` de cada HTML, saca los nombres que cada
fichero declara en el primer nivel y busca repetidos. Es una red más tonta que un navegador y por
eso puede correr siempre.

LO QUE NO CUBRE, dicho para que nadie se confíe: solo mira declaraciones de primer nivel escritas
al principio de la línea. No entiende `window.x = …`, ni lo que se declare dentro de un bloque, ni
los módulos ES (que tienen su propio ámbito y por eso no tendrían este problema). Si algún día los
scripts pasan a `type="module"`, esta prueba sobra y se quita.
"""
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FRONTAL = RAIZ / "frontend"

# `let a = 1, b = 2;` declara dos nombres, así que no vale con coger el primero. Se corta por las
# comas de nivel cero —las de dentro de un objeto, un array o una llamada no separan declaraciones—.
_CABECERA = re.compile(r"^(let|const|var|function|class)\s+(.*)$")
_NOMBRE = re.compile(r"\s*([A-Za-z_$][\w$]*)")


def _nombres_de_primer_nivel(fichero: Path) -> set[str]:
    nombres = set()
    for linea in fichero.read_text(encoding="utf-8").splitlines():
        m = _CABECERA.match(linea)          # sin sangrar: si lleva espacios, está dentro de algo
        if not m:
            continue
        clase, resto = m.group(1), m.group(2)
        if clase in ("function", "class"):
            n = _NOMBRE.match(resto)
            if n:
                nombres.add(n.group(1))
            continue
        profundidad, actual, trozos = 0, "", []
        for ch in resto:
            if ch in "([{":
                profundidad += 1
            elif ch in ")]}":
                profundidad -= 1
            if ch == "," and profundidad == 0:
                trozos.append(actual)
                actual = ""
            else:
                actual += ch
        trozos.append(actual)
        for trozo in trozos:
            n = _NOMBRE.match(trozo)
            if n:
                nombres.add(n.group(1))
    return nombres


def test_ninguna_pantalla_carga_dos_scripts_que_declaren_lo_mismo():
    declarados = {p.name: _nombres_de_primer_nivel(p) for p in sorted(FRONTAL.glob("js/*.js"))}
    choques = []
    for html in sorted(FRONTAL.glob("*.html")):
        texto = html.read_text(encoding="utf-8")
        cargados = re.findall(r'<script src="/js/([a-z0-9_]+\.js)', texto)
        visto: dict[str, str] = {}
        for fichero in cargados:
            for nombre in declarados.get(fichero, ()):
                if nombre in visto:
                    choques.append(f"{html.name}: «{nombre}» en {visto[nombre]} y en {fichero}")
                else:
                    visto[nombre] = fichero
    assert not choques, (
        "dos scripts de la misma pantalla declaran el mismo nombre de primer nivel; con `let` o "
        "`const` eso es un SyntaxError y el segundo fichero NO se ejecuta:\n  "
        + "\n  ".join(choques))


def test_la_red_esta_encendida():
    """SUELO. La prueba de arriba aprueba con la lista vacía, así que si el extractor dejara de
    casar —porque el HTML cambia de forma o los scripts se mueven— se apagaría sola y en silencio.
    Esto comprueba que de verdad está viendo ficheros, scripts y nombres."""
    ficheros = list(FRONTAL.glob("js/*.js"))
    assert len(ficheros) >= 15, f"solo veo {len(ficheros)} ficheros de JavaScript"

    nombres = {p.name: _nombres_de_primer_nivel(p) for p in ficheros}
    assert "catalogo" in nombres.get("tpv.js", set()), \
        "el extractor ya no ve el `let catalogo` de tpv.js: ha dejado de casar"
    assert len(nombres.get("comun.js", set())) >= 5, "el extractor apenas saca nombres de comun.js"

    paginas = [h for h in FRONTAL.glob("*.html")
               if re.search(r'<script src="/js/', h.read_text(encoding="utf-8"))]
    assert len(paginas) >= 10, f"solo veo {len(paginas)} pantallas que carguen scripts"
