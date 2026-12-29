/* stdin: JSON array of chart series objects; exit 1 if any baselineMismatch > 0 */
const E = require('../web/indicator_engine.js');
let input = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', (c) => { input += c; });
process.stdin.on('end', () => {
  const list = JSON.parse(input || '[]');
  let bad = 0;
  for (const s of list) {
    const n = E.baselineMismatch(s);
    if (n > 0) {
      console.error('baselineMismatch', s.code || '?', n);
      bad += n;
    }
  }
  if (bad) process.exit(1);
  console.log('OK', list.length);
});
