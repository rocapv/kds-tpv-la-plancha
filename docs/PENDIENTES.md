# Mejoras pendientes

De las diez propuestas el 21/09/2026 están hechas **las diez**: la **7** (carta editable), la
**4** (dividir cuenta y pago mixto), la **1** (sesiones con token y roles), la **2** (HTTPS), la
**8** (alérgenos en TPV y cocina), la **9** (pantalla de recogida), la **6** (copias
incrementales con restauración probada), la **10** (pruebas automáticas y despliegue), la **5**
(arqueo de caja y cierre Z) y la **3** (modo sin red en el TPV).

No queda ninguna pendiente de aquella lista. Lo que se vaya viendo a partir de ahora se apunta
aquí abajo.

## ⚡ LA FUENTE DE RASPA NO DA · 01/01/2027 — LEER ANTES DE CULPAR AL CÓDIGO

**La máquina del bar se queda sin tensión cuando se le carga.** Es lo primero que hay que saber
antes de diagnosticar nada en Raspa, porque se disfraza de todo lo demás.

Medido la noche del 01/01/2027:

- `dmesg` llevaba **189 `Undervoltage detected!`** en dos horas de encendido, el primero a los pocos
  segundos de arrancar.
- `vcgencmd get_throttled` → **`0x50000`**: ha habido subtensión y ha habido limitación desde el
  arranque. Temperatura 45 °C, o sea que **no es calor, es corriente**.
- Es un **Raspberry Pi 4 Model B Rev 1.4**: pide 5 V y 3 A de verdad, cable incluido.

De qué se disfraza, con los tres casos de esa noche:

1. **La suite murió dos veces en el mismo punto exacto**: cuatro líneas de barra de progreso (288
   pruebas) más 69 puntos, o sea sobre la **357 de 565**, con la misma `F` previa en la 184 las dos
   veces. Parecía una prueba que cuelga. No lo era: al proceso lo mata la máquina.
2. **`Read from remote host: Connection reset by peer`** en SSH, en el mismo instante. Parecía la
   red —que además da guerra en esta casa— y no lo era.
3. **Un reinicio** con el `merge` ya hecho y la suite a medias, que dejó el bar con el código de la
   rama, el esquema de septiembre y el frontal de septiembre.

Y una trampa encima: **el Pi no tiene reloj con pila**, así que después del corte arranca con la hora
vieja hasta que chrony la corrige. Mirando `who -b` y `date` a la vez se saca una hora de reinicio
que es falsa; esa noche salieron las 07:54 cuando eran las 20:50. **Antes de fechar nada en Raspa,
comprobar `date` contra otra máquina.**

Y otra: **el diario de systemd no es persistente** (`journalctl --list-boots` solo ve el arranque de
hoy, no hay `/var/log/journal`). Así que de cada caída no queda rastro, y los avisos que se escriben
en el journal —el de la firma, sin ir más lejos— se pierden en cada reinicio. Pendiente de decidir si
se activa, que en una tarjeta SD tiene su coste.

## Lo que sí quedó hecho esa noche (01/01/2027)

- **Despliegue rematado a mano**: 14 ampliaciones aplicadas y 26 selladas → `esquema_version` con 40
  filas (son 42 ficheros menos los dos de `A_MANO`, `01_schema.sql` y `02_seed.sql`; ahí se acaba la
  duda de «40 o 41» que quedó apuntada el 31/12). De 42 tablas a 51. Frontal publicado, 52 ficheros,
  con `parque.html`, `mostrador.html` e `i18n/`. Salud 200 local y por `servipass.pr1.es`. Los
  números del negocio, intactos: 6.083 pedidos, 19.099 líneas, 5.687 pagos, 881.918,70 €.
- **`actualizar.sh --forzar` arreglado**: no reaplicaba nada cuando no había commits nuevos, que es
  el único caso en el que alguien lo escribe. Ver el comentario en el propio guion.
- **Firma en marcha (mejora 14)**: clave `publica-kds` (ed25519) en la Pecera, `commit.gpgsign` en
  **este repositorio y no en el git global**, y la pública en `~/.config/kds/firmantes` de Raspa.
  Hasta esa noche no existía esa lista y `--firma` devolvía 1, así que **el bar habría rechazado
  todo commit futuro** sin que se notara: hoy no se veía porque no había nada nuevo que traer.

## Apuntado al cerrar la mejora 3

- **El certificado tiene que estar confiado en la tableta.** Sin instalarlo, el navegador se
  niega a registrar `sw.js` («An SSL certificate error occurred») y el TPV pierde la mitad del
  modo sin red: aguanta un corte con la pantalla abierta, pero no una recarga. Lo comprueba
  `deploy/qa_sinred.py`, que arranca el navegador haciendo de cuenta que ya está confiado.
- **Empezar el turno exige red**: el PIN lo valida el servidor. Una sesión ya abierta aguanta el
  corte, pero quien llega con la tableta recién arrancada y sin wifi no puede entrar.
- Sin red el TPV enseña la carta y las mesas **de la última vez que hubo servidor**. Si el
  encargado cambia un precio mientras una tableta está caída, esa tableta apunta el precio viejo;
  al reenviar manda el producto, y **el precio lo pone el servidor**.

## Abierto por internet (22/09/2026)

`home.pr1.es` sirve el TPV a todo el mundo, y el PIN sigue siendo de cuatro cifras **sin límite
de intentos**. En el primer minuto de exposición los registros ya recogieron sondas automáticas
pidiendo `/api/.env`, `/api/config` y `/api/settings`. Pendiente, por orden:

1. ~~Freno al `POST /api/login`: espera creciente y bloqueo temporal por IP.~~ — **hecho el
   31/12/2026**: `31_freno_acceso.sql` (umbrales en `ajustes`), el freno en `app/intentos.py` y
   `GET /api/seguridad/freno`. Cinco fallos seguidos empiezan a frenar (la espera dobla hasta un
   minuto) y doce bloquean un cuarto de hora, por dirección **y** por empleado; acertar borra la
   cuenta. La espera se niega con 429 y `Retry-After`, no se duerme, para no regalar un trabajador
   del servidor por cada intento. Queda en la auditoría de la mejora 2.
   - **El PIN se cierra a lo que venga de fuera** cuando el local entero acumula demasiados fallos
     de PIN (`freno_pin_fallos`, 40 en una hora). Era el agujero que el revisor encontró: un fallo
     de PIN no sabe a quién iba, así que por empleado no se puede contar, y contando solo por
     dirección quien tenga una lista de IP tiene doce intentos por cuarto de hora **y por cada
     una** — diez mil combinaciones de cuatro cifras en horas. Mientras dura el cierre, desde la
     red del local se sigue entrando con el PIN y desde fuera solo con número y contraseña.
     **Ojo**: si algún día hay que entrar con PIN desde fuera en mitad de un ataque, no se podrá.
   - **El precio de esto, dicho claro**: con bloqueo por empleado, quien sepa el número de alguien
     puede dejarlo fuera un cuarto de hora fallándole doce veces la contraseña. Es el inconveniente
     conocido de cualquier bloqueo de cuenta y se asume a cambio de que no se pueda probar a
     ciegas; **el PIN de barra sigue entrando mientras no se ataque a esa persona en concreto**.
     Si algún día molesta en servicio, lo que se toca es `freno_bloqueo_fallos`, no el mecanismo.
2. ~~Registro de intentos fallidos~~ — **hecho el 30/09**: `24_intentos_login.sql` (`empleado_intentos`,
   se guardan 30 días), `app/intentos.py`, `GET /api/seguridad/intentos` y la pestaña «Intentos de
   entrada» en `usuarios.html`: fallos por dirección, si vienen de la red del local o de internet,
   y quién entró después desde esa IP. Se apunta cada entrada, buena o mala, **nunca lo tecleado**.
3. ~~Contraseña larga obligatoria para los escalafones con gestión; el PIN, solo para la barra.~~
   **Aparcado el 30/09 por decisión de RocaPV**: esto no es una cantina de verdad, es un proyecto
   de clase, y los PIN de cuatro cifras (`1111`, `3333`, `9999`) son los que se usan para
   enseñarlo. No se toca. El mecanismo ya está hecho por si algún día hiciera falta —
   `POST /api/login` acepta número de empleado con contraseña además del PIN—, lo que no se hace
   es exigirlo. Ojo si alguna vez esto sirviera a clientes reales: entonces sí, y antes el punto 1.

## Rediseño de la interfaz (23/09/2026)

Hecho y medido (ver `deploy/_qa/gui/`). Lo que quedó apuntado de esa tanda, **resuelto el 30/09**:

- ~~Color de categoría en línea~~: `tpv.js` solo pasa `--c` y la hoja de estilos pone borde y
  tinte, con el texto del tema. Probado con una categoría `#ffff66` en noche y en día.
- ~~Pasada a 1024×600~~: `qa_gui.py` tiene el tamaño `tableta_barata` (táctil; `--tamanos` para
  elegir). Destapó que la barra se parte en dos filas y el pie del ticket del TPV quedaba fuera
  de la vista; `comun.js` mide ahora la barra real (`--barra-alto`). Informe en
  `deploy/_qa/gui/1024_oscuro/`.
- ~~Sale de la misma pasada: `cliente.html` se desborda en el móvil por la cabecera
  `barra-cliente`~~. Medido honesto (sin `is_mobile`, que reescala y lo disimula) eran 78 px de
  más: 484 px de contenido en 390. No era solo feo —el navegador ensancha el viewport para que
  quepa y **toda la página se desplaza**, así que el botón «Pedir» dejaba de estar donde se veía
  y el dedo caía en el plato de al lado. `flex-wrap` en la cabecera, los tres botones juntos en
  `.acciones` para que bajen de línea a la vez, y el `top: 60px` escrito a mano de las categorías
  sustituido por `--alto-barra`, que mide `cliente.js`. Cero desborde en las cuatro pantallas
  públicas, y sin zonas de toque ni contrastes por debajo del mínimo en los dos temas.

## QA completo del sitio (30/09/2026)

Pasada entera contra una instancia de usar y tirar (BD aparte, `127.0.0.1:8191`, copia del repo:
nada de esto tocó producción). Resultado final: 196 pruebas de `pytest`, `qa.py`, `qa_gui.py` en los
dos temas y los tres tamaños, `qa_cliente.py`, `qa_sinred.py` y `qa_ritmo.py`, **sin fallos**. Lo
que destapó, ya arreglado:

- ~~**La simulación de la demo se paraba en seco a los 2½ minutos.**~~ Lo peor de la tanda, porque
  la demo es lo que ve el tribunal: a los 2:30 dejaban de entrar pedidos, no se cocinaba y no se
  cobraba nada más (medido: 25 pedidos, **0 cobrados**, cola clavada en 25 durante cuatro minutos).
  Al añadir el paso «cocina → mesa» nadie actualizó `simulacion.py`: una comanda con todo en
  «lista» sigue saliendo en la pantalla de cocina —espera en el pase— pero avanzarla da 409, así
  que el bot cogía siempre la más antigua (justo la ya lista), se comía el 409 en cada vuelta y no
  avanzaba **ninguna**; la cocina no se vaciaba, la sala se frenaba por atasco y todo se detenía.
  Y **ningún bot recogía del pase**, que es el paso nuevo. Tres arreglos: `trabajo_de_cocina()`
  descarta lo que ya está listo, el bot de sala vacía el pase con `entregar_pedido` antes de sentar
  a nadie, y cada comanda de la tacada va en su propio `try` (un 409 tumbaba las demás). Vuelto a
  medir: **82 pedidos, 63 cobrados**, cola entre 4 y 10. Dos pruebas nuevas en `test_ritmo_bots.py`,
  comprobadas contra la lógica vieja para ver que fallan.
- El fallo lo delató `qa_ritmo.py`, pero su mensaje apuntaba a otro sitio («la cola crece sin
  parar»): esa comprobación compara la media de la segunda mitad con la de la primera, y una cola
  **clavada** en el techo también la dispara. Y los errores de los bots se guardaban en
  `ficha["ultimo"]`, que `qa_ritmo.py` no imprime: hubo que preguntar a `GET /api/simulacion` para
  ver el 409. Merece la pena que el informe saque el `ultimo` de cada bot cuando algo falla.

- ~~**El punto verde mentía.**~~ Es lo único que mira la camarera para saber si lo que apunta llega
  a cocina, y con la red cortada seguía verde **más de 60 s** (medido). Dos causas juntas: el
  «ping» de `comun.js` no esperaba respuesta y el `/ws` del servidor se lo comía sin contestar, así
  que el estado solo cambiaba si el navegador lanzaba `onclose`… y cuando se cae el wifi de la sala
  el TCP se queda colgado **sin cerrarse**. Ahora el servidor contesta `pong`, el cliente cierra el
  socket a mano si pasan 15 s sin oír nada, y además escucha el aviso `offline` del navegador.
  Vuelto a medir: se entera **al instante**. De paso, cada reconexión dejaba un `setInterval` vivo
  apuntando a un socket muerto; una tableta de todo el turno acababa con decenas.
- Cuidado al probar esto: `set_offline()` de Playwright **no cierra un socket ya abierto** ni corta
  su tráfico, así que una prueba que solo lo llame puede pasar sin comprobar nada. Los dos caminos
  se midieron por separado, porque el rápido tapa al otro: con el aviso `offline` puesto salta a
  **0 s**; anulando ese aviso y tirando el «ping» antes de que salga —que es el wifi asociado pero
  sin enlace de arriba— lo caza el latido a los **15 s**.

## Encargo del 29/09/2026: la app del cliente y la visión por cámara

RocaPV describió cinco cosas nuevas, especificadas en `PROPUESTA_APP_CLIENTE.md` y
`PROPUESTA_VISION_CCTV.md`. Estado al cerrar el día:

| Bloque | Estado |
|---|---|
| 4 · Reservas con pedido adelantado | **Hecho** (`7dd56bb`): `19_reservas.sql`, agenda `reservas.html`, reserva desde el móvil, 16 pruebas |
| — · Carta instalable y cuentas de cliente | **Hecho** (`e6bc059`, `d4c815d`) |
| 1 · QR de mesa rotativo (5-50 s, un solo uso) | **Hecho** (`4c8e047`, `e91fbf0`): `21_mesa_qr.sql`, `pantalla.html`, 17 pruebas |
| 2 · Pedido directo con filtro | **Hecho** (`b756858`): lo absurdo se para con el motivo escrito y sala corrige la cantidad, 14 pruebas |
| — · Paso cocina → mesa | **Hecho** (`89209e1`): cocina llega a «lista», la entrega la confirma sala desde el pase |
| 3 · Cuenta y pago desde la app | **Hecho** (`f837b44`): `/api/publico/visita/pagar` y `26_pago_app.sql`. Lo suyo o la mesa entera; de quién es el dinero lo dice el token, no el cuerpo; el método lo pone el servidor (`app`, que el arqueo no suma al efectivo); reintentar con la misma clave devuelve el mismo recibo. 16 pruebas |
| Visión por CCTV | **Sin construir, y bloqueada por lo de arriba** (ver nota). Sin reconocimiento facial y sin medir a nadie por su nombre: lo exige la ley. DPIA y cartel antes de la primera cámara |

**Reparto de trabajo (30/09, decisión de RocaPV): la visión por CCTV y el estudio de vídeo se
llevan en otro chat.** Y no son dos temas separados, por eso van juntos: la visión por cámara no se
puede construir a ciegas —hace falta metraje de gente comiendo en una mesa para tener con qué
probarla— y ese metraje es justo lo que produce el estudio de vídeo. Así que **la CCTV depende de
que el estudio sepa generar vídeo realista de gente comiendo**, y hasta entonces no hay nada que
programar aquí. Quien trabaje en este chat: no empieces ninguna de las dos, y no las cuentes como
pendientes propias.

Dos decisiones pendientes de RocaPV: qué son las pantallas de mesa (ESP32 con panel LED o
tableta; el QR ya lo dibuja el servidor, así que valen las dos) y si el pago de la app se queda en
simulacro o algún día cobra de verdad.

Sobre lo segundo, ahora que la ruta existe conviene dejarlo escrito sin adornos: **el pago desde
la app apunta el cobro, pero no mueve dinero.** Contabiliza igual que un cobro en barra —la cuenta
queda saldada y el pedido se cierra—, y eso es exactamente lo que hace falta para el proyecto y
para una demo. Si algún día tiene que cobrar de verdad, la pasarela entra en un solo sitio: entre
la comprobación del saldo y la llamada a `_registrar_pago()`, que es la que da el hecho por bueno.
Hasta que cobre de verdad, el método `app` en el arqueo hay que leerlo como «se lo llevó el
teléfono», no como dinero en la caja.

## Tres tareas encadenadas (29/09/2026)

1. **Grupo en la mesa** — **hecho** (`f6e66d8`): `23_comensales.sql`, popup con la rejilla del
   tamaño real de la mesa, lo que pide cada móvil nace a su nombre. Repartir es opcional.
2. **Cuenta comensal a comensal** — **hecho** (`21d1e77`, `6365440`): cada uno lo suyo o dividir,
   tickets individuales, `25_pago_comensal.sql`.
3. **Factura a petición** — **hecho** (`47f62ca`): `27_factura_a_peticion.sql` y `facturacion.py`,
   que es donde viven la numeración, el plazo y la regla de **o una por cabeza, o una de todos**.
   La pide el cliente desde la mesa (`/api/publico/visita/factura`), la de un cobro suelto la
   emite la sala (`/api/pagos/{id}/factura`) y quien lo deje puesto en su perfil la recibe con el
   propio pago. 23 pruebas.

Diseño de las tres en `PROPUESTA_GRUPOS_Y_FACTURACION.md`.

### Lo que la factura NO hace, dicho antes de que alguien lo suponga

- **No hay rectificativa.** Si una factura sale mal, hoy no hay manera de anularla desde la
  aplicación: habría que emitir una rectificativa (serie propia, referencia a la original) y eso
  no está construido. Mientras no exista, el freno está en su sitio: un cobro con factura ya no se
  puede borrar, así que nadie deja un número de la serie sin operación detrás.
- **No se envía por correo.** La factura se ve y se descarga en la pantalla del cliente; lo que la
  app dice cuando ya no puede emitirla es el teléfono y el correo del local, y el envío lo hace
  una persona. Mandarla desde el servidor pide un SMTP y un registro de envíos que no hay.
- **El IVA es uno para toda la carta** (`ajustes.iva_pct`). Con carta de comida y bebida alcohólica
  al 21 % esto no valdría: el tipo tendría que ir por producto. Queda escrito porque es el cambio
  que más cuesta descubrir tarde.

## Planning de mesas (30/09/2026)

**Hecho**: pestaña «Planning» en `reservas.html` (`js/planning.js`), según
`PROPUESTA_PLANNING_MESAS.md`. Una fila por mesa agrupada por zona, el día a escala con las horas
fuera de horario sombreadas y la línea de «ahora»; colores de estado de la agenda y marca de
pedido adelantado. Tocar abre la reserva con sus botones; arrastrar a otra fila la cambia de mesa
(la fila se pinta verde o roja antes de soltar, con la misma regla que el servidor); ↑/↓ hace lo
mismo con teclado; un hueco vacío abre el alta con esa mesa y esa hora. En el móvil se desplaza en
horizontal con la mesa fija. Lo único que tocó el servidor: `mesa_id` opcional en el alta de la
sala (internet lo ignora) y `sentados` en `/api/mesas`. 6 pruebas en `test_planning.py`.

- Queda por probar **con el dedo en una tableta de verdad**: el arrastre táctil está escrito con
  eventos de puntero y `touch-action: pan-x`, pero solo se ha probado con ratón en Chromium.
- Si la duración de las reservas deja de ser única, la barra y el solape tienen que pasar a mirar
  la de cada reserva (lo avisa la propuesta).

## Instalación reproducible y certificado (31/12/2026, mejoras 15 y 16)

Hecho: `deploy/entorno.sh` es el único sitio donde se declaran rutas, usuario, puertos y nombres;
las unidades de systemd, la configuración de nginx y la SQL de alta de la base son plantillas con
marcas `@algo@` que sustituye `instalar.sh`. Y `deploy/certificado.sh` genera una CA propia del
local y el certificado del servidor firmado por ella, con las instrucciones de instalación en la
tableta. Lo que quedó fuera, dicho antes de que alguien lo suponga:

- **Los vhosts de Apache de Raspa siguen literales a propósito**: `raspa/000-default.conf`,
  `raspa/home.pr1.es*.conf` y `raspa/kds-pruebas.conf` se instalan a mano sobre un servidor que
  comparten Jellyfin, el Director y todo lo demás que vive ahí, y `actualizar.sh` solo avisa de
  que han cambiado. Volverlos plantilla multiplicaría la probabilidad de que alguien copiara a
  `/etc/apache2` un fichero con `@PUERTO_API@` sin sustituir, que es peor fallo que una ruta
  escrita a mano. Si algún día se empaquetan, van por el mismo camino que la de nginx.
- **`deploy/pruebas_en_raspa.sh` solo copia `backend` y `frontend`**, así que en el árbol donde
  corren las pruebas no hay `deploy/`: `test_despliegue.py` y `test_certificado.py` se saltan
  enteros (lo dice el motivo del skip) salvo que se copie también esa carpeta. Mientras no lo
  haga el propio guion, hay que copiarla a mano al directorio de pruebas. El guion no es de esta
  mejora, así que aquí queda apuntado y no tocado.
- **`cortafuegos.sh`, `copia.sh`, `restaurar.sh` y `raspa/actualizar.sh` no cargan `entorno.sh`**:
  siguen leyendo sus propias variables (`KDS_RED`, `$HOME/copias/...`). Son de otras mejoras y se
  tocan desde ahí; el día que lo hagan, lo suyo es cargar `entorno.sh` y borrar sus valores por
  defecto. El caso que más importa es `actualizar.sh`, que lleva escritos `/var/www/kds_pruebas`
  (hay `KDS_WEB_PRUEBAS` para eso) y `sudo systemctl restart kds-tpv`: con un `KDS_PREFIJO`
  distinto reiniciaría **otro** servicio, o ninguno. Mientras no cargue `entorno.sh`, cambiar el
  prefijo en una máquina que use el temporizador de actualización exige tocar también ese guion.
- **`backend/sql/22_pedido_cliente.sql` no es idempotente**: al reaplicarlo sobre una base que ya
  lo tiene da `ERROR 1826 Duplicate CHECK constraint name 'chk_solicitud_cantidad'`. No rompe la
  instalación —`instalar.sh` lo avisa y sigue, y `raspa/migrar.sh` no lo repite porque lleva la
  cuenta en la tabla `migraciones`—, pero contradice la regla escrita en el propio `migrar.sh` de
  que las ampliaciones se puedan volver a pasar. Se arregla con `DROP CONSTRAINT IF EXISTS` antes
  del `ADD CONSTRAINT`, o pasando la comprobación a la definición de la columna.
- **La CA propia no tiene revocación.** Si la clave `ca-key.pem` se perdiera, la única salida es
  `--rehacer-ca` y volver a instalar la CA en cada tableta: no hay CRL ni OCSP, que para una
  decena de dispositivos en una red local no compensa montar. Por eso la clave de la CA se queda
  en el servidor con permisos 600 y **nunca** se copia a un dispositivo: lo que viaja es `ca.crt`.
- **El camino de Let's Encrypt está preparado, no andado**: `certificado.sh --letsencrypt` enlaza
  el certificado si `/etc/letsencrypt/live/<dominio>` ya existe, y si no, dice exactamente qué
  falta (complemento de DNS, credenciales, la orden de `certbot certonly` por DNS-01 y el gancho
  de renovación). No llama a ningún ACME ni guarda ninguna credencial: eso es dar de alta un
  dominio, y hoy no hay ninguno para el TPV.

## Huella de las facturas: lo que queda fuera (31/12/2026, mejora 1)

La cadena sella cada factura con SHA-256 de sus campos obligatorios más la huella de la anterior, con
la fórmula oficial de la AEAT (v0.1.2, 27/08/2024), y `GET /api/facturas/cadena` señala la primera
rotura. Lo que **no** hace, y conviene que nadie lo suponga:

- **No se remite nada a la AEAT.** Esto es la cadena y el registro, no el envío. Falta el registro de
  alta en XML, el QR tributario de la factura impresa y el alta del sistema informático de
  facturación. El laboratorio de `docs/reto1` tiene el XML y el QR hechos a mano; portarlos es
  trabajo, no investigación.
- **Las facturas anteriores a la migración se quedan sin huella**, a propósito: sellarlas hoy
  afirmaría una integridad que entonces no existía, y encadenarlas obligaría a resellar las de
  después. La verificación las cuenta aparte y dice desde qué factura empieza la cadena. En una
  instalación nueva son cero.
- **No hay factura rectificativa**, que sigue siendo la única salida cuando una factura emitida está
  mal (ya estaba apuntado más abajo). Con la cadena puesta esto importa más, no menos: ahora
  corregir una factura a mano se nota, y lo que hay que ofrecer en su lugar todavía no existe.
- **El importe con uno o con dos decimales da huellas distintas y las dos son válidas** para la AEAT.
  Aquí se emite siempre con dos. Comprobar la huella de un registro hecho por otro sistema obligaría
  a probar las dos formas.

## Auditoría: lo que queda fuera (31/12/2026, mejora 2)

El registro de auditoría (`30_auditoria.sql`, `app/auditoria.py`) apunta anulación de línea,
anulación de pedido, cobro deshecho, movimiento de caja borrado, cambio de precio, cambio de rol o
escalafón y baja de producto o de empleado. **No apunta descuentos ni invitaciones, porque no
existen**: en todo el código no hay campo ni ruta para rebajar el precio de una línea ni para
invitar a una mesa (el precio de la línea lo congela el servidor desde el producto y no se puede
tocar después). Auditar una operación inexistente sería dejar código muerto, así que queda apuntado
aquí: **el día que se construya el descuento, el apunte entra en el mismo sitio donde se escriba el
precio de la línea**, con `auditoria.apuntar(u, "descuento_aplicado", "lineas_pedido", lid, …)`.

Lo más cerca que hay hoy de «invitar» es anular la línea o el pedido entero, y eso sí se apunta con
su importe, que es justo lo que hay que poder mirar al cuadrar un turno.

**Y el apunte no es atómico**, dicho sin adornos porque la primera versión de la cabecera de
`auditoria.py` daba a entender que sí. `db.q()` abre su propia conexión y confirma al salir, así que
cuando se llama a `apuntar()` la operación ya está confirmada: si fallara el INSERT del apunte, el
dato se habría ido sin dejar renglón. No se traga el error —la petición termina en 500 y alguien se
entera—, pero eso no es atomicidad. **Lo que falta**: pasar la operación y su apunte por una misma
`conn()`, lo que significa reescribir los doce sitios que hoy usan `q()` suelto. La ventana real es
una caída de MariaDB justo entre el UPDATE y el INSERT: estrecha, pero existe.

**Y el apunte no es atómico**, dicho sin adornos porque la primera versión de la cabecera de
`auditoria.py` daba a entender que sí. `db.q()` abre su propia conexión y confirma al salir, así que
cuando se llama a `apuntar()` la operación ya está confirmada: si fallara el INSERT del apunte, el
dato se habría ido sin dejar renglón. No se traga el error —la petición termina en 500 y alguien se
entera—, pero eso no es atomicidad. **Lo que falta**: pasar la operación y su apunte por una misma
`conn()`, lo que significa reescribir los doce sitios que hoy usan `q()` suelto. La ventana real es
una caída de MariaDB justo entre el UPDATE y el INSERT: estrecha, pero existe.

**Y el apunte no es atómico**, dicho sin adornos porque la primera versión de la cabecera de
`auditoria.py` daba a entender que sí. `db.q()` abre su propia conexión y confirma al salir, así que
cuando se llama a `apuntar()` la operación ya está confirmada: si fallara el INSERT del apunte, el
dato se habría ido sin dejar renglón. No se traga el error —la petición termina en 500 y alguien se
entera—, pero eso no es atomicidad. **Lo que falta**: pasar la operación y su apunte por una misma
`conn()`, lo que significa reescribir los doce sitios que hoy usan `q()` suelto. La ventana real es
una caída de MariaDB justo entre el UPDATE y el INSERT: estrecha, pero existe.

## Copia cifrada y fuera: lo comprobado y lo que no (31/12/2026, mejora 3)

`deploy/qa_copias.sh` hace la ida y vuelta completa contra Raspa y pasa: la copia sale cifrada (no
queda ni un byte en claro en el equipo), no se puede leer sin la privada —ni a ojo, ni con `zcat`,
ni con otra clave privada—, llega al destino de fuera, vuelve, se descifra y el volcado es idéntico
byte a byte al de la base; y la restauración entera cuadra en filas, en dinero y en la huella de las
facturas. Al terminar borra la base de prueba y el directorio.

**Lo que no está comprobado con una ejecución de verdad: el envío por SSH.** `KDS_COPIA_FUERA` admite
dos formas, `usuario@maquina:ruta` (tar por la tubería de SSH) y una ruta del sistema de ficheros
(otro disco o un NAS montado). La prueba ejercita la segunda de punta a punta; la primera no, porque
Raspa no puede abrir SSH contra sí misma (`roca@localhost: Permission denied (publickey)`) y mandar
una copia de prueba a otra máquina se sale de lo autorizado. Queda, pues, con la sintaxis revisada y
sin recorrer. **Antes de ponerlo en un local, hacer una copia a mano al destino real y restaurarla**:
es una línea de `tar | ssh`, pero no está medida.

Tres fallos propios que encontró el revisor y que ya están arreglados, porque el tipo de fallo se
repite y conviene tenerlo escrito: `restaurar.sh real` hacía el `DROP DATABASE` **antes** de
comprobar que podía descifrar (base vacía y copia sin abrir); un incremental ilegible se contaba
como aplicado y la restauración salía «CORRECTA»; y los dos `rm -rf` del guion de pruebas se
montaban con una variable de entorno sin mirar qué había dentro.

Lo que sigue sin cubrir:

- **Generar un incremental cifrado de verdad.** `qa_copias.sh` prueba que un incremental ilegible no
  se cuela, pero no llama a `copia.sh incremental`, porque eso hace `FLUSH BINARY LOGS` en el
  servidor y aquí el servidor es el de producción. Para medirlo hace falta una MariaDB de usar y
  tirar con `log_bin` propio.
- **Las unidades de la copia ya las genera el instalador** (31/12/2026, por la tarde). Están en
  `UNIDADES_USUARIO` y en `UNIDADES_SISTEMA` de `deploy/instalar.sh`, con variante propia en
  `deploy/raspa/` para las tres de servicio —la de sistema necesita `User=`— y el temporizador
  compartido, que es idéntico en las dos máquinas. El instalador las habilita y falla si no puede.

  Esto estuvo roto **tres meses y por tres motivos independientes**, y los tres hacían falta para
  que la copia no se hiciera; arreglar uno solo no habría bastado, así que van escritos:

  1. **El instalador no las conocía.** Las plantillas existían, `README.md` documentaba los tres
     temporizadores como si estuvieran puestos, y esta misma nota avisaba de que faltaba añadirlas.
     Nadie las generaba, así que `systemctl is-enabled kds-copia-completa.timer` decía `not-found`.
  2. **`ExecStart` apuntaba al guion a pelo**, y los guiones de `deploy/` están en git con modo
     100644, sin bit de ejecución. La unidad falla con «Permission denied» nada más instalarse;
     `systemd-analyze verify` lo canta sin arrancarla siquiera. Ahora llevan `/bin/bash` delante,
     como `kds-actualiza.service`, que es la única de este proyecto que lleva desde septiembre
     arrancando bien en Raspa.
  3. **En Raspa `log_bin` está a 0** (`SELECT @@log_bin` → 0, comprobado el 31/12). La incremental
     sale con código 2, y la completa del repositorio usa `--master-data=2`, que **exige** registro
     binario: habría fallado también. Encenderlo pide tocar `my.cnf` y **reiniciar MariaDB**, y
     `kds-tpv.service` tiene `Requires=mariadb.service`, o sea que el TPV se cae un momento. Con el
     local cerrado y avisando, no a media tarde.

- **Lo que hay puesto HOY en el bar no es esto**, y conviene no confundirlo: mientras la rama siga
  sin desplegar, en Raspa corre `~/.local/bin/kds-copia-bar` con la unidad de sistema
  `kds-copia-bar.timer`, **diaria a las 05:30**. Vive fuera del repositorio a propósito, porque
  `deploy/raspa/actualizar.sh` aborta si `git status --porcelain` devuelve algo: un fichero
  parcheado dentro de `~/kds_tpv` dejaría al bar sin actualizaciones automáticas. Hace volcado
  `--single-transaction`, lo **verifica restaurándolo** en `kds_tpv_test_verifica` y lo duplica a
  `/mnt/extern4tb/copias_kds`, que es otro disco físico. No cifra: eso lo hace `deploy/copia.sh`
  con clave pública, y es el motivo de desplegarlo. El día que la rama entre y `log_bin` esté
  encendido, manda `deploy/copia.sh` y **este apaño se retira**; los nombres no chocan a propósito.

- **Es diaria y no semanal por una razón**: sin `log_bin` no hay incrementales que cubran los días
  de en medio, así que «semanal» querría decir perder hasta siete días de servicio. Cuesta 364 KB.

- **Generar un incremental cifrado de verdad.** `qa_copias.sh` prueba que un incremental ilegible no
  se cuela, pero no llama a `copia.sh incremental`, porque eso hace `FLUSH BINARY LOGS` en el
  servidor y aquí el servidor es el de producción. Para medirlo hace falta una MariaDB de usar y
  tirar con `log_bin` propio.

Tres cosas más que conviene saber:

- **Si se pierde la clave privada, las copias no valen nada.** Es el precio de que no viva en el
  equipo del bar. `copia.sh claves` lo dice al crearla y pide guardarla en dos sitios distintos.
- `copia.sh estado` avisa mientras la privada siga en el equipo, que es el fallo típico: crear el
  par y no llegar a sacarla de allí.
- **El envío manda siempre todo el directorio, no solo lo nuevo.** Con la incremental cada hora de
  servicio, eso reenvía también las cuatro completas que ya estaban allí. Se ha dejado así a
  propósito: mandar solo lo que falta exige llevar la cuenta de lo ya enviado, y una copia de
  seguridad que deja de mandar en silencio por un fallo en esa cuenta es mucho peor que una que
  manda de más. Si algún día el enlace lo nota (una completa son cientos de KB), lo que hay que
  hacer es usar `rsync`, que salta solo lo que no ha cambiado, y comprobarlo con `qa_copias.sh`.

## `GET /api/ajustes` sirve la tabla entera a cualquiera con sesión (31/12/2026)

Anotado al hacer el bloque 2 y **no arreglado a propósito**: no es de ese bloque y tocarlo de paso
significaría revisar todas las pantallas que lo leen.

`ver_ajustes()` pide solo `Depends(usuario)`, así que **cualquier sesión válida se lleva los
sesenta y pico ajustes del local**: la cocina, la pantalla de recogida y cualquiera que haya
entrado con un PIN de cuatro cifras. Dentro van, entre otras cosas, los umbrales del freno del
acceso (`freno_*`, o sea el mapa de cuántos intentos hacen falta para que salte), el NIF del
emisor, los topes de pedido desde el móvil del cliente y los datos de alta de la pasarela
(`pasarela_comercio`, `pasarela_terminal`). No hay contraseñas —la clave de firma de la pasarela se
sacó a una variable de entorno justamente por esto— pero sigue siendo más de lo que necesita una
pantalla de cocina para pintar tarjetas.

**Lo que hay que hacer**: que el endpoint devuelva solo lo que cada rol necesita (las pantallas
usan `iva_pct`, `local_*`, `aviso_min`, `critico_min` y poco más) y dejar la tabla entera para
gestión. No es una línea: hay que mirar qué lee cada pantalla antes de recortar, porque quitar de
más deja el TPV pintando mal y sin avisar.

## Bloque 6: lo que queda fuera (31/12/2026, mejoras 19 y 20)

**Migraciones con versión (mejora 19).** Hecho el aplicador, la huella y las pruebas sobre base vacía
y sobre base ya migrada. Lo que queda:

- **No deshace, y no lo va a hacer.** Una migración que borra una columna no se puede deshacer sin
  inventarse los datos; lo que hay para volver atrás es la copia de la mejora 3. Está dicho en el
  módulo, pero conviene que esté también aquí: si alguien espera un «bajar una versión», no existe.
- **La tabla vieja `migraciones` se queda ahí.** No estorba —el aplicador importa sus filas y no la
  vuelve a mirar— pero son dos tablas diciendo lo mismo, y la primera vez que alguien la vea se va a
  preguntar cuál manda. Borrarla es una migración de una línea; no se hace ahora porque es el único
  registro de cuándo se aplicó cada cosa en el local que está en marcha.
- **El número 11 sigue duplicado.** Convivir con ello es lo correcto, pero el día que haya un
  `esquema_version` con cien filas convendría poder decir «el esquema está en la versión N», y con un
  número repetido eso no se puede decir sin elegir una convención. Hoy la respuesta honesta es «estos
  son los ficheros aplicados», que es lo que da el aplicador.
- **Las huellas de las que ya estaban puestas se SELLAN, y eso no verifica el pasado.** Las
  veintiséis filas que vienen de la tabla vieja entraban con `huella = NULL` —«aplicada antes de que
  hubiera huellas»— y así se quedaban: **no se podían verificar nunca**, o sea que toda la serie
  01…27, la que el bar ya tiene puesta, se podía editar eternamente sin que saltara nada. Justo las
  más antiguas, que son las que más tiempo han tenido para que alguien las toque, y no es teórico:
  `22_pedido_cliente.sql` se editó el 31/12. Desde ese día la primera pasada que aplica las sella con
  el contenido de ese momento. Lo que hay que tener claro, y por eso está escrito aquí y en el
  módulo: **el sello marca un punto de partida, no comprueba el pasado**. Si una de esas ya se había
  editado entre el día que se aplicó y el del sello, el sello da esa diferencia por buena; esa
  información se perdió cuando se editó sin huella y no hay forma honesta de recuperarla. Lo que sí
  queda cerrado es de ahí en adelante, que es el motivo entero de la mejora. Las filas selladas lo
  dicen en su columna `notas`, así que una sellada no se confunde con una aplicada por el aplicador.

**`main.py` troceado (mejora 20).** De **4.083 líneas a 223** (el `main.py` del commit padre,
`bfceaac`, tiene 4.083; las «4.074» que se dijeron en el mensaje del commit son el conteo de antes de
ese commit, y «219» no era el conteo de nada), con la tabla de rutas idéntica. Sobre el número de
rutas: contadas la noche del 31/12 con el mismo guion sobre un `git archive` de HEAD y sobre el árbol
de trabajo salen **183**, iguales las dos; las «184» del mensaje de `e8d9c62` no se reproducen. Lo
que sostenía aquella comprobación —que trocear no cambia ni una ruta— sí se reproduce exacto, que es
lo que importaba. Lo que queda:

- **La cabecera de imports se copió tal cual a los nueve módulos**, así que algunos importan lo que no
  usan. Es ruido, no un fallo, y limpiarlo a mano en nueve ficheros habría sido la parte con más
  riesgo de todo el movimiento: se hace de un tirón cuando haya un linter en el flujo (mejora 18),
  que es quien debe decir qué sobra. **Lo que sí se ha quitado ya son las nueve importaciones
  cruzadas**: los siete `rutas_*.py`, `nucleo.py` y `modelos.py` llevaban `from . import
  rutas_seguridad` y ninguno lo usaba —`rutas_seguridad.<algo>` solo aparece en `main.py`—. Se
  quitaron porque la frase que decía que no había importaciones cruzadas era **falsa**: las había, y
  el guion del troceo no las vio porque miraba USOS de nombres compartidos y no importaciones. Que no
  hubiera ciclo era suerte de que `rutas_seguridad` no importe a nadie, no diseño.
- **`rutas_sala.py` son 900 líneas y `rutas_cliente.py` 747.** El encargo era `main.py`, y está
  cumplido, pero esos dos piden otro corte: «la sala» mezcla el plano del local con las reservas, que
  son dos cosas distintas.
- **El orden importa en DOS sitios, no en uno, y ahora hay prueba.** El primero es el de los
  `include_router`: `rutas_seguridad` va primero porque `/api/facturas/cadena` tiene que registrarse
  antes que `/api/facturas/{fid}`. Al trocear se coló justo ese error —ocho pruebas en rojo— y de ahí
  salió `test_rutas.py`, que detecta cualquier ruta literal tapada por una parametrizada. Esa prueba
  es más valiosa que el troceo. El segundo **no es del orden de los routers sino de DENTRO de un
  fichero**: en `rutas_sala.py`, `/api/publico/reservas/huecos` (línea 703) tiene que quedar antes que
  `/api/publico/reservas/{token}` (línea 737) o «huecos» llega como testigo de reserva. Hoy aguanta
  porque el troceo respetó el orden relativo de las definiciones. **Ojo con el corte que propone el
  punto de arriba**: partir `rutas_sala.py` en «plano» y «reservas» es exactamente el movimiento que
  puede separar esas dos rutas en routers distintos y romperlo. Queda dicho en las dos puntas, aquí y
  en el propio `rutas_sala.py`.

## Anotado en el arreglo del 31/12 (tarde)

- **La frase sobre `app/vision.py` que escribí en un mensaje de commit es FALSA.** Dije que al dejar
  el entorno sin los paquetes del sistema se empezaría a ejercitar la rama de respaldo de ese módulo
  (la del `except ImportError` de `PIL`). No es así: **`pillow` entra igual en el entorno hermético
  porque es dependencia transitiva de `python-escpos`**, así que `from PIL import Image` sigue
  funcionando y ese `except` sigue sin pisarse nunca. No reescribo el commit; queda corregido aquí.
  Y de paso, lo que sí falta: **no hay ni una prueba de `vision.py` en toda la suite**, ni de la rama
  buena ni de la de respaldo.
- **Un entorno de pruebas viejo no se recrea.** `[ -x .venv/bin/python ] || python3 -m venv .venv`
  deja intacto el que ya exista, así que quien reutilice un directorio de antes —`pruebas_mejoras_kds`
  es el caso— sigue arrastrando el entorno creado con `--system-site-packages` sin enterarse, y
  creyendo que corre hermético. Se cierra mirando `include-system-site-packages` en `pyvenv.cfg` y
  rehaciendo el entorno si dice `true`.
- **Una ruta latente del testigo de pantalla a la base en claro.** El middleware de idempotencia
  guarda el **cuerpo entero** de cualquier respuesta 2xx durante tres días cuando la petición trae
  `Idempotency-Key`, y `POST /api/kds/monitores` devuelve `{"secreto": "<64 hex>"}`. Hoy no ocurre
  porque `ajustes.html` no carga `sinred.js`, pero `sinred.js` genera clave para **toda** escritura
  que pase por él: el día que ajustes lo cargue, los testigos vuelven a la base en claro y el
  resumen de `kds_dispositivos` deja de servir para nada. Se cierra con una línea en el middleware,
  justo antes de guardar:
  `if request.url.path == "/api/kds/monitores": cuerpo = b'{"guardado":"sin el secreto"}'`
  (o una lista de rutas excluidas, que es lo que acabará haciendo falta).
- **Otra frase mía que corregir, también de un mensaje de commit** (`64e89c7`): dice «15 cadenas más
  al catálogo (147 en total), 7 pruebas nuevas, **y una clave fuera**: `(incluye de la mesa)`». Lo de
  las 15 y las 147 es exacto; lo de «una clave fuera» no, porque esa clave **nunca llegó a
  commitearse** —la metí y la quitó la propia prueba de claves muertas dentro de la misma sesión de
  trabajo—, así que el catálogo pasó de 132 a 147 sin quitar nada. Sobra esa frase.
- **Las claves-fragmento del catálogo, antes de meter un tercer idioma.** `'Cobrar (faltan'` es una
  clave con un paréntesis sin cerrar y el `)` concatenado en el código; igual `'⚠ Alérgenos:'` y
  `'Variantes de'`. Funcionan en valenciano porque comparte el orden de la frase con el castellano,
  pero **congelan ese orden** y quien traduzca no ve dónde sigue la frase. Lo correcto son claves con
  hueco (`Cobrar (faltan {importe})`) y un formateador de dos líneas, que además permitiría que la
  red de la prueba vigilase también lo interpolado, que hoy queda fuera a propósito. No bloquea nada
  mientras los idiomas sean dos y hermanos.

## Anotado en la sexta ronda de revisión (31/12, noche)

- **Dos entradas del catálogo de idiomas no casaban nunca en marcha, y las pruebas las daban por
  buenas.** Eran las que llevaban `\n` dentro de la clave: `«¿Por qué? El cliente lo verá en su
  teléfono.\n\n»` y `«¿Cómo paga?\n\n1 efectivo · 2 tarjeta · 3 bizum»`. El motivo es fino y vale la
  pena dejarlo escrito porque puede repetirse: **la prueba compara el código fuente y el navegador
  compara el texto**. En el fuente, `'\n'` son dos caracteres —barra y ene— y en el catálogo había
  exactamente esos dos, así que casaban y la prueba se ponía verde; en marcha, `traducirTexto` recibe
  un salto de línea de verdad, que no estaba en el catálogo, y devolvía la cadena sin traducir. Dos
  traducciones al valenciano escritas y pagadas que no se veían jamás. Arreglado sacando los saltos
  fuera de la cadena (`traducirTexto('¿Cómo paga?') + '\n\n' + …`) y vigilado con
  `test_ninguna_clave_del_catalogo_lleva_una_secuencia_de_escape`.
- **Quedan tres diálogos con el dato dentro de la frase, en pantallas todavía sin traducir**:
  `js/arqueo.js` (el cierre del día), `js/plano.js` (el nombre de un elemento del plano) y
  `usuarios.html` (el alta de empleado). No son un fallo hoy —esas pantallas están en castellano a
  propósito, «enganchadas pero sin traducir»— pero **el día que se traduzcan hay que arreglarlos
  primero**, porque un `confirm`/`prompt` no pasa por el documento y el observador del catálogo no
  los alcanza: se quedarían en castellano en silencio, que es justo lo que pasaba en `kds.js`. La
  prueba que lo vigila (`test_ningun_dialogo_arma_el_mensaje_con_texto_interpolado`) solo mira hoy
  `tpv.js`, `kds.js` y `carta.html`; al traducir una pantalla, se añade a esa lista.

## Antes del primer despliegue de verdad (31/12/2026) — LEER

Tres cosas que harán tropezar el primer `desplegar.sh` en Raspa, y ninguna es un fallo del código:
es que el guion y la máquina no se conocen todavía.

> **NO SE LANZAN LOS GUIONES DE `~/kds_tpv/deploy/` EN RASPA.** Ese árbol está en el commit
> `30515df`, de septiembre, no en la rama: allí `instalar.sh` tiene 55 líneas en vez de 146,
> `copia.sh` 108 en vez de 314 y **`entorno.sh` ni existe**. El 31/12/2026 a las 20:07 lancé allí
> un `instalar.sh --entorno`, que en la rama solo imprime lo que resuelve y se calla; la versión de
> septiembre no conoce ese argumento, se lo comió y **aplicó las migraciones 03 a 24 sobre la base
> de producción del bar**, con el local abierto. No hubo daño —las migraciones no llevan `DROP`,
> `TRUNCATE` ni `DELETE`, los `INSERT` o eran `IGNORE` o chocaron con la clave primaria, la tabla
> `migraciones` siguió con 26 filas y los recuentos y los 878.823,85 € cobrados cuadraron después—,
> pero varias tablas se reconstruyeron por `ALTER` en horario de servicio y eso pudo haber salido
> caro. La regla que queda: **lo que se ejecute contra la máquina del bar se genera en la Pecera y
> se sube**, o se comprueba antes con `git -C ~/kds_tpv log --oneline -1` qué versión hay allí.



1. ~~**`desplegar.sh` reinicia unidades de usuario que en Raspa no existen, y comprueba la salud en
   un 8443 donde no escucha nadie.**~~ — **arreglado el 31/12/2026 por la tarde** (`4005897`). El
   guion ya carga `entorno.sh` y **le pregunta a systemd** en qué ámbito está en vez de suponerlo:
   si existe la unidad de usuario es «usuario» (uvicorn pone el TLS en `KDS_PUERTO_HTTPS`), y si no,
   si existe la de sistema es «sistema» (uvicorn en claro en `KDS_PUERTO_API` con un servidor web
   delante). Según eso elige unidades, `systemctl` y URL de salud, y si no hay ninguna aborta
   diciendo que lo que falta es instalar el servicio.
   **Y el 8443 en Raspa ya no es un pendiente, es una decisión** (RocaPV, 31/12/2026): allí el TLS
   lo termina Apache con el certificado de Let's Encrypt de `servipass.pr1.es` y hay UNA sola
   instancia. Montar las unidades de usuario habría pedido que el usuario de la aplicación pudiera
   leer la clave privada de Let's Encrypt —hoy solo de root— y cifrar dos veces en una Raspberry.
   Quien instale esto en una máquina sin servidor web delante sigue teniendo el otro camino.
2. **La puerta de integración continua necesita `KDS_CI_REPO`** y o bien `gh` con sesión o bien
   `KDS_CI_TOKEN`. Sin eso contesta `desconocido` y el despliegue se niega, que es lo correcto —ante
   la duda no se despliega— pero significa que el primer intento se para ahí. Salida de emergencia
   documentada: `KDS_SIN_CI=1`, que lo dice por pantalla.
3. **El flujo de integración continua no se ha ejecutado nunca.** Su primera ejecución hay que
   mirarla; lo más probable es que pida un ajuste en el paso de MariaDB.

## Cómo queda Raspa el 31/12/2026 por la noche — LEER ANTES DE TOCARLA

Esto no está en el repositorio porque es configuración de UNA máquina, y por eso se escribe aquí:
mañana nadie lo reconstruye mirando el código. Lo único que sí entra es
`deploy/raspa/60-kds-binlog.cnf`, para que el día que haya otra máquina no se adivine.

- **El TPV sale por `servipass.pr1.es` y solo desde la red local.** Tres capas, y hay que tocar las
  tres a conciencia para reabrir: el nombre apunta en OVH a **192.168.1.100** (patrón de esta casa
  para «solo LAN», igual que `redpill` y `tobe`), el vhost lleva `Require ip 192.168.1.0/24`, y
  `KDS_REDES` en la unidad vuelve a `127.0.0.0/8,192.168.1.0/24`. Del 22/09 al 31/12 estuvo abierto
  a internet por `home.pr1.es`, que ya **no** lo sirve: ahí solo quedan el túnel del 443 y
  `/videos`.
- **Por la IP pelada no sale nada** (403). Antes ServiPass era el sitio POR DEFECTO de la máquina,
  porque el DocumentRoot de `000-default.conf` es `/var/www/html`, que es el frontal del TPV.
- **Dos trampas de ese cambio, por si alguien repite la faena:**
  - El acceso se DENIEGA, no se mueve el DocumentRoot: **tres certificados de esa máquina renuevan
    con webroot `/var/www/html`** y moverlo los habría dejado sin renovar dentro de dos meses **sin
    dar un solo error el día del cambio**.
  - `/api/` se deniega explícitamente en vez de borrar el bloque, porque `director-ocr.conf`
    declara un `<Location /api/>` **fuera de todo vhost**: sin ese `Require all denied`, el `/api`
    de la IP pelada y el de `home.pr1.es` habrían pasado a ser la API del OCR del Director. Habría
    cerrado una puerta abriendo otra.
- **Certificado de Let's Encrypt por DNS-01** (el nombre no es alcanzable desde internet, así que
  HTTP-01 no sirve), con los ganchos de OVH que ya usaba `redpill.pr1.es`. **Renovación probada en
  seco**: es lo que lo hace operativo y no un alta puntual.
- **`log_bin` encendido**, que era una de las tres razones de que el bar no tuviera copias.
  Configuración en `deploy/raspa/60-kds-binlog.cnf`, aplicada a mano en
  `/etc/mysql/mariadb.conf.d/`. **Esa MariaDB la comparten otros proyectos de la máquina**, así que
  las opciones van acotadas: siete días y 100 MB por fichero.
- ⚠️ **Y la trampa que encender `log_bin` trae de regalo**, que conviene saber antes de encenderlo
  en ninguna otra parte: con el registro binario activo, MariaDB **exige SUPER para crear
  disparadores**, y `30_auditoria.sql` crea disparadores. El usuario de la aplicación no tiene SUPER
  ni debe tenerlo (es un privilegio GLOBAL en un servidor compartido), así que al encenderlo las
  migraciones empezaron a fallar con `ERROR 1419` y el despliegue se habría deshecho entero. Se
  arregla con `log_bin_trust_function_creators = 1`, que aquí es seguro porque `binlog_format` es
  **ROW** —se guarda la fila resultante, no la sentencia— y no hay réplica ninguna.
- **El usuario de la aplicación no podía leer los registros binarios**, que es lo que necesita la
  copia incremental. Concedidos `BINLOG MONITOR` y `RELOAD`, y una **ACL de lectura solo para él**
  sobre `/var/log/mysql`, en vez de meterlo en el grupo `mysql`, que le habría dado de propina lo
  que no necesita.
- **El venv de producción es hermético** (`include-system-site-packages = false`) y `actualizar.sh`
  corre la suite dentro de él. Las dependencias de prueba se instalaron a mano el 31/12 para
  desbloquear el despliegue (`lxml`), y el guion ya se ha arreglado para instalarlas él.

## Pruebas flojas detectadas y no tocadas (31/12/2026)

No son de ningún bloque de los que se han trabajado, así que **no se han tocado**: quedan apuntadas
para quien las arregle, porque las tres aprueban sin comprobar lo que dicen comprobar.

- `test_tope_pantallas.py:37` (`test_recogida_tambien_tiene_tope`) **no siembra ni un pedido**, así
  que su aserción es `len([]) <= 24`: no puede fallar nunca, ni aunque el tope desapareciera.
- `test_tope_pantallas.py:25` y `test_almacen.py:118` tienen **aserciones ramificadas** que aprueban
  con cualquiera de los dos resultados posibles. Una prueba que acepta las dos respuestas no mide.

## Para la mejora 19, que la va a encontrar sucia

Lo que hay que saber antes de escribir el aplicador con versión en la base, comprobado el 31/12:

- `01_schema.sql`, `02_seed.sql` y `22_pedido_cliente.sql` **fallan si se aplican dos veces** (el
  primero empieza con `DROP TABLE`; el último tiene un `ADD CONSTRAINT` sin `IF NOT EXISTS`). El
  aplicador tiene que saber que los dos primeros no se aplican nunca de forma automática, que es lo
  que ya hace `deploy/raspa/migrar.sh`.
- **El número 11 está duplicado**: `11_carta_completa.sql` y `11_cliente.sql`, las dos aplicadas en
  septiembre. O sea que la serie **nace sucia** y un aplicador que ordene por número y dé por hecho
  que el número es único se va a encontrar con eso el primer día. Ordenar por nombre de fichero
  completo, como hace el migrador actual, lo sortea; conviene dejarlo dicho en el código nuevo.
- Y una corrección de algo que escribí mal en un mensaje de commit: dije que `37_impresion.sql`
  «vuelve a su estado aplicado» tras sacarle dos claves. **No es byte a byte** el fichero de
  `55c15a4` —cambia un comentario y se añaden veinte líneas de explicación—; lo que es idéntico es
  el SQL ejecutable, que es lo que importaba, pero la frase estaba mal dicha. Mismo caso en
  `4972edd`, que editó `29_huella_facturas.sql`. Ninguna de las dos está aplicada en ningún sitio: la
  tabla `migraciones` del local termina en `27_factura_a_peticion.sql`.

## Bloque 5: lo que queda fuera (31/12/2026, mejoras 17 y 18)

**Pantallas de cocina emparejadas (mejora 17).** Hecho el emparejamiento, el alta desde ajustes y la
revocación. Lo que queda:

- **El interruptor `kds_exige_testigo` viene apagado**, y encenderlo es el último paso de la
  instalación, no el primero: con él encendido una pantalla sin emparejar deja de ver comandas, así
  que encenderlo antes de haber dado de alta los monitores deja la cocina a ciegas en mitad de un
  servicio. El orden es dar de alta, grabar el testigo, comprobar que ven las comandas y entonces
  encender. **Mientras está apagado el testigo ya funciona** —una pantalla con testigo entra sin
  PIN, que es la mitad útil— y lo único que no hace es ser obligatorio. En el local que hay en
  marcha está sin encender: hay que hacerlo a mano cuando se puedan emparejar los monitores.
- **El testigo se graba a mano**, abriendo una dirección una vez en esa pantalla. Las pantallas de
  mesa (`21_mesa_qr.sql`) tienen un emparejamiento por código de un solo uso, que es bastante mejor:
  se podría reusar aquí y que la pantalla pidiera su testigo sola la primera vez.
- **El testigo vive en el almacenamiento del navegador.** Si alguien le borra los datos al navegador
  de esa tableta, hay que volver a grabarlo. Para una pantalla atornillada a la pared no es grave,
  pero conviene saberlo antes de que pase un domingo por la noche.
- **La página `/kds.html` se sigue sirviendo a cualquiera**; lo que está cerrado son las comandas.
  Cerrar también la página no añade seguridad —lo que importa son los datos— pero sí evitaría la
  confusión de ver una pantalla vacía sin saber por qué.

**Integración continua (mejora 18).** El flujo está escrito y la puerta del despliegue, probada de
arriba abajo con un `gh` de mentira. Pero hay que decir lo que no está:

- **El flujo no se ha ejecutado nunca de verdad.** Para eso hay que subir, y este trabajo no sube
  nada. Lo que se ha comprobado es que es YAML válido, que los pasos llaman a los comandos de verdad
  del proyecto y que no le falta ninguna de las piezas que la suite necesita para arrancar: MariaDB
  instalada en la propia máquina (no un contenedor de servicio, porque `conftest.py` habla por
  socket UNIX y no por TCP), el usuario del sistema autenticado por socket, los dos ficheros de
  requisitos y `PYTHONNOUSERSITE`. **La primera ejecución de verdad hay que mirarla**, y lo más
  probable es que haga falta un ajuste en el paso de MariaDB.
- **La puerta necesita saber a qué repositorio preguntar**: `KDS_CI_REPO` y o bien `gh` con sesión o
  bien `KDS_CI_TOKEN`. Sin eso, `ci_estado.sh` contesta `desconocido` y `desplegar.sh` se niega, que
  es lo correcto —ante la duda no se despliega— pero significa que **el primer despliegue tras esto
  fallará** en cualquier máquina donde no se haya configurado. Para un local sin internet está
  `KDS_SIN_CI=1`, que salta la puerta diciéndolo por pantalla.
- La suite tarda un cuarto de hora en Raspa; en el flujo irá más rápido, pero conviene vigilar el
  gasto si el repositorio es privado.

## Medido, no supuesto (31/12/2026)

Dos cosas que se señalaron como sospechosas y que había que **medir antes de tocar**. Se midieron.
Las dos salen bien, así que no se ha cambiado nada: queda aquí el número para que el día que alguien
vuelva a sospechar no tenga que repetir el trabajo.

**Las consultas de las alertas operativas, con un año de servicio dentro.** Base desechable con
200.000 pedidos y 400.000 líneas (un local que despache 550 comandas al día durante un año), en
Raspa:

| consulta | `EXPLAIN` | tiempo (3 pasadas) |
|---|---|---|
| comandas retrasadas | `p` por `ix_estado`, `l` por `pedido_id`; temporary + filesort | 13,6 / 13,9 / 4,5 ms |
| mesas eternas | `p` por `ix_estado`, la vista como derivada lateral | 6,6 / 13,0 / 5,1 ms |

La sospecha era el `TIMESTAMPDIFF(..., NOW()) >= %s` del `WHERE`, que no es sargable. Y es cierto que
no lo es, **pero da igual**: delante va `p.estado = 'abierto'`, que sí usa índice, y lo que crece sin
parar en estas tablas son las filas de pedidos COBRADOS, que ese índice deja fuera. El
`TIMESTAMPDIFF` se evalúa sobre las mesas abiertas ahora mismo, que en un bar son menos de treinta
hasta en Nochevieja. Por eso los tiempos no se mueven al meterle un año de datos. El día que esto
deje de cumplirse será porque alguien añada una alerta sobre pedidos cerrados, y entonces sí hará
falta una columna calculada o un índice distinto.

**La pasada del catálogo de idiomas en cada repintado.** Banco con el marcado real de una pantalla de
cocina llena —40 comandas, 4 líneas cada una, 1.250 nodos—, con el `i18n.js` de verdad y el catálogo
valenciano cargado: **1,4–1,8 ms por pasada completa**, en la Pecera. El observador agrupa los
cambios de cada repintado en un solo `requestAnimationFrame`, así que es **una** pasada por
repintado, no una por cada `innerHTML`.

El aviso honesto: ese número es de un equipo de sobremesa. Una tableta de hace ocho años va del orden
de cinco a diez veces más lenta, o sea **7-18 ms por repintado**, que sigue entrando de sobra en un
fotograma de 60 Hz pero ya no es gratis. No se ha medido en una tableta porque en el proyecto no hay
ninguna a mano; si alguna vez se nota, lo barato es acotar el observador al contenedor que repinta
(`#kds`) en vez de a `document.body`.

## Bloque 3: lo que queda fuera (31/12/2026, mejoras 9 y 10)

**Alertas operativas (mejora 9).** Se calculan al preguntar y se pintan; **no se manda nada a
nadie**: ni correo, ni mensaje al móvil, ni apunte en `avisos_empleado`. Es deliberado —un aviso que
se guarda hay que marcarlo como visto, y un aviso que hay que marcar como visto acaba con doscientos
sin leer— pero deja un hueco real: **si nadie está mirando la pantalla, nadie se entera**. Para una
cocina con pantalla encendida vale; para un local donde el encargado no está delante, haría falta
que la alerta saliera del local, y eso es un proyecto aparte (a quién, por dónde y con qué silencio
nocturno). Lo que sí sería barato: un sonido en el pase cuando entra una alerta nueva, reusando el
que ya tiene el KDS para las comandas.

Lo otro que falta es **el histórico**: hoy una alerta desaparece en cuanto deja de ser verdad, así
que no se puede responder a «cuántas veces pasó esto la semana pasada». Los datos están —la
auditoría guarda las anulaciones y `lineas_pedido` las marcas de tiempo—, falta la consulta.

**Valenciano (mejora 10).** El catálogo cubre las cadenas de las tres pantallas del encargo (`tpv`,
`kds`, `carta`) y las demás quedan enganchadas: en cuanto una cadena entra en `va.json` aparece
traducida sin tocar código. Lo que falta:

- Las cadenas de **las otras dieciséis pantallas** siguen en castellano. Casi todo es trabajo de
  traducción —se añaden a `va.json` y ya—, pero no todo: `cliente.js` reescribe el título de su
  pestaña con texto construido en JavaScript (`'Carta · ' + nombre`), y eso pisa lo que hubiera
  traducido el catálogo. Cuando le toque el turno, esa línea tiene que pasar por `traducirTexto`,
  como ya hacen las de `kds.js`. La prueba del título solo vigila las tres pantallas del encargo.
- **Lo que viene de la base de datos no se traduce**, y no debe: nombres de productos, de mesas, de
  categorías y de alérgenos. Una carta bilingüe de verdad necesitaría una columna por idioma en
  `productos` y `categorias`, que es una mejora en sí misma.
- **No hay plurales ni géneros**: el catálogo es cadena a cadena. En valenciano y en castellano los
  textos de este TPV no los necesitan (se evitó escribir «1 mesa / 2 mesas» en el catálogo), pero el
  día que haga falta, el formato se queda corto.
- **Dos sitios con el mismo texto en castellano no pueden tener traducciones distintas**, porque la
  clave ES el texto de origen. Con un vocabulario de cien palabras no ha pasado; si pasa, se
  desambigua cambiando el texto de origen, y hay una prueba que avisa si un producto de la carta se
  llama igual que una cadena del catálogo.
- El valenciano lo he escrito yo siguiendo la norma de l'AVL: **conviene que lo lea alguien que lo
  hable** antes de enseñárselo a un cliente.

## Bloque 2: lo que queda fuera (31/12/2026, mejoras 5 a 8)

**Modificadores (mejora 5).** La elección está en el TPV, que es lo que pedía el encargo. Lo que
queda:

- **Hay TRES pantallas que crean líneas y no saben preguntar por los modificadores**, no una: el
  pedido desde el móvil del cliente (`POST /api/publico/visita/pedido`), aceptar una petición de la
  sala (`POST /api/solicitudes/{sid}/aceptar`) y la comanda anticipada de una reserva
  (`POST /api/reservas/{id}/soltar`). Ninguna de las tres puede ya **colar una línea inválida en
  silencio**: si el plato exige elegir, las tres rechazan con un mensaje que dice qué falta y desde
  dónde (`modificadores.exigir_que_no_haga_falta_elegir`). Lo que queda es que **pregunten**, y son
  tres interfaces distintas: la app del cliente, el diálogo de aceptar petición del TPV y el
  formulario de reserva.
  Mientras tanto, el «Punto de la carne» que siembra `36_modificadores.sql` va con `minimo = 0` y no
  con 1. **El día que pregunten, pasa a 1 con un UPDATE de una línea.**

  Y una advertencia, porque aquí decía justo lo contrario y era falso: **hoy no conviene poner un
  mínimo a 1 en un producto que se venda por esas tres vías.** No es que «solo se pueda tomar desde
  el TPV»; es que en la reserva ese plato se queda fuera de la comanda con un aviso a la sala (no
  entra en cocina), en el móvil y en la petición de sala la operación se rechaza entera, y en los
  tres casos el cliente no entiende por qué. Si un local lo necesita de verdad, lo que hay que hacer
  antes es que al menos una de esas pantallas sepa preguntar.
- No hay **modificadores por grupo de productos**: se dan de alta producto a producto, así que una
  carta con veinte hamburguesas pide repetir «Extras» veinte veces. Lo suyo sería poder colgarlos de
  la categoría y heredarlos.
- El **TPV no deja editar los modificadores de una línea ya puesta**: se quita y se vuelve a añadir.
  Con la línea ya en cocina eso es lo correcto; con la línea todavía pendiente, es un paso de más.

**Impresión (mejora 6).** Viene apagada y está probada contra fichero y contra un puerto cerrado. Lo
que **no** está medido es una impresora de verdad: no hay ninguna en el proyecto, así que el corte
del papel y el ancho de línea están comprobados en los bytes, no en el papel. Antes de ponerlo en un
local hay que imprimir una comanda de prueba (`POST /api/impresion/prueba`) y mirar cómo sale.

**Cajón (mejora 7).** Lo mismo: el pulso está comprobado en los bytes. Si al montarlo no se abre, lo
primero es cambiar `cajon_pin` de 2 a 5, porque con el contacto que no es **no pasa nada** —ni se
abre ni da error— y se pierde una tarde buscándolo en otro sitio.

**Pantalla de cliente (mejora 8).** `GET /api/publico/mostrador/{mesa_id}` **es enumerable**: sin
testigo, cualquiera en la red del local puede leer la cuenta de todas las mesas, no solo la del
monitor que tiene delante. Es real, y se deja a propósito: es exactamente la misma postura que la
pantalla de recogida, que ya existía, y atarlo a un testigo por pantalla es el diseño de la
**mejora 17**. Con la 17 ya hecha, **el mecanismo existe y esto es ahora trabajo de una tarde**:
`kds_dispositivos` y `pantallas_kds.de_secreto` hacen exactamente esto para las pantallas de cocina,
y lo que falta es una tabla hermana —o un campo `mesa_id` en esa misma— para que el monitor de la
barra traiga su testigo y el endpoint deje de aceptar un identificador de mesa a pelo. No se toca
ahora porque no estaba en el encargo y porque cambia una ruta pública que ya está en uso.

**Y la pantalla enseña una sola mesa.** Enseña la que diga la dirección
(`/mostrador.html?mesa=3`). Para una barra con varias mesas haría falta o un monitor por mesa o que
la pantalla siga a la mesa que se está cobrando, y eso segundo necesita saber desde el servidor cuál
es «la mesa de la barra», que hoy no existe.

## Pendiente de construir

- La corrección que traía `PROPUESTA_GRUPOS_Y_FACTURACION.md` —«al cerrar el día ya no se puede»
  vale como política de caja, no como norma absoluta— está **aplicada** en `47f62ca`: con la caja
  cerrada la app deja de emitir pero contesta a quién pedirla, el encargado la sigue emitiendo y
  el documento lleva las dos fechas. Lo que queda de ahí es la **rectificativa**, que es la única
  salida cuando una factura ya emitida está mal.

## Estudio de vídeo (`estudio_video/`) — se lleva en otro chat

Desde el 30/09 esto **no se toca desde aquí** (decisión de RocaPV). Se queda apuntado porque la
visión por CCTV cuelga de ello, no para que nadie de este chat lo coja.

- **Primera tirada de generación de imagen** (casting de los nueve retratos + un clip de prueba):
  sin hacer. `esperar_gpu.py` la lanza solo cuando hay 5.200 MiB libres dos lecturas seguidas; el
  29/09 la tarjeta la ocupaba el modelo de Graphify en LM Studio. Hasta entonces, las cifras de
  calidad y tiempo del `README` son estimaciones.
- La zona de recogida no tiene mostrador en el plano (se arregla en `plano.html`); falta publicar
  los vídeos terminados en `home.pr1.es`.
- (Resuelto el 30/09: el sitio de pruebas `:8093` ya tiene `reservas.html` y `pantalla.html`. Le
  faltaban por no haberse republicado, no por nada del código; entraron solas al pasar
  `publicar.sh` por los dos docroots. Comprobado en el disco de Raspa, no supuesto.)

## Libro de facturas para la gestoría (31/12/2026, mejora 11)

Hecho: `GET /api/gestoria/libro`, `/libro.csv` y `/libro.xml` sacan el libro registro de facturas
expedidas de un periodo, con el esquema (`backend/app/esquemas/libro_facturas.xsd`) servido por la
misma puerta y un ejemplo al lado. Lo que quedó fuera, dicho antes de que alguien lo suponga:

- **El tipo de IVA no está guardado en la factura.** `facturas` congela base y cuota, pero no el
  porcentaje, así que el libro lo **deduce** probando los tipos legales contra esas dos cifras
  (`gestoria._tipo_impositivo`). Dividir cuota entre base da números que no existen: una factura de
  11,50 € al 10 % guarda base 10,45 y cuota 1,05, y esa división sale al 10,05 %, que lo rechaza
  cualquier programa de contabilidad. Funciona y está probado, pero sigue siendo una
  reconstrucción: lo que corresponde es una columna `iva_pct` en `facturas` rellenada al emitir, y
  eso toca `facturacion.py`, que en el reparto de hoy era de otro agente.
- **Un solo tipo impositivo por factura.** El esquema admite un `Desglose` y no varios, porque la
  tabla guarda una base y una cuota. El día que haya una factura con dos tipos (alcohol al 21 %
  aparte) hay que tocar las dos cosas a la vez, esquema y tabla.
- **`lxml` no está en `requirements-dev.txt`.** La prueba que valida el XML contra el esquema lo
  necesita, y en Raspa está en los paquetes del sistema, así que corre de verdad. En una máquina
  sin él la prueba se **salta** en vez de fallar, que es justo lo que no debe hacer una prueba de
  validación. Falta añadir `lxml` a ese fichero, que lo escriben todos y hoy no se ha tocado.
- **El libro no tiene pantalla.** Se pide por la API y se descarga desde ahí; no se ha creado
  página en `frontend/` porque el «hecho =» de la mejora no la pedía y en este proyecto no se
  crean páginas sin permiso.

## Pasarela de cobro, preparada y apagada (31/12/2026, mejora 12)

Hecho: `backend/sql/33_pasarela.sql` y `app/pasarela.py` traen la interfaz de pasarela, los cuatro
estados del cobro (iniciado, autorizado, rechazado, devuelto), el enganche con `pagos` —con método
propio «pasarela», por el mismo motivo que «app» tiene el suyo— y el cuadre contra la caja y el
arqueo. **Sin proveedor, sin credenciales, sin red y apagada**: el único adaptador que existe es
`PasarelaDePruebas`, que simula autorización y rechazo. Lo que queda:

- **Dar de alta el comercio y escribir el adaptador del proveedor.** Es lo único que falta para
  cobrar de verdad, y es trabajo de contrato antes que de código: un adaptador con la firma de un
  banco que nunca se ha podido probar contra nada es peor que no tener ninguno, porque parece que
  funciona. La clave de firma se lee de la variable de entorno `KDS_PASARELA_CLAVE` y **no** de
  `ajustes`, porque `GET /api/ajustes` sirve esa tabla entera a cualquiera con sesión abierta,
  pantalla de cocina incluida, y `factura_completa()` la mete dentro del documento de la factura.
  En `ajustes` solo están los datos que no son secretos (comercio, terminal, entorno, dirección),
  creados y vacíos.
- **Falta la factura rectificativa**, que es lo único que cierra bien una devolución. Hoy el cobro
  queda «devuelto», la fila de `pagos` se queda —una factura emitida no se reescribe, ver mejora
  1— y el cuadre lo lista en `devoluciones_sin_rectificar` en vez de callarlo. Es la misma
  rectificativa que ya estaba apuntada más arriba, en «Pendiente de construir».
- **El aviso por WebSocket no está conectado.** `pasarela.conectar_aviso(hub.emitir)` es una línea
  en `main.py`, y en el reparto de hoy ahí solo tocaba poner el `import` y el `include_router`; el
  enganche está puesto y sin conectar, y las rutas ya son `async` para que el día que se escriba no
  haya que tocar nada más. Sin ella, un cobro autorizado no refresca las mesas al instante; con la
  pasarela apagada no se nota.
- **`pasarela._apuntar_en_caja` repite el final de `main._registrar_pago`** (apuntar el pago y
  cerrar el pedido si queda saldado). No se puede importar: `main.py` importa `pasarela`, así que
  sería un ciclo. Lo que corresponde es que ese trozo de caja viva en un módulo propio del que
  tiren los dos, y eso es exactamente lo que hará la mejora 20 al partir `main.py`.
- **Tampoco tiene pantalla**, por lo mismo que el libro de la gestoría: el «hecho =» no la pedía y
  aquí no se crean páginas sin permiso.

