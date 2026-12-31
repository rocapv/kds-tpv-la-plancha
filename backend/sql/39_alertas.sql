-- Alertas operativas (mejora 9).
--
-- Los tiempos ya se medían: `/api/informe/tiempos` lleva meses diciendo cuánto tarda cada tramo de
-- la visita. Lo que faltaba es que AVISEN, porque un informe es algo que alguien abre después y
-- estas tres cosas hay que verlas mientras pasan.
--
-- Los umbrales van aquí y no en el código para que cada local los ponga a su ritmo: doce minutos de
-- plancha son una barbaridad en un bar de bocadillos y nada en un restaurante con horno.
--
-- Ya había tres alertas en `/api/sala` (`sala_espera_*`) y se quedan como están: aquellas miran el
-- reloj del CLIENTE —mesa sin que le tomen nota, cuenta sin cobrar, plato listo que nadie recoge— y
-- estas miran la cocina y la caja. Son complementarias, no la misma cosa con otro nombre.
SET NAMES utf8mb4;

INSERT IGNORE INTO ajustes (clave, valor) VALUES
 ('alerta_comanda_min',  '12'),   -- plato en el fuego sin estar listo, en minutos
 ('alerta_mesa_min',    '120'),   -- mesa abierta, en minutos (dos horas)
 ('alerta_anulaciones',   '6');   -- anulaciones en el turno a partir de las cuales se avisa
