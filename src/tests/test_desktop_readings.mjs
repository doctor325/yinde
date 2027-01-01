import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const pending=[];
const view=vm.createContext({
  AbortController,
  qs:args=>new URLSearchParams(args).toString(),
  esc:value=>String(value).replaceAll('&','&amp;').replaceAll('<','&lt;'),
  fetch:(_,init)=>new Promise(resolve=>pending.push({resolve,body:JSON.parse(init.body)})),
});
vm.runInContext(fs.readFileSync(new URL('../frontend/punctuated_search.js',import.meta.url),'utf8'),view);
const panel=()=>({isConnected:true,querySelector:()=>({addEventListener(){}})});
const result={reading_snapshot:'new'}, old=panel(), current=panel();
const back='#/search?q=abc';
view.startDesktopReading(old,{reading_snapshot:'old'},()=>false,back);
view.startDesktopReading(current,result,()=>true,back);
assert.deepEqual(pending.map(p=>p.body.snapshot),['old','new']);
const data={snapshot:'new',review:{claim_status:'conflict',rows:[
  {detail:{result:'action_conflict',evidence:{id:'E1',quote:'原文'}},direct:{},missing:[]}
]},answer:{claims:[{text:'<script>bad',evidence_ids:['E1']}]},
evidence:[{id:'E1',title:'史书',page_id:12,revision_id:123,source_sha256:'abc',ranges:[[2,3,8]]}]};
pending[1].resolve({ok:true,json:async()=>data});
pending[0].resolve({ok:true,json:async()=>({...data,snapshot:'old'})});
await result.readingTask;
await new Promise(resolve=>setImmediate(resolve));
assert.match(current.innerHTML,/回答与引用不符/);
assert.match(current.innerHTML,/<details>[\s\S]*&lt;script>/);
assert.match(current.innerHTML,/#\/punctuated\/12\?block=2.*start=3.*end=8.*back=%23%2Fsearch/);
assert.doesNotMatch(old.innerHTML,/回答与引用不符/);
const returned=panel();
view.startDesktopReading(returned,result,()=>true,back);
await new Promise(resolve=>setImmediate(resolve));
assert.equal(pending.length,2);
assert.equal(returned.innerHTML,current.innerHTML);
