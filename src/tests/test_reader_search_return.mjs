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
