import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const read = path => fs.readFileSync(new URL('../'+path,import.meta.url),'utf8');
const ctx=vm.createContext({window:{},URLSearchParams});
for (const file of ['engine/zh_table.js','engine/zh.js','punctuated_search.js'])
  vm.runInContext(read('frontend/'+file),ctx);
vm.runInContext(`const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
  const qs=obj=>new URLSearchParams(obj).toString();`,ctx);
const back='#/search?q=两书&strategy=evidence';
function render(q,hits) {return ctx.comparisonPanel(q,hits,back);}
const hit=(name,id,text)=>({chunk:{book_title:name,title:name+'/卷一',book_id:name,layer:'body',
  page_id:id,revision_id:77,source_sha256:'hash',parts:[{block_index:3,start:1,end:1+[...text].length}],text_orig:text}});
const a=hit('甲書',1,'城中缺糧，明日出發。'), b=hit('乙書',2,'城中缺糧，明日早出發。');
const q='对比《甲书》和《乙书》';
assert.equal(ctx.unifiedSearchStrategy(q,''),'evidence');
assert.equal(ctx.unifiedSearchStrategy('《甲书》',''),'keyword');
assert.equal(render('《甲书》和《甲書》',[a]),null);
assert.equal(render('《甲书》和《乙书》《丙书》',[a,b]),null);
const both=render(q,[b,a]);
assert(!both.missing && both.html.includes('parallel-variant">早</span>'));
assert(both.html.indexOf('甲書')<both.html.indexOf('乙書'));
assert(both.html.includes(encodeURIComponent(back)) && both.html.includes('rev=77') && both.html.includes('sha=hash'));
for (const hits of [[a],[b],[],[a,a,a,a,a,b],[a,{chunk:{...b.chunk,layer:'note'}}]]) {
  const panel=render(q,hits);
  assert(panel.missing && panel.html.includes('暂停双书释读'));
}
const unrelated=render(q,[a,hit('乙書',2,'<img>邊將歸京')]);
assert(!unrelated.html.includes('<img>') && unrelated.html.includes('未找到足够'));
assert.equal(ctx.comparisonPanel('《甲传》和《乙传》',[a,b],back,[{title:'甲书'}]),null);
if (process.argv.includes('--links')) {
  const {found}=JSON.parse(read('data/local-rag-pilot/competition-six-4c4128c/accounts/search.json'));
  const result=render(found.query,found.hits);
  const urls=[...result.html.matchAll(/href="([^"]+)"/g)].map(m=>m[1].replaceAll('&amp;','&'));
  assert.equal(urls.length,2);
  for (const [i,rank] of [3,2].entries()) {
    const chunk=found.hits[rank-1].chunk;
    const [route,args]=urls[i].split('?'), params=new URLSearchParams(args);
    assert.equal(route,'#/punctuated/'+chunk.page_id);
    assert.equal(params.get('back'),back);
    assert.equal(params.get('sha'),chunk.source_sha256);
    assert.equal(Number(params.get('rev')),chunk.revision_id);
    assert.equal(Number(params.get('block')),chunk.parts[0].block_index);
    assert.equal(Number(params.get('start')),chunk.parts[0].start);
    assert.equal(Number(params.get('end')),chunk.parts[0].end);
  }
  console.log('Both source routes and return parameters passed');
}
if (process.argv.includes('--saved')) {
  for (const [path,variants] of [
    ['competition-six-4c4128c/accounts/search.json',['鄿','大澤鄉']],
    ['cross-book-pair-01/new-search.json',['是','此']]
  ]) {
    const saved=JSON.parse(read('data/local-rag-pilot/'+path));
    const {query,hits}=saved.found||saved;
    const {html,missing}=render(query,hits);
    console.log(query,html.match(/<h4>.*?<\/h4>|第 \d 条/g));
    assert(!missing);
    for (const word of variants) {
      const common=word==='大澤鄉';
      const marker='class="parallel-'+(common?'shared':'variant')+'">'+word+'</span>';
      assert(html.split(marker).length-1 >= (common?2:1), word);
    }
    for (const id of new Set(hits.slice(0,5).map(h=>h.chunk.book_id)))
      assert(render(query,hits.filter(h=>h.chunk.book_id!==id)).missing);
  }
}
console.log('Parallel reading checks passed');
