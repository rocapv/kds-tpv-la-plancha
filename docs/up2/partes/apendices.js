// Apéndices. A (glosario bilingüe) y B (fuentes originales) viven en ingles.js, porque son la
// parte del documento que sostiene el módulo de Anglés professional; C y D están aquí.
const { GLOSARIO_BLOQUES, FUENTES_BLOQUES } = require('./ingles');

const APENDICES = [
  ...GLOSARIO_BLOQUES,
  ...FUENTES_BLOQUES,

  ['h1', `Apéndice C. Trazabilidad de los criterios de evaluación`],
  ['p', `Este apéndice existe para que la corrección sea rápida: por cada criterio de evaluación de los resultados de aprendizaje 2, 3 y 4 del módulo (IES Conselleria, 2026a), indica el apartado que lo atiende y la evidencia concreta que lo demuestra. El resultado de aprendizaje 1 se atendió en la unidad anterior y se cita por completitud.`],
  ['table', `Resultado de aprendizaje 2: diseña proyectos incluyendo y desarrollando sus fases`, [`Criterio`, `Apartado`, `Evidencia`], [
    [`a) Recopilar información sobre los aspectos tratados`, `1.1, 1.3 y 10`, `Temario real de cada módulo contrastado con su programación, y apéndice B de fuentes originales`],
    [`b) Estudio de viabilidad técnica`, `14.1`, `Análisis pieza a pieza y las dos limitaciones reconocidas`],
    [`c) Identificar las fases o partes del proyecto y su contenido`, `12.1`, `Tabla de secuencia de actividades con dependencias y cadena crítica`],
    [`d) Establecer los objetivos y su alcance`, `2 y 1.2`, `Seis objetivos SMART con indicador, meta y plazo, y tabla de alcance`],
    [`e) Prever los recursos materiales y personales`, `12.2`, `Maqueta de laboratorio, kit de instalación y reparto de personas por actividad`],
    [`f) Realizar el presupuesto económico`, `12.5`, `Desglose del proyecto tipo por bloques con su riesgo de desviación`],
    [`g) Identificar las necesidades de financiación`, `14.2`, `Lectura del punto muerto y de las condiciones de las que depende`],
    [`h) Definir y elaborar la documentación de diseño`, `5 a 9`, `Diagrama E/R, plan de direccionamiento, plano de red, tabla de particiones y cuadro de equipos`],
    [`i) Identificar los aspectos de control de la calidad`, `13.1`, `Ocho indicadores con su forma de medida y su meta`],
  ], [3300, 1200, 4526], `Nota. Elaboración propia a partir de la programación del módulo.`],
  ['table', `Resultado de aprendizaje 3: planifica la puesta en funcionamiento`, [`Criterio`, `Apartado`, `Evidencia`], [
    [`a) Secuenciar las actividades según las necesidades de implementación`, `12.1`, `Doce actividades ordenadas, con duración y dependencias`],
    [`b) Determinar los recursos y la logística de cada actividad`, `12.2`, `Preparación en taller antes del local, y contenido del kit de instalación`],
    [`c) Identificar las necesidades de permisos y autorizaciones`, `12.3`, `Seis permisos u obligaciones con quién los exige y qué hacer si faltan`],
    [`d) Determinar los procedimientos de ejecución`, `7.5 y 12.1`, `Guion de comandos por tarea y guion de instalación reproducible`],
    [`e) Identificar los riesgos de la ejecución y definir el plan de prevención`, `11.2 y 12.4`, `Evaluación de riesgos del trabajo de instalación con medidas y equipos de protección`],
    [`f) Planificar la asignación de recursos y los tiempos`, `12.1 y 12.6`, `Jornadas por actividad y reparto del trabajo por trimestres`],
    [`g) Valoración económica de la ejecución`, `12.5`, `Coste de la mano de obra frente a lo presupuestado`],
    [`h) Definir y elaborar la documentación de ejecución`, `12.3 y 13.5`, `Acta de recepción, documentación de entrega al cliente y registro de cambios`],
  ], [3300, 1200, 4526], `Nota. Elaboración propia.`],
  ['table', `Resultado de aprendizaje 4: define los procedimientos de seguimiento y control`, [`Criterio`, `Apartado`, `Evidencia`], [
    [`a) Definir el procedimiento de evaluación de las actividades`, `13.1`, `Qué se mide en cada actividad y cuándo se revisa`],
    [`b) Definir los indicadores de calidad`, `13.1`, `Tabla de indicadores con metas comprometidas con el cliente`],
    [`c) Definir la evaluación de incidencias, su solución y su registro`, `13.2`, `Tres niveles de incidencia con su actuación y registro obligatorio de la causa`],
    [`d) Definir la gestión de cambios en recursos y actividades y su registro`, `13.3`, `Procedimiento de cuatro pasos y registro de cambios entregable`],
    [`e) Definir y elaborar la documentación de la evaluación`, `13.1 y 13.5`, `Acta de recepción, cuestionario de treinta días y revisión anual`],
    [`f) Establecer la participación de usuarios o clientes en la evaluación`, `13.5`, `Tres momentos de evaluación por parte del cliente, con documento en cada uno`],
    [`g) Garantizar el cumplimiento del pliego de condiciones`, `12.3 y 13.5`, `Permisos firmados y acta que enumera lo instalado frente a lo presupuestado`],
  ], [3300, 1200, 4526], `Nota. Elaboración propia. El resultado de aprendizaje 1 (identificar necesidades del sector productivo) se atendió en el informe de la unidad anterior.`],

  ['h1', `Apéndice D. Compromiso de actividad del equipo`],
  ['p', `El manual del módulo pide que cada grupo redacte y firme un compromiso interno en el que consten las consecuencias de no trabajar o de faltar a las reuniones (IES Conselleria, s.f.). Este es el del equipo, acordado en la primera reunión del curso y revisado al empezar esta unidad. Se reproduce aquí porque es, además, una de las tres evidencias del trabajo en equipo del apartado 13.4.`],
  ['table', `Compromiso de actividad`, [`Punto`, `Acuerdo`], [
    [`1. Reunión semanal`, `Media hora, día y hora fijos, con el tablero delante. De cada reunión queda un acta de cinco líneas: qué se cerró, qué se atascó, qué se compromete y quién lo hace. Faltar sin avisar con un día de antelación cuenta como ausencia.`],
    [`2. Compromisos`, `Lo que se compromete en la reunión tiene nombre y fecha. Si no va a llegar, se dice **antes** del plazo, no después: avisar a tiempo no tiene consecuencia, callarlo sí.`],
    [`3. Suplencias`, `Cada área tiene responsable y suplente. El suplente tiene que ser capaz de ejecutar las tareas críticas del área, y para eso se documentan: ninguna tarea crítica queda con un solo nombre.`],
    [`4. Trabajo en el repositorio`, `Todo el trabajo entra en el repositorio del proyecto, con su autoría. Lo que no está en el repositorio no se puede defender ni evaluar.`],
    [`5. Desacuerdos técnicos`, `Se resuelven con datos: quien propone una alternativa trae la fuente o la prueba. Si no hay datos, decide el responsable del área; si afecta al precio o al plazo, deciden los tres.`],
    [`6. Ausencias repetidas`, `Dos ausencias sin aviso o dos compromisos incumplidos seguidos se tratan en la reunión y se anotan en el acta. A la tercera, el equipo lo pone en conocimiento del profesorado con el historial del repositorio como evidencia, sin reproches personales y sin reparto encubierto del trabajo.`],
    [`7. Defensa oral`, `Cada socio defiende las áreas de las que ha sido responsable. Nadie expone un trabajo que no ha hecho.`],
  ], [1900, 7126], `Nota. Acordado por los tres socios. Firmado en la primera reunión del curso y revisado al comenzar la UP2.`],
];

module.exports = APENDICES;
