const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const vm=require('node:vm');
const full=readFileSync('js/chat.js','utf8');
const ctx=vm.createContext({});
vm.runInContext(full.split('/* reply-format:start */')[1].split('/* reply-format:end */')[0],ctx);
const plain=(fn,input)=>JSON.parse(JSON.stringify(ctx[fn](input)));
test('splits headings and numbered lists, including blank lines between points',()=>{
 const b=plain('replyBlocks','## Conceptos\n\nTexto introductorio.\n\n1. **Objeto**\n\n2. **Clase**\n\nFinal.');
 assert.deepEqual(b.map(x=>x.kind),['heading','paragraph','ol','paragraph']);
 assert.deepEqual(b[2].rows.map(x=>x.number),[1,2]);
});
test('keeps arrow brackets, indentation and list-like text inside a code block',()=>{
 const b=plain('replyBlocks','~~~cpp\n#include <list>\n  1. <em>literal</em>\n~~~\n- Fuera');
 assert.deepEqual(b[0],{kind:'code',language:'cpp',text:'#include <list>\n  1. <em>literal</em>'});
 assert.equal(b[1].kind,'ul');
});
test('formats only safe inline elements and leaves raw markup as text',()=>{
 const b=plain('replyInline','**Objeto** y \x60x\x60 <img src=x> *nota*');
 assert.deepEqual(b.map(x=>x.kind),['strong','text','code','text','em']);
 assert.equal(b[3].text,' <img src=x> ');
});
test('a truncated code block keeps all received lines',()=>{
 const b=plain('replyBlocks','\x60\x60\x60js\n  const x = 1;');
 assert.equal(b[0].text,'  const x = 1;');
});
