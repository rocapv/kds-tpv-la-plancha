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
  ['h1', `17. Bibliografía`],
  ['p', `Las referencias siguen la 7.ª edición de las normas APA, con sangría francesa de 1,27 cm. Las fuentes en inglés se citan en su idioma original, como se explica en el apartado 10; el apéndice B las comenta una a una.`],
  ['bib'],
  ...APENDICES,
];

const BIBLIOGRAFIA = [...DOCENTES, ...TECNICAS, ...NORMATIVA]
  .sort((a, b) => a.localeCompare(b, 'es'));

module.exports = { META, CUERPO, BIBLIOGRAFIA };
