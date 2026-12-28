import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

let calls=0, version=1, submit;
const location={hash:'#/search'};
const node={value:'', setAttribute(){}, querySelectorAll(){return [];},
  addEventListener(event,fn){if(event==='submit')submit=fn;}};
const input={value:'同一个问题？'};
const context=vm.createContext({
  window:{}, location, history:{replaceState(a,b,hash){location.hash=hash;}},
  routeRevision:1, historyQaRequest:null, AbortController,
  $:s=>s==='#punctuatedSearchQuery'?input:node,
  loadSearchHistory(){}, recordSearchHistory(){},searchHistoryHtml:()=>'',getBooks:()=>[],
  qs:obj=>new URLSearchParams(Object.entries(obj).filter(([,v])=>v)).toString(),
  esc:String,num:String,bindPunctuatedCitations(){},
  api:async path=>path.endsWith('/status')
    ? {ready:true,manifest:{library:{mtime_ns:version}}}
    : {id:++calls,mode:'evidence'}
});
vm.runInContext(fs.readFileSync(new URL('../frontend/punctuated_search.js',import.meta.url),'utf8'),context);
context.punctuatedSearchResults=r=>'result '+r.id;
const show=()=>context.punctuatedSearchView({q:input.value},context.routeRevision);
function readerBack(){
  context.markPunctuatedReturn(location.hash,++context.routeRevision);
  context.routeRevision++;
}
await show();
readerBack();
await show();
assert.equal(calls,1);
assert.equal(node.innerHTML,'result 1');
await submit({preventDefault(){}});
assert.equal(calls,2);
readerBack();
version++;
await show();
assert.equal(calls,3);
readerBack();
input.value='另一题？';
await show();
assert.equal(calls,4);
context.routeRevision++;
await show();
assert.equal(calls,5);

// Desktop streaming: split a Chinese code point across reads, navigate away,
// return during verification, and finish without issuing a duplicate request.
const streams=[];
const note={};
node.querySelector=()=>note;
context.window.YindeSearchStream=true;
context.TextDecoder=TextDecoder;
context.fetch=async()=>({ok:true,body:new ReadableStream({start(c){streams.push(c);}})});
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function send(stage,id) {
  const bytes=new TextEncoder().encode(JSON.stringify({stage,value:{id,hits:[{}],mode:stage}})+'\n');
  const split=bytes.findIndex(b=>b>127)+1;
  streams.at(-1).enqueue(bytes.slice(0,split));
  streams.at(-1).enqueue(bytes.slice(split));
}
const first=show();
await tick();
send('preview','初步');
await tick();
assert.match(node.innerHTML,/初步/);
readerBack();
const back=show();
await tick();
assert.equal(streams.length,1);
send('final','核对完成');
await Promise.all([back,first]);
assert.equal(node.innerHTML,'result 核对完成');

const stale=submit({preventDefault(){}});
await tick();
input.value='新题？';
const latest=submit({preventDefault(){}});
await tick();
send('preview','新材料');
await tick();
streams[1].enqueue(new TextEncoder().encode('{"stage":"final","value":{"id":"旧题"}}\n'));
await stale;
assert.match(node.innerHTML,/新材料/);
streams.at(-1).close();
await latest;
assert.match(note.textContent,/核对未完成/);
assert.match(node.innerHTML,/新材料/);
