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

// `catalogoIdioma` y NO `catalogo`: este fichero se carga como script clásico junto a `tpv.js`,
// que declara su propio `let catalogo` (la carta) en el MISMO ámbito global. Dos `let` con el
// mismo nombre ahí no es una advertencia: es un SyntaxError que impide que `tpv.js` se ejecute
// ENTERO, así que el TPV se quedaba en blanco. Pasó de verdad el 01/01/2027, y no se vio antes
// porque la copia de pruebas de la LAN llevaba congelada desde septiembre, sin `i18n.js`.
let catalogoIdioma = {};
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

// La clave del catálogo está NORMALIZADA: sin espacios alrededor y con los blancos de dentro
// colapsados. Los textos de ayuda del HTML vienen partidos en varias líneas con la sangría de su
// etiqueta, y una clave con esos saltos dentro sería imposible de mantener: cualquiera que
// reindentara el HTML la rompería sin haber tocado un solo texto.
const normaliza = t => String(t).replace(/\s+/g, ' ').trim();

function traducir(texto) {
  const limpio = String(texto);
  if (catalogoIdioma[limpio]) return catalogoIdioma[limpio];
  const clave = normaliza(limpio);
  if (!clave || !catalogoIdioma[clave]) return limpio;
  // Se conservan los espacios y saltos de alrededor: en «Cantidad » el espacio separa del campo
  // que viene detrás, y quitarlo pegaría las dos cosas.
  const delante = limpio.match(/^\s*/)[0];
  const detras = limpio.match(/\s*$/)[0];
  return delante + catalogoIdioma[clave] + detras;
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
  // Un `<code>` o un `<script>` no se traducen por dentro. Lo que viene DETRÁS sí se traduce, y no
  // hace falta hacer nada para eso: en el DOM ese texto es un nodo hermano, así que el recorrido del
  // padre ya lo alcanza. (Aquí hubo un rato una llamada «para arreglarlo» que no arreglaba nada,
  // solo lo traducía dos veces. Lo que sí hacía falta era mirar el `.tail` en el EXTRACTOR de la
  // prueba, que es otro código y otro problema.)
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
  // El `<title>` vive en la cabecera, fuera del cuerpo, así que no lo alcanzaba el recorrido: la
  // pestaña del navegador se quedaba en castellano. Se traduce aparte, y solo él: el resto de la
  // cabecera son metadatos, no texto que lea nadie.
  if (raiz === document.body && document.title) {
    const puesto = traducir(document.title);
    if (puesto !== document.title) document.title = puesto;
  }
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
  catalogoIdioma = await cargarCatalogo(idiomaActual);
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
