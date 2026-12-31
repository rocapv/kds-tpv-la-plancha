-- El PIN deja de poder probarse rotando direcciones (arreglo de la mejora 4).
--
-- El freno de `31_freno_acceso.sql` cuenta por dirección y por empleado. Con el PIN eso no basta:
-- un fallo de PIN no sabe a quién iba, así que por empleado no se puede contar, y por dirección
-- quien tenga una lista de direcciones tiene doce intentos por cuarto de hora **y por cada una**.
-- Diez mil combinaciones de cuatro cifras salen en horas, y `home.pr1.es` está en internet.
--
-- Se añade una tercera cuenta: los fallos de PIN de **toda la instalación**, sin mirar de dónde
-- vienen. Al pasar el umbral, el PIN deja de aceptarse desde fuera de la red del local y solo
-- queda número de empleado más contraseña; dentro del local se sigue entrando con el PIN, que es
-- lo que hace que esto se pueda dejar puesto sin parar el servicio un viernes por la noche.
--
-- Esa cuenta **no la borra un acierto**, al revés que las otras dos: el que acierta es la camarera
-- y el que falla es otro, y si un acierto la reiniciara bastaría con que el local trabajara para
-- dejar la puerta abierta. Decae sola con la ventana de tiempo.
--
-- El valor de salida, 40 fallos de PIN en una hora en todo el local, está holgado: el registro de
-- intentos del 30/09 no vio al personal pasar de tres seguidos.
SET NAMES utf8mb4;

INSERT IGNORE INTO ajustes (clave, valor) VALUES
 ('freno_pin_fallos', '40'),  -- fallos de PIN en toda la instalación que cierran el PIN a internet
 ('freno_pin_min',    '30');  -- minutos que dura ese cierre, contados desde el último fallo

-- Un rastro para el PIN correcto de alguien que está bloqueado. Va con su propio valor y no como
-- un fallo normal a propósito: si contara como fallo, cada intento negado alargaría el bloqueo y
-- la persona no saldría nunca; y si no se apuntara en ninguna parte —que es como estaba— el único
-- suceso que de verdad hay que mirar sería invisible. `intentos.py` lo excluye de las cuentas.
ALTER TABLE empleado_intentos
  MODIFY via ENUM('pin','contrasena','pin_frenado') NOT NULL;

-- Los fallos se cuentan por IP y por empleado dentro de una ventana, y `31_freno_acceso.sql` ya
-- dejó `ix_empleado`; para la cuenta nueva hace falta poder filtrar por vía sin leerlo todo.
ALTER TABLE empleado_intentos ADD KEY IF NOT EXISTS ix_via (via, cuando);
