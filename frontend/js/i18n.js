// Catálogo de idiomas y selector ES/VA (mejora 10).
//
// ── Por qué la clave es el texto en castellano y no un código ───────────────────────────────────
//
// Lo normal en estos catálogos es poner claves inventadas (`tpv.boton.cobrar`) y marcar cada
// etiqueta del HTML con ellas. Aquí no, y es una decisión, no pereza: **la mitad larga de lo que
// se lee en este TPV no está en el HTML, lo escribe el JavaScript** —los botones de cada mesa, los
// estados de las líneas, los avisos—, y marcar eso exigiría tocar cada `innerHTML` de cada
// pantalla. Con la cadena como clave, el catálogo cubre las dos cosas con el mismo fichero y sin
// tocar ni una plantilla.
//
// El precio que se paga es que dos sitios con el mismo texto en castellano no pueden tener
// traducciones distintas. En un TPV de bar, con un vocabulario de cien palabras, no ha pasado; si
// pasa, se desambigua añadiendo contexto al texto de origen.
//
// ── Qué se traduce y qué no ────────────────────────────────────────────────────────────────────
//
// Solo **coincidencias exactas** que estén en el catálogo. Esto es lo que lo hace seguro: los
// nombres de los productos, los de las mesas y los de los empleados vienen de la base de datos y
// no están en el catálogo, así que no se tocan nunca. Un traductor que adivinara haría daño el día
// que un bar tuviera un plato llamado «Total».
//
// Los números, los importes y las horas tampoco pasan por aquí: ya los formatea `comun.js` con
// `toLocaleString('es-ES')`, y en valenciano el formato es el mismo (coma decimal, punto de
// millar, euro detrás).
//
// ── Lo que queda en castellano ─────────────────────────────────────────────────────────────────
//
// Están traducidas `tpv`, `kds` y `carta`, que es lo que pedía el encargo. Las demás pantallas
// **quedan enganchadas**: cargan este fichero y el selector, así que en cuanto una cadena entra en
// `va.json` aparece traducida sin tocar más código. Mientras no esté, se ve en castellano, que es
// el comportamiento correcto: media pantalla traducida se lee peor que una entera en castellano.

const IDIOMAS = { es: 'Castellano', va: 'Valencià' };
const GUARDADO = 'kds_idioma';

let catalogo = {};
let idiomaActual = 'es';

function idiomaGuardado() {
  try {
    const puesto = localStorage.getItem(GUARDADO);
    return IDIOMAS[puesto] ? puesto : 'es';
  } catch {
    return 'es';           // navegador con el almacenamiento capado: castellano y a trabajar
  }
}

async function cargarCatalogo(idioma) {
  if (idioma === 'es') return {};            // el castellano es el original: no hay nada que mapear
  try {
    const r = await fetch(`/i18n/${idioma}.json`);
    if (!r.ok) throw new Error(r.status);
    return await r.json();
  } catch (e) {
    // Sin catálogo no se rompe la pantalla: se queda en castellano. Una pantalla de bar tiene que
    // levantar aunque falte un fichero estático.
    console.warn('No se ha podido cargar el catálogo de', idioma, e);
    return {};
  }
}

function traducir(texto) {
  const limpio = String(texto);
  const puesto = catalogo[limpio];
  if (puesto) return puesto;
  // Un texto con espacios alrededor («Cantidad ») se busca también sin ellos, y se devuelven los
  // espacios: así el catálogo no necesita una entrada por cada variante con espacios.
  const recortado = limpio.trim();
  if (recortado && catalogo[recortado]) {
    return limpio.replace(recortado, catalogo[recortado]);
  }
  return limpio;
}

// ── Pasada por el documento ────────────────────────────────────────────────────────────────────
const ATRIBUTOS = ['placeholder', 'title', 'aria-label'];
const NO_ENTRAR = new Set(['SCRIPT', 'STYLE', 'TEXTAREA', 'CODE', 'PRE']);

function traduceNodo(nodo) {
  if (nodo.nodeType === Node.TEXT_NODE) {
    const puesto = traducir(nodo.nodeValue);
    if (puesto !== nodo.nodeValue) nodo.nodeValue = puesto;
    return;
  }
  if (nodo.nodeType !== Node.ELEMENT_NODE || NO_ENTRAR.has(nodo.tagName)) return;
  for (const atributo of ATRIBUTOS) {
    const valor = nodo.getAttribute?.(atributo);
    if (valor) {
      const puesto = traducir(valor);
      if (puesto !== valor) nodo.setAttribute(atributo, puesto);
    }
  }
  // `value` solo en los botones: en un campo de texto es lo que ha escrito la persona.
  if (nodo.tagName === 'INPUT' && ['button', 'submit', 'reset'].includes(nodo.type) && nodo.value) {
    nodo.value = traducir(nodo.value);
  }
  for (const hijo of nodo.childNodes) traduceNodo(hijo);
}

/** Traduce lo que haya ahora en pantalla. Se puede llamar las veces que haga falta. */
function aplicarIdioma(raiz = document.body) {
  if (idiomaActual === 'es' || !raiz) return;
  traduceNodo(raiz);
}

// Las pantallas repintan solas y mucho (el KDS cada vez que cocina toca algo, el TPV con cada
// línea), y no se va a ir llamando a mano a `aplicarIdioma` detrás de cada `innerHTML`: eso es
// justo lo que se olvida. Un observador lo hace por nosotros. Se agrupan los cambios en un
// `requestAnimationFrame` para no traducir cincuenta veces durante un repintado.
let pendiente = false;
function vigilarRepintados() {
  if (idiomaActual === 'es') return;
  const observador = new MutationObserver(() => {
    if (pendiente) return;
    pendiente = true;
    requestAnimationFrame(() => {
      pendiente = false;
      observador.disconnect();
      aplicarIdioma();
      observador.observe(document.body, { childList: true, subtree: true, characterData: true });
    });
  });
  observador.observe(document.body, { childList: true, subtree: true, characterData: true });
}

// ── El selector ────────────────────────────────────────────────────────────────────────────────
function pintarSelector() {
  const sitio = document.querySelector('[data-idioma]') || document.querySelector('header.barra');
  if (!sitio || document.querySelector('#selector-idioma')) return;
  const sel = document.createElement('select');
  sel.id = 'selector-idioma';
  sel.title = 'Idioma';
  sel.className = 'selector-idioma';
  sel.innerHTML = Object.entries(IDIOMAS)
    .map(([c, n]) => `<option value="${c}"${c === idiomaActual ? ' selected' : ''}>${n}</option>`)
    .join('');
  sel.onchange = () => {
    try { localStorage.setItem(GUARDADO, sel.value); } catch { /* sin almacenamiento, no se recuerda */ }
    // Se recarga en vez de deshacer la traducción al vuelo: volver del valenciano al castellano
    // exigiría el catálogo al revés y saber qué se tradujo, y una recarga en un TPV de barra
    // cuesta menos que un error ahí. Lo que estaba a medias no se pierde: vive en el servidor.
    location.reload();
  };
  sitio.appendChild(sel);
}

async function arrancarIdioma() {
  idiomaActual = idiomaGuardado();
  document.documentElement.lang = idiomaActual === 'va' ? 'ca-ES-valencia' : 'es';
  catalogo = await cargarCatalogo(idiomaActual);
  aplicarIdioma();
  vigilarRepintados();
  pintarSelector();
}

// Se expone por si una pantalla quiere traducir un trozo que ha construido fuera del documento.
window.traducirTexto = traducir;
window.aplicarIdioma = aplicarIdioma;
window.idiomaActual = () => idiomaActual;

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', arrancarIdioma);
} else {
  arrancarIdioma();
}
