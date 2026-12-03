#!/usr/bin/env python3
"""Figuras del documento de la UP2: se escriben en SVG y se rasterizan a PNG 1:1.

Mismo estilo que las figuras del Reto 1 (Liberation Sans, naranja #E67E22, cajas grises) para
que el documento no parezca dos documentos. Rasteriza con PyMuPDF, que abre SVG directamente.

Uso:  python figuras.py [nombre...]      (sin argumentos, todas)
"""
import sys
from pathlib import Path

import fitz

AQUI = Path(__file__).resolve().parent
NARANJA, GRIS, BORDE, TEXTO = "#E67E22", "#F2F2F2", "#999999", "#222222"
FUENTE = "Liberation Sans, Arial, sans-serif"


def esc(t):
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def texto(x, y, t, size=24, anchor="middle", bold=False, color=TEXTO, italic=False):
    return (f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}"'
            f'{" font-weight=\"bold\"" if bold else ""}{" font-style=\"italic\"" if italic else ""}'
            f' fill="{color}">{esc(t)}</text>')


def caja(x, y, w, h, titulo, lineas=(), modulos=(), fill=GRIS, color=TEXTO, r=14, borde=BORDE,
         size=26, size_l=21):
    """Caja con título, líneas de detalle y etiquetas de módulo en la esquina inferior derecha."""
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}" '
           f'stroke="{borde}" stroke-width="3"/>']
    cy = y + 38
    out.append(texto(x + w / 2, cy, titulo, size, bold=True, color=color))
    for i, l in enumerate(lineas):
        out.append(texto(x + w / 2, cy + 30 + i * 27, l, size_l, color=color))
    for i, m in enumerate(reversed(modulos)):
        bx = x + w - 14 - (i + 1) * 74
        out.append(f'<rect x="{bx}" y="{y + h - 40}" width="68" height="28" rx="8" '
                   f'fill="{NARANJA}"/>')
        out.append(texto(bx + 34, y + h - 19, m, 19, bold=True, color="#ffffff"))
    return "\n".join(out)


def linea(d, color="#555555", w=3, dash=None, flecha=False):
    a = f' stroke-dasharray="{dash}"' if dash else ""
    f = ' marker-end="url(#f)"' if flecha else ""
    return f'<path d="{d}" stroke="{color}" stroke-width="{w}" fill="none"{a}{f}/>'


def svg(w, h, cuerpo):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}" font-family="{FUENTE}">\n'
            f'<defs><marker id="f" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" '
            f'markerHeight="6" orient="auto-start-reverse">'
            f'<path d="M 0 0 L 10 5 L 0 10 z" fill="#555555"/></marker></defs>\n'
            f'<rect width="{w}" height="{h}" fill="#ffffff"/>\n' + cuerpo + "\n</svg>\n")


# --------------------------------------------------------------- figura: arquitectura
def arquitectura():
    W, H = 1600, 1000
    c = []
    # el local
    c.append(f'<rect x="300" y="36" width="1266" height="928" rx="22" fill="none" '
             f'stroke="{NARANJA}" stroke-width="4" stroke-dasharray="14 10"/>')
    c.append(texto(316, 70, "El local del cliente", 24, anchor="start", bold=True, color=NARANJA))

    # linea de internet, fuera del local
    c.append(caja(40, 150, 220, 130, "Internet", ("línea del local",), fill="#ffffff"))
    c.append(linea("M 260 215 H 340", flecha=True))
    c.append(texto(150, 320, "si cae,", 20, color="#777777"))
    c.append(texto(150, 346, "el local sigue", 20, bold=True, color=NARANJA))
    c.append(texto(150, 372, "cobrando", 20, bold=True, color=NARANJA))

    # armario de comunicaciones
    c.append(f'<rect x="330" y="96" width="310" height="560" rx="18" fill="#ffffff" '
             f'stroke="{BORDE}" stroke-width="3"/>')
    c.append(texto(485, 130, "Armario de comunicaciones", 21, bold=True))
    c.append(caja(350, 150, 270, 110, "Router", ("de la operadora",), ("PAX",), size=24))
    c.append(caja(350, 290, 270, 190, "Conmutador gestionable",
                  ("VLAN 10 negocio · 20 cocina", "VLAN 30 cámaras · 40 invitados", "VLAN 99 gestión · 999 nativa"),
                  ("PAX", "FHW"), fill="#FDEBD9", size=23))
    c.append(caja(350, 510, 270, 120, "SAI", ("15 min de cortesía",), ("FHW",), size=24))
    c.append(linea("M 485 260 V 290"))
    c.append(linea("M 485 480 V 510", dash="8 6"))

    # servidor
    c.append(caja(700, 150, 320, 220, "Servidor del local",
                  ("miniPC con Linux", "base de datos y programa", "copias automáticas"),
                  ("ISO", "GBD", "FHW"), fill="#FDEBD9", size=26))
    # sala
    c.append(caja(1090, 150, 420, 220, "Sala: puesto de caja",
                  ("TPV e impresora de tickets", "factura conforme al reglamento",
                   "modo papel si hay avería"), ("LMSGI", "FHW"), size=26))

    # cocina
    c.append(caja(700, 430, 320, 210, "Cocina: KDS",
                  ("dos pantallas", "la comanda aparece", "en menos de 2 s"),
                  ("LMSGI",), size=26))

    # clientes
    c.append(caja(1090, 430, 420, 190, "Clientes: carta digital",
                  ("se abre con el móvil desde la mesa", "VLAN de invitados, aislada del negocio"),
                  ("LMSGI", "PAX"), size=26))
    c.append(caja(1090, 670, 200, 130, "Punto de acceso", ("sala y terraza",), ("PAX",), size=22))
    c.append(caja(1330, 670, 180, 130, "Cámaras", ("en su VLAN",), ("PAX",), size=22))

    # bus del conmutador: baja por el pasillo libre y reparte sin cruzar ninguna caja
    c.append(linea("M 620 350 H 690 V 400 H 1300 V 370", flecha=True))
    c.append(linea("M 860 400 V 370", flecha=True))
    c.append(linea("M 860 400 V 430", flecha=True))
    c.append(linea("M 1250 400 V 430", flecha=True))
    c.append(linea("M 1055 400 V 655 H 1190 V 670", flecha=True))
    c.append(linea("M 1055 655 H 1420 V 670", flecha=True))

    # copias
    c.append(caja(330, 700, 310, 110, "Copia en el local", ("disco externo, diaria",), ("ISO",), size=24))
    c.append(caja(330, 840, 310, 110, "Copia fuera del local", ("cifrada, semanal (propuesta)",), ("ISO",), size=24))
    c.append(linea("M 700 200 H 665 V 755 H 640", flecha=True))
    c.append(linea("M 485 810 V 840", dash="8 6", flecha=True))

    # leyenda
    c.append(texto(700, 700, "Módulos:", 21, anchor="start", bold=True))
    for i, (sig, nom) in enumerate([("GBD", "bases de datos"), ("PAX", "redes"),
                                    ("ISO", "sistemas operativos"),
                                    ("LMSGI", "lenguajes de marcas"), ("FHW", "hardware")]):
        y = 736 + i * 42
        c.append(f'<rect x="700" y="{y - 21}" width="76" height="28" rx="8" fill="{NARANJA}"/>')
        c.append(texto(738, y, sig, 19, bold=True, color="#ffffff"))
        c.append(texto(790, y, nom, 21, anchor="start"))
    return W, H, "\n".join(c)


# --------------------------------------------------------------- figura: E/R (Chen)
def _rect(x, y, w, h, nombre, doble=False):
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{GRIS}" stroke="#555" '
           f'stroke-width="3"/>']
    if doble:
        out.append(f'<rect x="{x + 9}" y="{y + 9}" width="{w - 18}" height="{h - 18}" fill="none" '
                   f'stroke="#555" stroke-width="2.5"/>')
    out.append(texto(x + w / 2, y + h / 2 + 10, nombre, 27, bold=True))
    return "\n".join(out)


def _rombo(cx, cy, hw, hh, nombre, doble=False, size=22):
    p = f"{cx} {cy - hh} L {cx + hw} {cy} L {cx} {cy + hh} L {cx - hw} {cy} Z"
    out = [f'<path d="M {p}" fill="#FDEBD9" stroke="{NARANJA}" stroke-width="3"/>']
    if doble:
        k = 0.82
        p2 = f"{cx} {cy - hh * k} L {cx + hw * k} {cy} L {cx} {cy + hh * k} L {cx - hw * k} {cy} Z"
        out.append(f'<path d="M {p2}" fill="none" stroke="{NARANJA}" stroke-width="2.5"/>')
    out.append(texto(cx, cy + 8, nombre, size, bold=True))
    return "\n".join(out)


def _elipse(cx, cy, rx, ry, nombre, clave=False, derivado=False, size=21):
    # Ojo: el rasterizador no aplica text-decoration, así que el subrayado de la clave se dibuja.
    dash = ' stroke-dasharray="13 9"' if derivado else ""
    out = [f'<ellipse cx="{cx}" cy="{cy}" rx="{rx}" ry="{ry}" fill="#ffffff" stroke="#777" '
           f'stroke-width="2.5"{dash}/>',
           texto(cx, cy + 7, nombre, size)]
    if clave:
        w = len(nombre) * size * 0.56
        out.append(f'<path d="M {cx - w / 2} {cy + 15} H {cx + w / 2}" stroke="{TEXTO}" '
                   f'stroke-width="2.5"/>')
    return "\n".join(out)


def er():
    W, H = 1600, 1020
    c = []
    # entidades
    c.append(_rect(60, 60, 230, 90, "MESA"))
    c.append(_rect(60, 300, 230, 90, "EMPLEADO"))
    c.append(_rect(770, 150, 280, 110, "PEDIDO"))
    c.append(_rect(770, 500, 280, 110, "LÍNEA", doble=True))
    c.append(_rect(1340, 150, 230, 90, "CATEGORÍA"))
    c.append(_rect(1340, 430, 230, 110, "PRODUCTO"))
    c.append(_rect(470, 860, 260, 100, "PAGO"))
    # relaciones
    c.append(_rombo(490, 105, 110, 55, "ocupa"))
    c.append(_rombo(490, 345, 100, 52, "atiende"))
    c.append(_rombo(910, 380, 110, 55, "contiene", doble=True))
    c.append(_rombo(1180, 555, 100, 52, "es de"))
    c.append(_rombo(1455, 330, 110, 52, "clasifica"))
    c.append(_rombo(620, 700, 95, 52, "salda"))
    # atributos
    c.append(_elipse(715, 55, 85, 36, "núm", clave=True))
    c.append(_elipse(910, 55, 90, 36, "fecha y hora"))
    c.append(_elipse(1120, 55, 90, 36, "total", derivado=True))
    c.append(_elipse(820, 740, 85, 36, "cantidad"))
    c.append(_elipse(1010, 740, 80, 36, "notas"))
    # aristas
    for d in ["M 290 105 H 380", "M 600 105 L 770 175", "M 290 345 H 390", "M 590 345 L 770 243",
              "M 910 260 V 325", "M 910 435 V 500", "M 1050 555 H 1080",
              "M 1280 555 H 1300 V 485 H 1340", "M 1455 240 V 278", "M 1455 382 V 430",
              "M 770 230 H 620 V 648", "M 620 752 V 815 H 600 V 860",
              "M 715 91 L 790 150", "M 910 91 V 150", "M 1120 91 L 1010 150",
              "M 850 610 L 820 704", "M 970 610 L 1010 704"]:
        c.append(linea(d, color="#555555", w=2.5))
    # cardinalidades
    for x, y, t in [(330, 95, "(1,n)"), (700, 190, "(0,1)"), (340, 335, "(1,n)"), (690, 300, "(1,1)"),
                    (935, 300, "(1,1)"), (935, 468, "(1,n)"), (1062, 530, "(1,1)"),
                    (1312, 612, "(1,n)"), (1478, 262, "(1,n)"), (1478, 408, "(1,1)"),
                    (645, 470, "(1,1)"), (645, 800, "(1,n)")]:
        c.append(texto(x, y, t, 19, anchor="start", color="#777777"))
    # leyenda
    c.append(f'<rect x="60" y="560" width="470" height="210" rx="14" fill="#ffffff" '
             f'stroke="{BORDE}" stroke-width="2.5"/>')
    c.append(texto(80, 600, "Notación", 23, anchor="start", bold=True))
    c.append(f'<rect x="80" y="620" width="60" height="30" fill="{GRIS}" stroke="#555" stroke-width="2"/>')
    c.append(texto(160, 642, "entidad", 20, anchor="start"))
    c.append(f'<rect x="80" y="662" width="60" height="30" fill="{GRIS}" stroke="#555" stroke-width="2"/>')
    c.append(f'<rect x="86" y="668" width="48" height="18" fill="none" stroke="#555" stroke-width="2"/>')
    c.append(texto(160, 684, "entidad débil", 20, anchor="start"))
    c.append(f'<ellipse cx="110" cy="720" rx="30" ry="16" fill="#ffffff" stroke="#777" '
             f'stroke-width="2" stroke-dasharray="12 8"/>')
    c.append(texto(160, 726, "atributo derivado (no se guarda)", 20, anchor="start"))
    c.append(texto(80, 758, "La clave va subrayada.", 20, anchor="start", italic=True))
    return W, H, "\n".join(c)


# --------------------------------------------------------------- figura: cronograma del curso
def cronograma():
    W, H = 1600, 760
    c = []
    x0, x1 = 400, 1270
    meses = ["sep", "oct", "nov", "dic", "ene", "feb", "mar", "abr", "may", "jun"]
    ancho = (x1 - x0) / len(meses)
    # eje
    for i, m in enumerate(meses):
        x = x0 + i * ancho
        c.append(linea(f"M {x} 120 V 740", color="#e4e4e4", w=2))
        c.append(texto(x + ancho / 2, 100, m, 23, color="#555555"))
    c.append(linea(f"M {x1} 120 V 740", color="#e4e4e4", w=2))
    # trimestres
    for ini, fin, nom in [(0, 4, "1.er trimestre"), (4, 7, "2.º trimestre"), (7, 10, "3.er trimestre")]:
        a, b = x0 + ini * ancho, x0 + fin * ancho
        c.append(f'<rect x="{a}" y="46" width="{b - a - 6}" height="36" rx="8" fill="#FDEBD9"/>')
        c.append(texto((a + b) / 2, 72, nom, 22, bold=True, color="#9a5a12"))

    filas = [
        ("Entorno y necesidades (UP1)", 0, 3, NARANJA, "Informe del Reto 1"),
        ("Herramientas del proyecto (UP2)", 2.6, 4, NARANJA, "Este documento"),
        ("Base de datos del local", 4, 5.6, "#7aa6c2", "Esquema normalizado"),
        ("Red segmentada y documentada", 4.3, 6, "#7aa6c2", "Plan IP y plano"),
        ("Servidor: instalación y copias", 4.6, 6.4, "#7aa6c2", "Restauración probada"),
        ("Carta digital y pantalla de cocina", 5, 6.6, "#7aa6c2", "Interfaces navegables"),
        ("Registro de facturación en XML", 6, 7, "#7aa6c2", "Documento y esquema"),
        ("Integración en la maqueta", 7, 8.4, "#8fbf7a", "Instalación reproducible"),
        ("Medición: corte y restauración", 8, 9, "#8fbf7a", "Actas cronometradas"),
        ("Documentación de entrega", 8.4, 9.4, "#8fbf7a", "Carpeta del cliente"),
        ("Ensayos de la defensa", 9, 10, "#c28a7a", "Dos simulacros"),
    ]
    y = 150
    for nom, ini, fin, color, entregable in filas:
        a, b = x0 + ini * ancho, x0 + fin * ancho
        c.append(texto(385, y + 22, nom, 21, anchor="end"))
        c.append(f'<rect x="{a}" y="{y}" width="{b - a}" height="30" rx="9" fill="{color}"/>')
        c.append(texto(b + 14, y + 22, entregable, 18, anchor="start", color="#666666", italic=True))
        y += 54
    return W, H, "\n".join(c)


FIGURAS = {"arquitectura": arquitectura, "er_servipass": er, "cronograma": cronograma}


def main():
    quiere = sys.argv[1:] or list(FIGURAS)
    for nom in quiere:
        w, h, cuerpo = FIGURAS[nom]()
        s = AQUI / f"{nom}.svg"
        s.write_text(svg(w, h, cuerpo), encoding="utf8")
        with fitz.open(str(s)) as d:
            pix = d[0].get_pixmap(matrix=fitz.Matrix(1, 1), alpha=False)
            pix.save(str(AQUI / f"{nom}.png"))
        print(f"{nom}: {s.name} y {nom}.png ({pix.width}x{pix.height})")


if __name__ == "__main__":
    main()
