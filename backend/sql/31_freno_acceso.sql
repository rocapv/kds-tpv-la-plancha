-- Freno al acceso: espera creciente y bloqueo temporal por IP y por empleado.
--
-- Es el pendiente nº 1 del proyecto (`docs/PENDIENTES.md`, 22/09/2026). `home.pr1.es` sirve el TPV
-- a internet y la puerta es un PIN de cuatro cifras **sin límite de intentos**: diez mil
-- combinaciones que una máquina prueba en un rato. El registro de `24_intentos_login.sql` servía
-- para VER lo que pasaba; esto es ponerle freno.
--
-- Cómo frena, y por qué así:
--
--  · **La espera no se duerme, se niega.** Un `sleep` en el servidor deja un trabajador ocupado por
--    cada intento fallido, que es exactamente lo que busca quien ataca: con veinte conexiones
--    tumbaría el TPV mientras el camarero intenta cobrar. Así que lo que se hace es contestar 429
--    con `Retry-After`: «vuelve dentro de N segundos». El efecto para quien prueba PIN tras PIN es
--    el mismo —no puede ir más rápido— y para el local no hay coste.
--  · **La cuenta se reinicia al acertar.** Los fallos que cuentan son los posteriores a la última
--    entrada buena DESDE ESA MISMA IP. Si no, la camarera que se equivoca tres veces a lo largo del
--    turno acabaría frenada sin motivo, y el freno que estorba al personal se acaba quitando.
--  · **Dos cuentas separadas: por dirección y por empleado.** La dirección frena la máquina que
--    prueba; el empleado frena el ataque repartido entre varias direcciones contra una persona
--    concreta. Un empleado bloqueado no entra **tampoco con su PIN**, porque si no el bloqueo se
--    saltaría escribiendo cuatro cifras.
--  · **El bloqueo no dice si el usuario existe.** La cuenta por empleado se lleva con el número que
--    se TECLEÓ, exista o no, y la respuesta es palabra por palabra la misma en los dos casos. Por
--    el mismo motivo, `auth.py` calcula el pbkdf2 aunque el empleado no exista: si no, el tiempo de
--    respuesta delataría qué números están dados de alta.
--
-- Los umbrales son ajustes y no constantes porque se calibran con datos reales: la pestaña
-- «Intentos de entrada» dice cuántos fallos hace de verdad el personal antes de acertar. Los
-- valores de salida son deliberadamente holgados —cinco fallos antes de empezar a frenar— porque
-- un freno que salta con el personal normal se acaba desactivando, y entonces no frena nada.
--
-- Con estos números, quien prueba PIN a ciegas consigue doce intentos cada cuarto de hora: las diez
-- mil combinaciones le llevan unas doscientas horas, y mientras tanto la pestaña de intentos lo
-- está enseñando en rojo.
SET NAMES utf8mb4;

INSERT IGNORE INTO ajustes (clave, valor) VALUES
 ('freno_fallos',        '5'),    -- fallos seguidos a partir de los cuales se empieza a esperar
 ('freno_espera_s',      '2'),    -- espera del primer frenazo, en segundos; se dobla con cada fallo
 ('freno_espera_max_s',  '60'),   -- tope de la espera: más de un minuto ya no añade nada
 ('freno_bloqueo_fallos','12'),   -- fallos seguidos que bloquean del todo
 ('freno_bloqueo_min',   '15'),   -- minutos que dura el bloqueo, contados desde el último fallo
 ('freno_ventana_min',   '60');   -- ventana en la que se cuentan los fallos seguidos

-- Los fallos se cuentan por IP y por empleado dentro de una ventana de tiempo, y siempre a partir
-- del id de la última entrada buena. `24_intentos_login.sql` ya dejó `ix_ip (ip, cuando)`; falta el
-- equivalente por empleado, que hasta ahora nadie consultaba.
ALTER TABLE empleado_intentos ADD KEY IF NOT EXISTS ix_empleado (empleado_id, cuando);
