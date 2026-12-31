// ── Identidad de esta pantalla (mejora 17) ──
// El testigo se graba una vez, al montar el monitor, y a partir de ahí esta pantalla entra sin PIN
// y sin sesión: es lo que evita que alguien tenga que teclear un PIN en la pared cada vez que se
// reinicia, que es como se acaba con el PIN en un papel pegado al marco.
//
// SE GRABA POR EL FRAGMENTO (`/kds.html#testigo=<64 hex>`) Y NO POR LA DIRECCIÓN, y esto es lo
// importante de todo este bloque: lo que va detrás de la almohadilla **no se le manda al
// servidor**. Antes iba como parámetro (`?testigo=…`) y eso lo metía en el registro de acceso de
// uvicorn —que arranca sin `--no-access-log`—, o sea en el diario de systemd: persistido y legible
// por cualquiera que lea ese diario o recoja un volcado. Y si alguien abría la dirección por
// `http://`, el secreto cruzaba la red en claro antes del salto a `https`. Quitarlo de la barra con
// `replaceState` limpiaba el historial del navegador, que era la mitad pequeña del problema.
const GUARDADO_TESTIGO = 'kds_testigo';

function tokenPantallaKds() {
  try { return localStorage.getItem(GUARDADO_TESTIGO) || null; } catch { return null; }
}

(function grabarTestigoDelFragmento() {
  const puesto = (new URLSearchParams(location.hash.replace(/^#/, '')).get('testigo') || '').trim();
  if (!/^[0-9a-f]{64}$/.test(puesto)) {
    // Un testigo en la DIRECCIÓN no se acepta, y además se avisa: si se aceptara «por comodidad»,
    // volvería el agujero del registro del servidor por la puerta de atrás.
    if (new URL(location.href).searchParams.get('testigo')) {
      console.warn('El testigo tiene que ir tras la almohadilla (#testigo=...), no como parámetro: '
                   + 'en la dirección queda apuntado en el registro del servidor.');
    }
    return;
  }
  try { localStorage.setItem(GUARDADO_TESTIGO, puesto); } catch { /* sin almacenamiento, no se graba */ }
  // Y fuera de la barra, que es lo que limpia el historial del navegador.
  history.replaceState(null, '', location.pathname + location.search);
})();

// KDS: pantalla de cocina por estación.
//   · clic en una línea        → la avanza un paso
//   · clic derecho / mantener  → la devuelve un paso
//   · botón grande             → avanza la comanda entera
//   · ↶ de la comanda          → deshace el último paso de esa comanda
//   · ↶ de la barra            → deshace lo último que se tocó en esta pantalla
//
// El repintado es incremental: solo se toca lo que ha cambiado. Si se rehiciera la pantalla
// entera en cada aviso, las comandas ya listas parpadearían cada vez que alguien avanza otra.
const params = new URLSearchParams(location.search);
const estacion = params.get('estacion') || '';      // una o varias, separadas por comas
const pantalla = params.get('pantalla') || '';      // fila de kds_pantallas (Ajustes)
const AVISO_MIN = 8, CRITICO_MIN = 15;
let sonido = false, desfase = 0, primeraCarga = true;
const tarjetas = new Map();          // pedido_id → {art, firma}
const historial = [];                // lo que se ha tocado desde esta pantalla, para deshacer

// Qué secciones de cocina mira esta pantalla ya no está escrito aquí: lo decide el encargado
// en Ajustes → Cocina. Esta barra se pinta con lo que haya dado de alta.
async function pintarPantallas() {
  const lista = await api('/kds-pantallas').catch(() => []);
  const actual = lista.find(p => p.clave === pantalla)
              || lista.find(p => p.estaciones === estacion)
              || (!pantalla && !estacion ? lista.find(p => !p.estaciones) : null);
  // `t()` es el catálogo (mejora 10). Aquí hace falta de verdad y no por gusto: estas tres líneas
  // se ejecutan DESPUÉS de que el catálogo haya hecho su pasada, así que pisaban el `<title>` y el
  // `<h1>` ya traducidos con texto en castellano. Era un caso feo: había una prueba en verde
  // diciendo que el título se traducía, y en esta pantalla no se traducía.
  const t = traducirTexto;      // `i18n.js` carga antes que esto en las cuatro pantallas
  const titulo = actual ? actual.nombre
                        : (estacion ? estacion.split(',').join(' + ') : t('Pase (todas)'));
  $('#titulo').textContent = t('KDS') + ' · ' + titulo;
  document.title = t('KDS') + ' ' + titulo;
  $('#estaciones').innerHTML = lista.map(p =>
    `<a href="?pantalla=${encodeURIComponent(p.clave)}" title="${esc(p.detalle)}">
       <button class="${p === actual ? 'activa' : ''}">${esc(p.icono)} ${esc(p.nombre)}</button></a>`).join(' ');
}

// El gemelo exacto del fallo que esta mejora presumía de haber cazado: «🔔 off» estaba en el
// catálogo y «🔔 on» no, así que en cuanto cocina activaba el sonido el botón volvía al castellano.
// El mismo botón, el otro estado. Las dos están ahora, y el repintado las pasa por el catálogo.
$('#b-sonido').onclick = () => { sonido = !sonido; $('#b-sonido').textContent = sonido ? '🔔 on' : '🔔 off'; if (sonido) pitido(); };
function pitido() {
  if (!sonido) return;
  const ctx = new AudioContext(), o = ctx.createOscillator(), g = ctx.createGain();
  o.frequency.value = 880; o.connect(g); g.connect(ctx.destination);
  g.gain.setValueAtTime(.2, ctx.currentTime); g.gain.exponentialRampToValueAtTime(.001, ctx.currentTime + .4);
  o.start(); o.stop(ctx.currentTime + .4);
}

// ── Acciones ──
const sufijoEstacion = pantalla ? '?pantalla=' + encodeURIComponent(pantalla)
                       : estacion ? '?estacion=' + encodeURIComponent(estacion) : '';

async function avanzarLinea(lid) {
  try {
    const r = await api('/lineas/' + lid, { method: 'PATCH', body: { estado: 'siguiente' } });
    apuntar({ que: 'linea', id: lid, estado: r.estado });
  } catch (e) { aviso(e.message, 'error'); }
}

async function retrocederLinea(lid) {
  try {
    const r = await api('/lineas/' + lid, { method: 'PATCH', body: { estado: 'anterior' } });
    // Concatenada, así que el observador del catálogo no la casaría entera: se pide el trozo fijo.
    aviso(traducirTexto('Deshecho: vuelve a «') + r.estado + '»', 'info');
  } catch (e) { aviso(e.message, 'error'); }
}

async function avanzarComanda(pid) {
  try {
    const r = await api(`/kds/pedido/${pid}/avanzar` + sufijoEstacion, { method: 'POST' });
    apuntar({ que: 'comanda', id: pid, estado: r.estado });
  } catch (e) { aviso(e.message, 'error'); }
}

async function retrocederComanda(pid) {
  try {
    const r = await api(`/kds/pedido/${pid}/retroceder` + sufijoEstacion, { method: 'POST' });
    aviso(`Deshecho «${r.deshecho}»: ${r.lineas} línea(s) vuelven a «${r.estado}»`, 'info');
  } catch (e) { aviso(e.message, 'error'); }
}

function apuntar(accion) {
  historial.push(accion);
  if (historial.length > 30) historial.shift();
  pintarDeshacer();
}

async function deshacerUltimo() {
  const ultimo = historial.pop();
  pintarDeshacer();
  if (!ultimo) return aviso('No hay nada que deshacer en esta pantalla', 'info');
  if (ultimo.que === 'linea') await retrocederLinea(ultimo.id);
  else await retrocederComanda(ultimo.id);
}

function pintarDeshacer() {
  const b = $('#b-deshacer');
  if (!b) return;
  b.disabled = !historial.length;
  b.title = historial.length
    // Se construye con el catálogo porque lleva un número dentro: una cadena interpolada no la
    // puede traducir la pasada del catálogo, que casa textos enteros. Y este título pisaba el que
    // el HTML sí traía traducido.
    ? `${traducirTexto('Deshacer')} (${historial.length})`
    : traducirTexto('Nada que deshacer');
}

// ── Pintado incremental ──
function firmaDe(c) {
  return c.lineas.map(firmaLinea).join('|') + '#' + c.mesa + c.cliente;
}

// En la cocina NO se pintan los alérgenos del producto (decisión de RocaPV, 28/09/2026). Son la
// lista de lo que lleva el plato según la carta, y eso es información para el CLIENTE: al
// cocinero le repetía sus propios ingredientes en cada tarjeta y le robaba sitio a lo que sí
// tiene que leer. Lo que la cocina necesita —«sin gluten», «alergia al sésamo»— no viaja en ese
// campo, viaja en la NOTA, y la nota se sigue viendo en rojo. Los alérgenos siguen estando en la
// carta del cliente, en el TPV, en el ticket y en la pantalla de protocolo.
//
// Una línea se repinta solo si cambia algo suyo. Antes la firma miraba nada más el estado,
// así que cambiar la cantidad o una nota no se veía hasta el siguiente cambio de estado.
function firmaLinea(l) {
  // Los modificadores entran en la firma: si no, cambiar «al punto» por «muy hecha» no
  // repintaría la tarjeta y la plancha seguiría leyendo lo de antes.
  return [l.id, l.estado, l.cantidad, l.producto, l.notas || '', l.estacion,
          (l.modificadores || []).map(m => m.nombre).join('|')].join('');
}

function pintarOperativas(lista) {
  const franja = $('#operativas');
  if (!franja) return;
  franja.hidden = !lista.length;
  // Lo de cocina primero: en el pase, «la 4 lleva 18 minutos en plancha» es accionable ahora
  // mismo, y «la 4 lleva dos horas abierta» es para quien cobra. Las dos se ven, en ese orden.
  const orden = { comanda_retrasada: 0, anulaciones: 1, mesa_eterna: 2 };
  franja.innerHTML = [...lista]
    .sort((a, b) => (orden[a.tipo] ?? 9) - (orden[b.tipo] ?? 9))
    .map(a => `<span class="aviso-op ${esc(a.tipo)}">${esc(a.texto)}</span>`).join('');
}

function htmlLinea(l) {
  // Lo elegido se pinta como la nota y con el mismo aviso: para la plancha, «sin cebolla» y
  // «sin gluten» son la misma clase de instrucción, y las dos tienen que saltar a la vista.
  const mods = (l.modificadores || []).map(m => m.nombre).join(', ');
  return `<b>${l.cantidad}×</b>
      <span>${esc(l.producto)}${mods ? `<span class="nota">⚠ ${esc(mods)}</span>` : ''}${l.notas ? `<span class="nota">⚠ ${esc(l.notas)}</span>` : ''}</span>
      <span class="est">${estacion.includes(',') || !estacion ? l.estacion + ' · ' : ''}${l.estado}</span>`;
}

// Repintado POR LÍNEA. Antes se hacía `ul.innerHTML = ...`, que rehacía todas las líneas de la
// comanda: parpadeaban todas al marcar una, y el <li> que tenías debajo del dedo desaparecía a
// media pulsación (se perdía el `dataset.larga` del mantener-para-deshacer).
function actualizarLineas(ul, c) {
  const previas = new Map();
  ul.querySelectorAll('[data-linea]').forEach(li => previas.set(li.dataset.linea, li));
  let anterior = null;
  c.lineas.forEach(l => {
    const clave = String(l.id), firma = firmaLinea(l);
    let li = previas.get(clave);
    if (!li) {
      li = document.createElement('li');
      li.dataset.linea = l.id;
      li.title = 'Clic: avanzar · clic derecho o mantener: deshacer';
      li.className = l.estado;
      li.dataset.firma = firma;
      li.innerHTML = htmlLinea(l);
    } else {
      previas.delete(clave);
      if (li.dataset.firma !== firma) {        // solo ESTA línea se toca
        if (li.className !== l.estado) li.className = l.estado;
        li.innerHTML = htmlLinea(l);
        li.dataset.firma = firma;
      }
    }
    // colocarla en su sitio solo si no lo está ya: mover un nodo que ya está bien
    // lo saca y lo vuelve a meter en el DOM, y eso reinicia sus animaciones.
    const esperada = anterior ? anterior.nextElementSibling : ul.firstElementChild;
    if (esperada !== li) ul.insertBefore(li, esperada);
    anterior = li;
  });
  previas.forEach(li => li.remove());          // líneas que ya no vienen
}

function etiquetaBump(c) {
  // Cuando todo está listo, el trabajo de cocina ha terminado: lo que falta es que alguien lo
  // lleve a la mesa, y eso lo confirma sala desde su pantalla. El botón se queda inerte porque
  // ofrecer «Servido» aquí era ofrecer algo que el servidor rechaza.
  if (c.lineas.every(l => l.estado === 'lista'))
    return { texto: 'En el pase · lo recoge sala', clase: 'hecha', inerte: true };
  if (c.lineas.some(l => l.estado === 'enviada')) return { texto: 'Empezar ▶', clase: 'primario' };
  return { texto: 'Listo ✓', clase: 'primario' };
}

function crearTarjeta(c, esNueva) {
  const art = document.createElement('article');
  art.className = 'comanda' + (esNueva ? ' nueva' : '');
  art.dataset.desde = c.desde;
  // La animación de entrada se corre UNA vez: si la clase se queda puesta, cualquier
  // reinserción futura la repetiría.
  if (esNueva) art.addEventListener('animationend', () => art.classList.remove('nueva'), { once: true });
  art.innerHTML = `
    <header>
      <span class="quien"></span>
      <span class="t">0:00</span>
      <button class="borrar" title="Anular este pedido entero">🗑</button>
    </header>
    <div class="meta"></div>
    <ul></ul>
    <div class="bump-grupo">
      <button class="bump"></button>
      <button class="deshacer" title="Me he adelantado: volver al paso anterior">↶</button>
    </div>`;
  // El deshacer va pegado al botón grande, en rojo: es el gesto de «le he dado sin querer».
  art.querySelector('.deshacer').onclick = e => { e.stopPropagation(); retrocederComanda(c.pedido_id); };
  art.querySelector('.borrar').onclick = async e => {
    e.stopPropagation();
    // El número de pedido va APARTE, no dentro de la frase. Dos motivos, y los dos son el mismo
    // fallo que ya se arregló en `tpv.js`: el catálogo casa textos enteros, así que una frase con un
    // `${...}` dentro no la puede traducir; y un `confirm` **no pasa nunca por el documento**, así
    // que el observador del catálogo tampoco lo alcanza. O se pide aquí, o esta pantalla se queda en
    // castellano para siempre y en silencio, que es justo lo que pasaba.
    if (!confirm(traducirTexto('¿Anular el pedido entero? Desaparece de todas las pantallas.')
                 + `\n\n#${c.pedido_id}`)) return;
    try { await api('/pedidos/' + c.pedido_id + '/anular', { method: 'POST' }); aviso('Pedido anulado', 'ok'); }
    catch (err) { aviso(err.message, 'error'); }
  };
  art.querySelector('.bump').onclick = () => avanzarComanda(c.pedido_id);
  art.querySelector('ul').addEventListener('click', e => {
    const li = e.target.closest('[data-linea]');
    if (li) avanzarLinea(+li.dataset.linea);
  });
  art.querySelector('ul').addEventListener('contextmenu', e => {
    const li = e.target.closest('[data-linea]');
    if (!li) return;
    e.preventDefault();
    retrocederLinea(+li.dataset.linea);
  });
  // Pulsación larga en táctil = deshacer esa línea
  let temporizador;
  art.querySelector('ul').addEventListener('pointerdown', e => {
    const li = e.target.closest('[data-linea]');
    if (!li) return;
    temporizador = setTimeout(() => {
      li.dataset.larga = '1';
      retrocederLinea(+li.dataset.linea);
    }, 600);
  });
  const soltar = e => {
    clearTimeout(temporizador);
    const li = e.target.closest?.('[data-linea]');
    if (li?.dataset.larga) setTimeout(() => delete li.dataset.larga, 0);   // no avanzar tras deshacer
  };
  art.querySelector('ul').addEventListener('pointerup', soltar);
  art.querySelector('ul').addEventListener('pointerleave', soltar);
  return art;
}

function ponerTexto(el, texto) {         // no reescribir lo que ya pone eso
  if (el && el.textContent !== texto) el.textContent = texto;
}

function actualizarTarjeta(art, c) {
  ponerTexto(art.querySelector('.quien'),
    c.tipo === 'llevar' ? '🛍 ' + (c.cliente || 'Llevar') : 'Mesa ' + c.mesa);
  ponerTexto(art.querySelector('.meta'), `#${c.pedido_id} · ${c.camarero}`);
  actualizarLineas(art.querySelector('ul'), c);
  const bump = art.querySelector('.bump');
  const { texto, clase, inerte } = etiquetaBump(c);
  ponerTexto(bump, texto);
  if (bump.className !== 'bump ' + clase) bump.className = 'bump ' + clase;
  bump.disabled = Boolean(inerte);
  art.dataset.desde = c.desde;
}

async function cargar() {
  const datos = await api('/kds' + sufijoEstacion);
  desfase = new Date(datos.ahora) - new Date();          // el reloj del servidor manda
  const cont = $('#kds');
  const vacio = cont.querySelector('.vacio');

  if (!datos.comandas.length) {
    tarjetas.clear();
    cont.innerHTML = '<div class="vacio">Sin comandas pendientes</div>';
    $('#contador').textContent = '';
    primeraCarga = false;
    return;
  }
  if (vacio) { vacio.remove(); tarjetas.clear(); }

  let nuevas = false;
  const vistos = new Set();
  datos.comandas.forEach(c => {
    vistos.add(c.pedido_id);
    const firma = firmaDe(c);
    let ficha = tarjetas.get(c.pedido_id);
    if (!ficha) {                                         // comanda que no estaba
      const esNueva = !primeraCarga;
      if (esNueva) nuevas = true;
      const art = crearTarjeta(c, esNueva);
      actualizarTarjeta(art, c);
      cont.appendChild(art);
      tarjetas.set(c.pedido_id, { art, firma });
      return;
    }
    if (ficha.firma !== firma) {                          // cambió: se retoca, no se recrea
      actualizarTarjeta(ficha.art, c);
      ficha.firma = firma;
    }
    // si no ha cambiado no se toca: así las comandas listas no parpadean
  });

  tarjetas.forEach((ficha, pid) => {                      // comandas que ya no están
    if (!vistos.has(pid)) { ficha.art.remove(); tarjetas.delete(pid); }
  });

  // El orden lo decide el servidor (más antigua primero), pero se mueve SOLO lo que está fuera
  // de sitio. Antes se hacía `appendChild` de todas las tarjetas en cada aviso: reinsertar un
  // nodo reinicia sus animaciones CSS, así que la comanda crítica (que parpadea) y la recién
  // entrada (que hace zoom) se reiniciaban cada vez que alguien marcaba algo en cualquier zona.
  let anterior = null;
  datos.comandas.forEach(c => {
    const art = tarjetas.get(c.pedido_id).art;
    const esperada = anterior ? anterior.nextElementSibling : cont.firstElementChild;
    if (esperada !== art) cont.insertBefore(art, esperada);
    anterior = art;
  });

  // Alertas operativas (mejora 9), las MISMAS que ve la sala y con los mismos números. En el pase
  // se pintan como una franja arriba y no como tarjetas: aquí dentro, cualquier cosa con forma de
  // comanda se lee como una comanda, y esto no lo es.
  pintarOperativas(datos.operativas || []);

  // La pantalla enseña las más viejas (se cocina por orden de llegada). Si la cocina va con
  // retraso hay más esperando, y callarlo sería mentir sobre el trabajo que queda.
  $('#contador').textContent = datos.esperando
    ? `${datos.comandas.length} comandas · ${datos.esperando} esperando`
    : `${datos.comandas.length} comandas`;
  let cola = cont.querySelector('.mas-cola');
  if (datos.esperando) {
    if (!cola) { cola = document.createElement('div'); cola.className = 'mas-cola'; }
    cola.textContent = `… y ${datos.esperando} comandas más esperando turno`;
    cont.appendChild(cola);                       // siempre la última
  } else if (cola) cola.remove();
  if (nuevas) pitido();
  primeraCarga = false;
  temporizadores();
}

function temporizadores() {
  const ahora = new Date(Date.now() + desfase);
  document.querySelectorAll('.comanda').forEach(c => {
    const seg = Math.max(0, Math.floor((ahora - new Date(c.dataset.desde)) / 1000));
    c.querySelector('.t').textContent = `${Math.floor(seg / 60)}:${String(seg % 60).padStart(2, '0')}`;
    c.classList.toggle('tarde', seg >= AVISO_MIN * 60 && seg < CRITICO_MIN * 60);
    c.classList.toggle('critica', seg >= CRITICO_MIN * 60);
  });
  $('#reloj').textContent = ahora.toLocaleTimeString('es-ES');
}
setInterval(temporizadores, 1000);

document.addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && e.key === 'z') { e.preventDefault(); deshacerUltimo(); }
});

exigirSesion(['cocina', 'encargado']).then(() => {
  pintarPantallas();
  $('#b-deshacer').onclick = deshacerUltimo;
  pintarDeshacer();
  conectarWS(ev => { if (['kds', 'listo', 'reconectado'].includes(ev.tipo)) cargar(); });
  cargar();
});
