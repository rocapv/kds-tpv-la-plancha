// Utilidades compartidas por TPV, KDS e informe
const euro = c => (c / 100).toLocaleString('es-ES', { style: 'currency', currency: 'EUR' });
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));

// ── La plancha: avisa de que la pantalla está esperando al servidor ────────────────────
// Se enciende SOLO si la espera pasa de un cuarto de segundo: encenderlo en cada clic sería
// ruido, y lo que tiene que decir es «esto está tardando, no te has quedado colgado».
// El dibujo es una plancha calentándose: la barra se pone al rojo de un extremo al otro. Antes
// era un sable de luz, del decorado espacial, copiado de un efecto ajeno de CodePen; ahora es
// código propio entero y del oficio de la casa.
let enVuelo = 0, temporizadorPlancha = null;

function plancha() {
  let s = document.querySelector('#plancha-cargando');
  if (!s) {
    s = document.createElement('div');
    s.id = 'plancha-cargando';
    s.setAttribute('aria-hidden', 'true');       // es decorativo: lo que importa va en aria-busy
    s.innerHTML = '<span class="placa"></span><span class="brasa"></span><span class="rotulo">consultando…</span>';
    document.body.appendChild(s);
  }
  return s;
}

function esperando(cuantas) {
  enVuelo = Math.max(0, enVuelo + cuantas);
  document.body.setAttribute('aria-busy', enVuelo > 0 ? 'true' : 'false');
  if (enVuelo > 0) {
    if (!temporizadorPlancha) temporizadorPlancha = setTimeout(() => plancha().classList.add('encendido'), 250);
  } else {
    clearTimeout(temporizadorPlancha); temporizadorPlancha = null;
    plancha().classList.remove('encendido');
  }
}

// Llamada directa al servidor. `opciones.clave` es la clave de idempotencia: repetir una
// petición con la misma clave NO repite el trabajo, devuelve la respuesta de la primera vez.
// Por eso el TPV sin red puede reenviar sin miedo lo que apuntó mientras estaba caído.
async function apiRed(ruta, opciones = {}) {
  const cabeceras = { 'Content-Type': 'application/json' };
  const t = typeof tokenActual === 'function' ? tokenActual() : null;
  if (t) cabeceras.Authorization = 'Bearer ' + t;
  if (opciones.clave) cabeceras['Idempotency-Key'] = opciones.clave;
  // La mesa va en su propia cabecera: se puede estar sentado en una mesa Y tener cuenta, que son
  // dos cosas distintas. Las cabeceras que traiga quien llama se suman, no sustituyen.
  const v = typeof tokenVisita === 'function' ? tokenVisita() : null;
  if (v) cabeceras['X-Visita'] = v;
  // Y la pantalla de cocina, igual: el monitor de la plancha se identifica como APARATO, sin PIN
  // y sin sesión (mejora 17). Es la pantalla la que define `tokenPantallaKds`; aquí no se sabe
  // nada de ella, igual que no se sabe nada de la visita.
  const pk = typeof tokenPantallaKds === 'function' ? tokenPantallaKds() : null;
  if (pk) cabeceras['X-Pantalla-Kds'] = pk;
  Object.assign(cabeceras, opciones.headers || {});
  let r;
  esperando(+1);
  try {
    r = await fetch('/api' + ruta, {
      ...opciones,
      headers: cabeceras,
      body: opciones.body ? JSON.stringify(opciones.body) : undefined,
    });
  } catch (fallo) {
    // fetch solo falla así cuando no se ha llegado al servidor: wifi caído, servidor apagado.
    // Se marca para que quien sepa trabajar sin red (el TPV) lo distinga de un error suyo.
    const error = new Error('No hay conexión con el servidor');
    error.red = true;
    error.causa = fallo;
    throw error;
  } finally {
    esperando(-1);                 // pase lo que pase, el sable se apaga
  }
  const datos = await r.json().catch(() => ({}));
  if (!r.ok) {
    const error = new Error(datos.detail?.[0]?.msg || datos.detail || r.statusText);
    error.estado = r.status;
    if (r.status === 401 && typeof borrarSesion === 'function') borrarSesion();
    throw error;
  }
  return datos;
}

// Punto por el que pasan TODAS las pantallas. Si la pantalla ha cargado `sinred.js` (hoy solo
// el TPV), es él quien decide si la petición va al servidor o se apunta para luego.
async function api(ruta, opciones = {}) {
  return typeof sinRed === 'object' ? sinRed.llamar(ruta, opciones) : apiRed(ruta, opciones);
}

// WebSocket con reconexión automática; muestra el estado en #conexion.
//
// El punto verde tiene que decir la verdad: es lo único que mira la camarera para saber si lo que
// apunta llega a cocina. Antes se mandaba un «ping» cada 25 s SIN esperar respuesta —y el servidor
// no contestaba nada—, así que el estado solo cambiaba si el navegador lanzaba `onclose`. Cuando a
// la sala se le cae el wifi el TCP se queda colgado sin cerrarse: medido con la red cortada, 60 s
// y la pantalla seguía diciendo «Conectado». Ahora hay dos maneras de enterarse, y vale la primera
// que salte:
//   · el aviso `offline` del navegador, inmediato cuando se cae la red del aparato;
//   · el latido: el servidor contesta «pong» a cada «ping», y si pasan LATIDO_MUERTO sin oír NADA
//     se cierra el socket a mano para que `onclose` lo pinte en rojo y vuelva a intentarlo.
const LATIDO_CADA = 5000, LATIDO_MUERTO = 15000;

function conectarWS(alRecibir) {
  const marca = $('#conexion');
  const pintar = (clase, titulo) => marca && (marca.className = 'conexion ' + clase, marca.title = titulo);
  const abrir = () => {
    const t = typeof tokenActual === 'function' ? tokenActual() : null;
    const ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws' + (t ? '?token=' + encodeURIComponent(t) : ''));
    let ultimo = Date.now(), latido = null;
    // Sin este `clearInterval` cada reconexión dejaba un intervalo vivo apuntando a un socket
    // muerto: una tableta de todo el turno acababa con decenas.
    const parar = () => { clearInterval(latido); latido = null; };
    const darPorMuerta = () => { parar(); if (ws.readyState < 2) ws.close(); };
    const alCaerLaRed = () => darPorMuerta();

    ws.onopen = () => {
      ultimo = Date.now();
      pintar('ok', 'Conectado');
      latido = setInterval(() => {
        if (Date.now() - ultimo > LATIDO_MUERTO) return darPorMuerta();
        if (ws.readyState === 1) ws.send('ping');
      }, LATIDO_CADA);
      alRecibir({ tipo: 'reconectado' });
    };
    ws.onmessage = e => {
      ultimo = Date.now();                      // cualquier mensaje vale como señal de vida
      const ev = JSON.parse(e.data);
      if (ev.tipo === 'pong') return;           // solo servía para saber que la línea sigue ahí
      // cualquier trozo de pantalla puede escuchar el WS sin pelearse por la única devolución
      window.dispatchEvent(new CustomEvent('evento-ws', { detail: ev }));
      alRecibir(ev);
    };
    ws.onclose = () => {
      parar();
      removeEventListener('offline', alCaerLaRed);
      pintar('ko', 'Sin conexión');
      setTimeout(abrir, 2000);
    };
    addEventListener('offline', alCaerLaRed);
  };
  abrir();
}

function aviso(texto, tipo = 'info') {
  const d = document.createElement('div');
  d.className = 'toast ' + tipo;
  d.textContent = texto;
  document.body.appendChild(d);
  setTimeout(() => d.remove(), 3000);
}

function minutosDesde(fecha, ahora = new Date()) {
  return Math.floor((ahora - new Date(fecha)) / 60000);
}

// Rótulos de zona: en la base de datos el ENUM sigue siendo sala, terraza y barra, y aquí se
// les pone la mayúscula. El mapa se queda aunque ahora los nombres coincidan casi con la clave:
// es el único sitio donde cambiarlos, y el día que «sala» tenga que decir «Comedor de arriba»
// no hay que ir buscándolo por las pantallas. Antes decían «Comedor presurizado», «Mirador de la
// fractura» y «Atraque», que era el decorado; el camarero dice comedor, terraza y barra.
const ZONAS = { sala: 'Comedor', terraza: 'Terraza', barra: 'Barra' };
const zonaNombre = z => ZONAS[z] || z;

// ── El alto real de la barra de arriba ─────────────────────────────────────────────────
// El TPV y el tablón de recogida ocupan «la pantalla menos la barra», y la hoja de estilos
// suponía una barra de 60 px. En una tableta de 1024×600 la barra se parte en dos filas y
// mide el doble: el pie del ticket («Ticket / factura», «Anular») quedaba fuera de la vista.
// Se mide la barra de verdad y se le dice a la hoja de estilos cuánto ocupa.
(function altoDeLaBarra() {
  const medir = () => {
    const b = document.querySelector('header.barra');
    if (b) document.documentElement.style.setProperty('--barra-alto', b.offsetHeight + 'px');
  };
  const empezar = () => {
    medir();
    const b = document.querySelector('header.barra');
    if (b && 'ResizeObserver' in window) new ResizeObserver(medir).observe(b);
    else addEventListener('resize', medir);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', empezar);
  else empezar();
})();
