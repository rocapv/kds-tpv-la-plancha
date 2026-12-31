-- Huella encadenada de las facturas (RD 1007/2023, «Verifactu»).
--
-- Hasta aquí la serie estaba protegida por una clave única: no se puede repetir un número. Lo que
-- no impedía nada era **reescribir** una factura ya emitida: un UPDATE sobre `total_cent` deja la
-- numeración intacta y cambia lo que se declaró. El reglamento de los sistemas informáticos de
-- facturación pide justo lo contrario: que cada registro lleve una huella de sus propios datos y
-- de la huella del anterior, de modo que tocar uno rompa la cadena a partir de ahí.
--
-- La huella se calcula como manda la AEAT («Detalle de las especificaciones técnicas para
-- generación de la huella o hash de los registros de facturación», v0.1.2): SHA-256, en
-- hexadecimal y mayúsculas, de la cadena UTF-8
--
--   IDEmisorFactura=…&NumSerieFactura=…&FechaExpedicionFactura=dd-mm-aaaa&TipoFactura=…
--   &CuotaTotal=…&ImporteTotal=…&Huella=<la de la anterior, vacía en la primera>
--   &FechaHoraHusoGenRegistro=aaaa-mm-ddThh:mm:ss+hh:mm
--
-- con los valores recortados de espacios. Es la misma fórmula del laboratorio de `docs/reto1`, que
-- está comprobada contra los ejemplos publicados por la AEAT; aquí se aplica a las facturas de
-- verdad. **El envío a la AEAT no entra**: esto es la cadena y el registro, no el remitido.
--
-- Por qué tres columnas y no una:
--
--  · `huella` es el valor que queda sellado. Si cambia cualquier dato que entra en el cálculo, el
--    recálculo ya no coincide: eso es lo que caza `GET /api/facturas/cadena`.
--  · `huella_anterior` es el eslabón. Guardarlo (en vez de volver a mirar la factura de antes)
--    hace que **borrar** una factura también se note: la siguiente queda apuntando a una huella que
--    ya no existe. Con el encadenamiento deducido no se vería.
--  · `huella_momento` y `huella_nif` congelan los dos valores del cálculo que no están ya en la
--    tabla: el instante de generación del registro con su huso horario —que es un dato propio del
--    registro, no la fecha de expedición— y el NIF del emisor en ese momento. Sin congelarlos, el
--    día que el local corrija su NIF en `ajustes` la cadena entera dejaría de cuadrar por un cambio
--    que no tiene nada que ver con las facturas. Tocarlos a mano rompe la huella igual que tocar el
--    importe: están dentro del cálculo.
--
-- Las facturas emitidas ANTES de esta migración se quedan con la huella a NULL, y no se les inventa
-- una por tres razones: sellarlas ahora afirmaría una integridad que entonces no existía; habría que
-- elegir un instante de generación del registro que nadie registró; y, sobre todo, encadenarlas
-- obligaría a resellar también las que vienen después, que es exactamente lo que una huella no puede
-- permitir. La verificación las cuenta aparte y dice desde qué factura empieza la cadena. Lo que sí
-- comprueba es que **dentro** de la cadena no haya ninguna sin sellar: si no, poner una huella a
-- NULL sacaría esa factura del recorrido sin que nada chirriara.
SET NAMES utf8mb4;

ALTER TABLE facturas
  ADD COLUMN IF NOT EXISTS huella          CHAR(64)    NULL AFTER operacion_en,
  ADD COLUMN IF NOT EXISTS huella_anterior CHAR(64)    NULL AFTER huella,
  ADD COLUMN IF NOT EXISTS huella_momento  VARCHAR(32) NULL AFTER huella_anterior,
  ADD COLUMN IF NOT EXISTS huella_nif      VARCHAR(20) NULL AFTER huella_momento;

-- Índice para recorrer la cadena por orden de registro sin leer la tabla entera.
ALTER TABLE facturas ADD KEY IF NOT EXISTS ix_huella (id, huella);
