-- Cajón portamonedas (mejora 7).
--
-- El cajón no tiene cable propio: va enchufado a la impresora de tique con un RJ-11, y se abre
-- mandándole a ESA impresora un pulso por el mismo canal por el que se le manda el papel. Por eso
-- esta mejora es la hermana de la 6 y comparte módulo: si la impresora de caja no está puesta, no
-- hay cajón que abrir.
--
-- `impresora_caja` es la de la barra, y va aparte de las `impresora_<estación>` de cocina a
-- propósito: el cajón está donde se cobra, no donde se cocina, y en un local con una sola
-- impresora se pone la misma dirección en las dos.
--
-- `cajon_pin` es el contacto del conector, 2 o 5. No es un capricho: cada fabricante de cajón usa
-- uno, y con el otro no pasa nada —ni se abre ni da error—, que es el fallo más desesperante de
-- montar esto. Si al probar no se abre, lo primero es cambiar este número.
--
-- Vacío = no hay cajón, que es como queda al instalar.
SET NAMES utf8mb4;

INSERT IGNORE INTO ajustes (clave, valor) VALUES
 ('impresora_caja', ''),   -- la impresora de la barra, de la que cuelga el cajón
 ('cajon_pin',      '2');  -- contacto del RJ-11: 2 o 5, según el cajón
