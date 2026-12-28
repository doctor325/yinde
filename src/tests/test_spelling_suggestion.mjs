import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const ctx = vm.createContext({
  qs: obj => new URLSearchParams(obj).toString(),
  esc: text => String(text).replaceAll('&','&amp;').replaceAll('<','&lt;')
});
vm.runInContext(fs.readFileSync(new URL('../frontend/punctuated_search.js',import.meta.url),'utf8'),ctx);
const ref = {page_id:32,revision_id:45,source_sha256:'hash',title:'甲书',quote:'<引文>',
  parts:[{block_index:4,start:12,end:28}]};
const back = '#/search?q=甲乙&page=1';
const html = ctx.spellingSuggestionHtml({name:'甲乙',opening:{...ref,name:'甲丙'},
  witnesses:[ref,{...ref,page_id:33}]},back);
assert.ok(!html.includes('<引文>') && html.includes('尚不能确定'));
const links = [...html.matchAll(/href="([^"]+)"/g)].map(m=>m[1].replaceAll('&amp;','&'));
assert.equal(links.length,4);
for(const link of links.slice(0,3)){
  const args = new URLSearchParams(link.split('?')[1]);
  assert.deepEqual(['block','start','end','rev','sha','back'].map(k=>args.get(k)),
    ['4','12','28','45','hash',back]);
}
assert.ok(links[1].startsWith('#/punctuated/33?'));
const target = new URLSearchParams(links[3].split('?')[1]);
assert.equal(target.get('q'),'甲丙');
assert.equal(target.get('strategy'),'keyword');
assert.equal(ctx.spellingSuggestionHtml(null,back),'');
