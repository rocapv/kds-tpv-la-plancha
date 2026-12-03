// Contenido del documento de la UP2 (proyecto práctico) del Proyecto Intermodular I.
// Cada bloque es [tipo, ...datos] y lo maqueta generar_docx.js:
//   ['h1', texto] ['h2', texto] ['p', texto] ['ul', [items]]
//   ['table', titulo, [cabecera], [[filas]], [anchos en DXA], nota]
//   ['fig', titulo, fichero, ancho, alto, nota]      ['bib']  -> coloca la bibliografía
// Marcas en línea: **negrita** y *cursiva*.
//
// El documento está partido por apartados en partes/, porque son muchos módulos y así cada uno
// se escribe y se revisa por separado:
//   meta.js         portada, cabecera y pie
//   intro.js        1 introducción y método · 2 objetivos SMART · 3 el proyecto · 4 matriz
//   modulos.js      5 bases de datos · 6 redes · 7 sistemas operativos · 8 lenguajes de marcas
//                   9 hardware · 10 inglés · 11 empleabilidad
//   plan.js         12 planificación de la ejecución · 13 seguimiento y control
//   cierre.js       14 viabilidad · 15 riesgos · 16 conclusiones
//   apendices.js    A glosario · B fuentes originales · C trazabilidad · D compromiso
//   ingles.js       los apéndices A y B, y las referencias en inglés
//   bibliografia.js referencias y normativa
const { META } = require('./partes/meta');
const INTRO = require('./partes/intro');
const MODULOS = require('./partes/modulos');
const PLAN = require('./partes/plan');
const CIERRE = require('./partes/cierre');
const APENDICES = require('./partes/apendices');
const { DOCENTES, NORMATIVA } = require('./partes/bibliografia');
const { TECNICAS } = require('./partes/ingles');

const CUERPO = [
  ...INTRO,
  ...MODULOS,
  ...PLAN,
  ...CIERRE,
  // Cierre de documento con resumen de la empresa: lo pide la plantilla del módulo
  // (PUNTOS DEL DOCUMENTO.docx), entre las conclusiones y la bibliografía.
  ['h1', `Cierre del documento: ServiPass en una página`],
  ['p', `**ServiPass** es una empresa de soluciones de tecnologías de la información para la hostelería, fundada en 2026 en Burjassot por tres socios que trabajan en ella. Diseña, instala y mantiene la tecnología de bares y restaurantes pequeños del área metropolitana de València: la red, el wifi de los clientes, el puesto de caja, la facturación conforme a la normativa, las copias de seguridad, la videovigilancia y el soporte. Su producto propio es un sistema de punto de venta con pantallas de cocina que **se instala dentro del local**, de modo que el restaurante sigue cobrando y cocinando aunque se caiga internet. Se vende con un **pago único** de 7.450 euros por el proyecto tipo, con una licencia de diez años que incluye actualizaciones legales y soporte, frente a la cuota mensual por terminal de la competencia. Es una microempresa que vende a microempresas: su cliente típico no tiene a nadie que sepa de informática, decide solo y mide cualquier inversión por lo que le ahorra.`],
  ['p', `Lo que este documento añade a esa descripción es el **cómo**. ServiPass no compra la tecnología que instala: la construye con los contenidos del ciclo. El modelo de datos sale de normalizar la comanda en papel de su cliente piloto; la red del local sale de segmentar en cinco lo que hoy es un único espacio compartido; el servidor sale de un particionado y una política de copias que se prueban antes de prometerlas; la carta digital y la pantalla de cocina salen de un lenguaje de marcas y una hoja de estilos pensadas para una cocina con guantes; los equipos se eligen por criterio técnico y no comercial; las decisiones se apoyan en las normas originales; y el equipo que lo sostiene se organiza con responsables, suplentes y una evaluación de riesgos del oficio. Esa es la empresa: no la que vende tecnología, sino la que sabe de dónde sale cada pieza de lo que vende.`],
  ['h1', `17. Bibliografía`],
  ['p', `Las referencias siguen la 7.ª edición de las normas APA, con sangría francesa de 1,27 cm. Las fuentes en inglés se citan en su idioma original, como se explica en el apartado 10; el apéndice B las comenta una a una.`],
  ['bib'],
  ...APENDICES,
];

const BIBLIOGRAFIA = [...DOCENTES, ...TECNICAS, ...NORMATIVA]
  .sort((a, b) => a.localeCompare(b, 'es'));

module.exports = { META, CUERPO, BIBLIOGRAFIA };
