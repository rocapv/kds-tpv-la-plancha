#!/usr/bin/env python3
"""Comprobaciones del PDF antes de entregar. Falla con código 1 si algo no cumple.

Qué mira:
  1. Ninguna tabla partida entre dos páginas: la etiqueta «Tabla N» y su «Nota.» caen en la
     misma página. Es una ley del proyecto, no una preferencia: una tabla cortada se lee mal.
  2. Lo mismo con las figuras: «Figura N» y su «Nota.» en la misma página.
  3. El índice está paginado (no quedan marcadores sin número de página).
  4. No queda ningún «Pendiente» ni marcador de borrador en el texto.
  5. Las tablas y figuras van numeradas sin saltos y se citan en el texto.

Uso:  python comprobar.py [fichero.pdf]
"""
import re, sys
from pathlib import Path

import fitz

AQUI = Path(__file__).resolve().parent
PDF = Path(sys.argv[1]) if len(sys.argv) > 1 else AQUI / "up2_herramientas_del_proyecto.pdf"


def main():
    doc = fitz.open(str(PDF))
    paginas = [p.get_text() for p in doc]
    texto = "\n".join(paginas)
    fallos, avisos = [], []

    # 1 y 2: etiqueta y nota en la misma página
    for tipo in ("Tabla", "Figura"):
        for n in range(1, 200):
            etiqueta = f"{tipo} {n}\n"
            pags = [i for i, t in enumerate(paginas) if etiqueta in t]
            if not pags:
                break
            p = pags[0]
            # la nota que sigue a esa etiqueta tiene que estar en la misma página
            resto = paginas[p].split(etiqueta, 1)[1]
            if "Nota." not in resto:
                fallos.append(f"{tipo} {n} (página {p + 1}): la etiqueta y su «Nota.» caen en "
                              f"páginas distintas; la {tipo.lower()} está partida")
            if len(pags) > 1:
                avisos.append(f"{tipo} {n} aparece en varias páginas: {[q + 1 for q in pags]}")

    # 3: índice paginado
    indice = next((t for t in paginas[:4] if "Índice" in t), "")
    if not indice:
        fallos.append("no encuentro el índice en las primeras páginas")
    elif len(re.findall(r"\.{3,}\s*\d+", indice)) < 10:
        fallos.append("el índice no está paginado: hay que pasar actualizar.py por el .docx")

    # 4: borradores
    for marca in ("Pendiente.", "TODO", "XXX", "Lorem ipsum", "[completar]"):
        if marca in texto:
            fallos.append(f"queda un marcador de borrador en el texto: «{marca}»")

    # 5: numeración sin saltos y citada en el texto
    for tipo in ("tabla", "figura"):
        T = tipo.capitalize()
        vistas = sorted({int(m) for m in re.findall(rf"{T} (\d+)\n", texto)})
        if vistas and vistas != list(range(1, len(vistas) + 1)):
            fallos.append(f"la numeración de las {tipo}s tiene saltos: {vistas}")
        # Las tablas de los apéndices no se citan en la prosa: son el apéndice en sí.
        corte = texto.find("Apéndice A.")
        cuerpo_txt = texto[:corte] if corte > 0 else texto
        del_cuerpo = sorted({int(m) for m in re.findall(rf"{T} (\d+)\n", cuerpo_txt)})
        for n in del_cuerpo:
            if not re.search(rf"\b(la|las|ver|en la|y la) {tipo}s? {n}\b", cuerpo_txt, re.I):
                avisos.append(f"la {tipo} {n} no se cita en el texto")

    print(f"{PDF.name}: {doc.page_count} páginas")
    for a in avisos:
        print("  aviso :", a)
    for f in fallos:
        print("  FALLO :", f)
    if not fallos:
        print("  todo correcto" + (f" ({len(avisos)} avisos)" if avisos else ""))
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
