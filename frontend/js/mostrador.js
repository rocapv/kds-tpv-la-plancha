// Pantalla de cliente: la cuenta en curso de una mesa, en el monitor de la barra (mejora 8).
//
// Solo lectura: no hay un solo botón que mande nada al servidor, y es a propósito. Esta pantalla
// está del lado del cliente, al alcance de cualquiera, así que no puede hacer nada más que mirar.
//
// Se refresca con el WebSocket público que ya existía para la pantalla de recogida. El
// temporizador de abajo es la red de seguridad: si el socket se cae con el monitor encendido toda
// la tarde, la cuenta tiene que seguir cuadrando sola.
const MESA = +new URLSearchParams(location.search).get('mesa') || 0;

async function cargar() {
  if (!MESA) {
    $('#mesa').textContent = 'Falta la mesa';
    $('#lineas').innerHTML = '<tr><td class="tenue">Abre esta pantalla con la mesa en la dirección, por ejemplo <code>/mostrador.html?mesa=3</code>.</td></tr>';
    return;
  }
  let d;
  try { d = await api(`/publico/mostrador/${MESA}`); }
  catch (e) {
    // Sin servidor no se inventa una cuenta: se dice que no hay datos. Una cuenta vieja en
    // pantalla es peor que ninguna, porque el cliente la lee como la de ahora.
    $('#lineas').innerHTML = `<tr><td class="tenue">Sin conexión con el servidor.</td></tr>`;
    return;
  }
  $('#local').textContent = d.local || 'Su cuenta';
  document.title = `Mesa ${d.mesa} · ${d.local || 'Su cuenta'}`;
  $('#mesa').textContent = `Mesa ${d.mesa}`;

  if (!d.abierta) {
    $('#lineas').innerHTML = '<tr><td class="tenue">Mesa libre. Bienvenido.</td></tr>';
    $('#totales').innerHTML = '';
    $('#pie').textContent = '';
    return;
  }
  $('#lineas').innerHTML = d.lineas.length
    ? `<tr><th>Ud.</th><th>Concepto</th><th>Importe</th></tr>` + d.lineas.map(l => `<tr>
        <td class="num">${l.cantidad}</td>
        <td>${esc(l.producto)}${l.modificadores.length
              ? `<br><small class="tenue">${esc(l.modificadores.join(', '))}</small>` : ''}</td>
        <td class="num">${euro(l.importe_cent)}</td></tr>`).join('')
    : '<tr><td class="tenue">Todavía no se ha pedido nada.</td></tr>';

  $('#totales').innerHTML = [
    `<span class="chip"><b>${euro(d.total_cent)}</b> total</span>`,
    ...(d.pagado_cent ? [`<span class="chip"><b>${euro(d.pagado_cent)}</b> pagado</span>`] : []),
    ...(d.pagado_cent ? [`<span class="chip chip-mal"><b>${euro(d.pendiente_cent)}</b> pendiente</span>`] : []),
  ].join('');
  $('#pie').textContent = d.pendiente_cent > 0
    ? 'Esta cuenta no es un documento fiscal: pida el ticket o la factura al pagar.'
    : 'Cuenta saldada. Gracias por su visita.';
}

function reloj() {
  $('#reloj').textContent = new Date().toLocaleTimeString('es-ES',
    { hour: '2-digit', minute: '2-digit' });
}

// El mismo socket público que la pantalla de recogida: cualquier aviso que llegue por ahí puede
// haber cambiado esta cuenta (una línea nueva, un cobro, una anulación), así que se vuelve a
// preguntar. El aviso dice «algo ha cambiado», nunca el dato: así un mensaje perdido no deja la
// pantalla mintiendo.
function conectar() {
  const ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://')
                           + location.host + '/ws/publico');
  ws.onmessage = () => cargar();
  ws.onopen = () => { $('#conexion').className = 'conexion ok'; cargar(); };
  ws.onclose = () => {
    $('#conexion').className = 'conexion mal';
    setTimeout(conectar, 4000);     // el monitor está todo el día: se reengancha solo
  };
}

reloj();
setInterval(reloj, 10000);
cargar();
setInterval(cargar, 30000);          // red de seguridad, por si el socket se queda mudo
if (MESA) conectar();
