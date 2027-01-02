/* Primary source edition search. Older witnesses remain a separate route. */
function searchSimplified(text) {
  return window.YindeEngine?.zh?.toSimplified ? window.YindeEngine.zh.toSimplified(text) : text;
}

function unifiedSearchStrategy(query, legacy) {
  if (['keyword','expanded','evidence','relation','hybrid','semantic'].includes(legacy)) return legacy;
  const text=searchSimplified(query);
  const question = /[？?]\s*$|何时|何年|何月|何日|何地|何处|为何|何故|如何|何人|何事|什么|怎么|怎样|是否|多少|几[年月日次岁]|哪里|哪儿|哪[年月日位个次些]|谁|吗\s*$/.test(text);
  return question || comparisonTitles(query) ? 'evidence' : 'keyword';
}

function phraseOnlyInQuotes(phrase, source) {
  const closing={'「':'」','『':'』','“':'”'};
  const quotes=[];
  const positions=[];
  let outer=0, normalized='';
  for (const char of searchSimplified(source)) {
    if (closing[char]) {
      if (!quotes.length) outer+=1;
      quotes.push(closing[char]);
    } else if ('」』”'.includes(char)) {
      if (quotes.pop()!==char) return false;
    } else if (/\p{L}|\p{N}/u.test(char)) {
      normalized+=char;
      for (let i=0;i<char.length;i++) positions.push(quotes.length?outer:0);
    }
  }
  // A passage may end in mid-speech. Only trust an opening mark we saw in the passage.
  let found=false;
  for (let start=normalized.indexOf(phrase);start>=0;start=normalized.indexOf(phrase,start+1)) {
    const inQuote=positions[start];
    if (!inQuote || positions.slice(start,start+phrase.length).some(pos=>pos!==inQuote)) return false;
    found=true;
  }
  return found;
}

function phraseExpansion(query, explicitStrategy, page, result) {
  if (explicitStrategy || page!==1 || result.mode!=='keyword' || !result.book_available
      || result.biographies?.length || result.people?.length) return '';
  if (result.total===0 && /^\p{Script=Han}{4,5}$/u.test(query)
      && /^\p{Script=Han}{2,3}[灭伐攻袭围破平败讨征]\p{Script=Han}{1,2}$/u.test(searchSimplified(query))) {
    return 'empty';
  }
  if (!/^\p{Script=Han}{6,48}$/u.test(query)) return '';
  if (result.total===0) return 'empty';
  if (result.reference_expansion) return 'annotation';
  const hits=result.hits;
  const phrase=searchSimplified(query);
  if (hits.length && hits.length===result.total &&
      hits.every(hit=>phraseOnlyInQuotes(phrase,hit.chunk.text_orig))) return 'quoted';
  return '';
}

// One in-memory response, reusable only on the next route from its reader.
// Keep data rather than rendered HTML so reading-mode changes still apply.
let lastPunctuatedSearch = null;
function markPunctuatedReturn(back, revision) {
  if (lastPunctuatedSearch?.hash === back) lastPunctuatedSearch.returnRevision = revision + 1;
}

async function readEvidenceStream(args, signal, preview) {
  const response=await fetch('/api/desktop/search-stream?'+qs(args), {signal});
  if (!response.ok || !response.body) throw new Error('无法读取检索结果');
  const reader=response.body.getReader(), decoder=new TextDecoder();
  let pending='';
  try {
    while (true) {
      const {done,value}=await reader.read();
      pending+=decoder.decode(value,{stream:!done});
      const lines=pending.split('\n');
      pending=lines.pop();
      for (const line of lines) {
        const event=JSON.parse(line);
        if (event.stage==='error') throw new Error(event.value);
        if (event.stage==='final') return event.value;
        if (event.stage==='preview') preview(event.value);
      }
      if (done) throw new Error('检索连接已中断');
    }
  } finally { reader.releaseLock(); }
}

async function punctuatedSearchView(params, revision, semantic = false) {
  if (params.source === 'original' || params.edition) return false;
  const boot = window.YindeBoot ? await window.YindeBoot : {mode:'api'};
  if (revision !== routeRevision) return true;
  if (boot.mode !== 'api') return false;
  let status;
  try { status = await api('/api/punctuated/search/status'); }
  catch (_) { status = {ready:false,reason:'标点版检索服务暂不可用，请使用更新后的桌面版，或明确选择原底本检索。'}; }
  if (revision !== routeRevision) return true;
  const route = 'search';
  const original = `#/${route}?${qs({q:params.q,book:params.book,source:'original'})}`;
  const view = $('#view');
  if (!status.ready) {
    view.innerHTML = `<h1>标点版检索</h1><p>${esc(status.reason)}</p><a class="btn" href="${original}">检索原底本</a>`;
    return true;
  }
  const books = await getBooks();
  if (revision !== routeRevision) return true;
  await loadSearchHistory();
  if (revision !== routeRevision) return true;
  view.innerHTML = `<div class="page-heading"><p class="eyebrow">标点版优先 · 独立版本</p>
    <h1>搜索史料</h1>
    <p>输入词句或直接提问，查找有出处的史料。</p></div>
    <form id="punctuatedSearchForm" class="searchbar"><div class="search-main">
      <input id="punctuatedSearchQuery" aria-label="搜索史料或提问" maxlength="300" required value="${esc(params.q || '')}" placeholder="输入人物、事件、原文或问题">
      <button class="btn primary">搜索</button></div><details><summary>检索选项</summary><div class="controls">
      <label>史书 <select id="punctuatedSearchBook"><option value="">全部标点史书</option>${books.map(b=>`<option value="${esc(b.book_id)}" ${params.book===b.book_id?'selected':''}>${esc(b.title)}${status.manifest.book_chunks[b.book_id]?'':'（暂无标点版）'}</option>`).join('')}</select></label>
      <a href="${original}">原底本对照检索</a></div></details></form>
    ${searchHistoryHtml()}
    <p class="quiet">覆盖 ${num(status.manifest.books)} 部、${num(status.manifest.pages)} 篇。未命中不代表原书没有记载。</p>
    <div id="punctuatedSearchResult" aria-live="polite"></div>`;
  const library = JSON.stringify(status.manifest.library);
  async function search(page=1, record=false, returning=false) {
    const query=$('#punctuatedSearchQuery').value.trim();
    if (!query) return;
    const bookSelect=$('#punctuatedSearchBook');
    const book=bookSelect.value;
    const strategy=unifiedSearchStrategy(query,params.strategy);
    if (record) {
      void recordSearchHistory({q:query,book,
        bookLabel:bookSelect.selectedOptions?.[0]?.textContent||'全部标点史书',
        kind:'punctuated',strategy,at:Date.now()});
    }
    if (historyQaRequest) historyQaRequest.abort();
    const controller=historyQaRequest=new AbortController();
    const box=$('#punctuatedSearchResult');
    const current=()=>revision===routeRevision && historyQaRequest===controller && box===$('#punctuatedSearchResult');
    const args={q:query,book,strategy,page:strategy==='keyword'?page:1};
    const hash=`#/${route}?${qs({...args,strategy:params.strategy})}`;
    const prior=lastPunctuatedSearch;
    lastPunctuatedSearch=null;
    const restore=returning && library && prior?.returnRevision===revision &&
      prior.hash===location.hash && prior.hash===hash && prior.library===library && prior.strategy===strategy;
    history.replaceState(null,'',hash);
    box.setAttribute('aria-busy','true');
    box.textContent=strategy==='evidence'?'正在查找史料并比较上下文，首次加载本地模型可能较慢…':
      strategy==='keyword'?'正在查找史料…':'正在寻找相关史料，首次加载本地模型可能较慢…';
    let preview=null;
    function showPreview(value) {
      if (!current()) return;
      preview=value;
      box.innerHTML='<section class="search-preview"><p role="status">以下为初步匹配，正在核对上下文。核对后顺序可能变化。</p>'+
        punctuatedSearchResults(value)+'</section>';
      bindPunctuatedCitations(box);
    }
    if (!restore) { prior?.stream?.abort(); prior?.result?.stopReading?.(); }
    try {
      let result;
      if (restore && prior.pending) {
        lastPunctuatedSearch=prior;
        prior.notify=showPreview;
        controller.signal.addEventListener('abort',()=>{prior.notify=null;},{once:true});
        if (prior.preview) showPreview(prior.preview);
        result=await prior.pending;
      } else if (restore) {
        result=prior.result;
      } else if (window.YindeSearchStream && strategy==='evidence') {
        // Reading a source aborts the view controller, not this one pending request.
        const stream=new AbortController();
        const entry={hash,library,strategy,stream,notify:showPreview};
        controller.signal.addEventListener('abort',()=>{entry.notify=null;},{once:true});
        lastPunctuatedSearch=entry;
        entry.pending=readEvidenceStream(args,stream.signal,value=>{
          entry.preview=value;
          entry.notify?.(value);
        }).finally(()=>{entry.notify=null;});
        result=await entry.pending;
      } else {
        result=await api('/api/punctuated/search?'+qs(args),{signal:controller.signal});
      }
      if (!current()) return;
      if (preview && (!result.hits?.length || result.evidence_unavailable)) {
        throw new Error('上下文核对未完成');
      }
      const expansion=restore ? null : phraseExpansion(query,params.strategy,page,result);
      let literal=restore ? prior.literal : null, expansionNote='';
      if (expansion) {
        box.textContent=expansion==='empty'?'未找到直接匹配，正在查找相关史料…':
          '字面匹配来自引语或注释，正在查找其他记载…';
        try {
          const supplemental=await api('/api/punctuated/search?'+qs({...args,strategy:'evidence'}),{signal:controller.signal});
          if (!current()) return;
          if (supplemental.hits.length) {
            if (expansion!=='empty') literal=result;
            result=supplemental;
          }
        } catch (error) {
          if (!current() || error.name==='AbortError') return;
          expansionNote='<p class="quiet">相关史料补查暂不可用。</p>';
        }
      }
      const literalResults=literal ? '<details class="literal-search-matches"><summary>查看字面匹配</summary>'+punctuatedSearchResults(literal)+'</details>' : '';
      const parallel=strategy==='evidence' && comparisonPanel(query,result.hits || [],hash,books);
      const reading=!parallel?.missing && window.YindeSearchStream && strategy==='evidence' && result.reading_snapshot;
      box.innerHTML=(parallel?.html || '')+(reading?'<section class="polity-evidence" data-reading aria-live="polite"></section>':'')+
        punctuatedSearchResults(result)+expansionNote+literalResults;
      if (reading) startDesktopReading(box.querySelector('[data-reading]'),result,current,hash);
      if (library && !expansionNote && !result.evidence_unavailable)
        lastPunctuatedSearch={hash,library,strategy,result,literal};
      bindPunctuatedCitations(box);
      for (const button of box.querySelectorAll('[data-search-page]')) button.addEventListener('click',()=>search(Number(button.dataset.searchPage)));
    } catch (error) {
      if (current() && error.name!=='AbortError') {
        if (preview) {
          const note=box.querySelector('.search-preview [role="status"]');
          if (note) note.textContent='上下文核对未完成，以下仅供查阅。请重新搜索以重试。';
        } else {
          lastPunctuatedSearch=null;
          box.textContent=error.message;
        }
      }
    } finally { if(current())box.setAttribute('aria-busy','false'); }
  }
  $('#punctuatedSearchForm').addEventListener('submit',event=>{event.preventDefault();return search(1,true);});
  if(params.q)await search(Math.max(1,Number(params.page)||1),false,true);
  return true;
}

function punctuatedHitLink(chunk, returnTo) {
  const part=chunk.parts?.[0];
  const ranges=chunk.parts?.length>1?JSON.stringify(chunk.parts.map(p=>[p.block_index,p.start,p.end])):undefined;
  return `#/punctuated/${Number(chunk.page_id)}?${qs({block:part?.block_index,start:part?.start,end:part?.end,back:returnTo,
    ranges,rev:chunk.revision_id,sha:chunk.source_sha256})}`;
}

// Explicit two-book searches only. A chapter label is not a separate work.
function comparisonTitles(query) {
  const names=[...query.matchAll(/《([^《》]+)》/gu)].map(m=>m[1].split(/[·・•‧]/u)[0].trim());
  if (names.length!==2 || !names.every(Boolean) || searchSimplified(names[0])===searchSimplified(names[1])) return null;
  return names;
}

// Bounded longest common subsequence on original characters. Ignore punctuation
// for alignment, never normalize characters in the displayed edition.
function alignWitnesses(left,right) {
  const letters=side=>side.chars.map((ch,i)=>({ch,i})).filter(x=>/[\p{L}\p{N}]/u.test(x.ch));
  const a=letters(left), b=letters(right), width=b.length+1;
  const dp=new Uint16Array((a.length+1)*width);
  for (let i=a.length-1;i>=0;i--) for (let j=b.length-1;j>=0;j--) {
    const k=i*width+j;
    dp[k]=a[i].ch===b[j].ch ? 1+dp[k+width+1] : Math.max(dp[k+width],dp[k+1]);
  }
  const pairs=[];
  let i=0,j=0;
  while (i<a.length && j<b.length) {
    if (a[i].ch===b[j].ch) pairs.push([i++,j++]);
    else if (dp[(i+1)*width+j]>=dp[i*width+j+1]) i++;
    else j++;
  }
  // Only consecutive runs are anchors. A lone repeated character is weak evidence.
  const marks=[new Map(),new Map()];
  let score=0;
  for (let k=0;k<pairs.length;) {
    let end=k+1;
    while (end<pairs.length && pairs[end][0]===pairs[end-1][0]+1 && pairs[end][1]===pairs[end-1][1]+1) end++;
    if (end-k>=2) {
      score+=end-k;
      for (let n=k;n<end;n++) {
        marks[0].set(a[pairs[n][0]].i,'shared');
        marks[1].set(b[pairs[n][1]].i,'shared');
      }
    }
    k=end;
  }
  // A phrase may move across a neighbouring clause. Recover exact local
  // matches independently of sequence order, without crossing punctuation.
  const originals=[left.chars.join(''),right.chars.join('')];
  [left,right].forEach((side,index)=>{
    for (let n=0;n+2<side.chars.length;n++) {
      const word=side.chars.slice(n,n+3).join('');
      if (!/^[\p{L}\p{N}]{3}$/u.test(word) || !originals[1-index].includes(word)) continue;
      for (let j=n;j<n+3;j++) if (!marks[index].has(j)) {
        marks[index].set(j,'shared');
        score+=0.5;
      }
    }
  });
  if (score<4) return null;
  [a,b].forEach((letters,side)=>{
    const indices=[...marks[side].keys()].sort((x,y)=>x-y);
    for (const {i} of letters) {
      if (i>indices[0] && i<indices.at(-1) && !marks[side].has(i)) marks[side].set(i,'variant');
    }
  });
  return {score,marks};
}

function comparisonPanel(query,hits,back,books=[]) {
  const titles=comparisonTitles(query);
  if (!titles) return null;
  const candidates=hits.slice(0,5).map(({chunk:c},i)=>({c,rank:i+1})).filter(({c})=>
    c?.layer==='body' && c.parts?.length && c.text_orig && c.page_id && c.revision_id && c.source_sha256);
  const rows=titles.map(name=>candidates.filter(({c})=>
    [c.book_title,c.title.split('/')[0]].some(t=>t && searchSimplified(t.trim())===searchSimplified(name)))
    .map(row=>({...row,chars:Array.from(row.c.text_orig).slice(0,512)})));
  // Two chapter titles in one work must not block the normal reading flow.
  if (rows.every(row=>!row.length) && books.length &&
      !titles.some(t=>books.some(b=>searchSimplified(b.title)===searchSimplified(t)))) return null;
  const missing=rows.some(row=>!row.length);
  let selected=rows.map(row=>row[0]), best=null;
  for (const a of rows[0]) for (const b of rows[1]) {
    if (a.c.book_id===b.c.book_id) continue;
    const aligned=alignWitnesses(a,b);
    if (aligned && (!best || aligned.score>best.score)) {
      selected=[a,b];
      best=aligned;
    }
  }
  if (!missing && selected[0].c.book_id===selected[1].c.book_id) return null;

  function column(row,i) {
    if (!row) return '<article><h4>《'+esc(titles[i])+'》</h4><p>前五条未见该书可定位的正文。可单独检索此书。</p></article>';
    const {c,rank,chars}=row;
    let text='',kind='';
    chars.forEach((ch,j)=>{
      const next=best?.marks[i].get(j) || '';
      if (kind!==next || next==='variant') {
        if (kind) text+='</span>';
        if (next) text+='<span class="parallel-'+next+'">';
        kind=next;
      }
      text+=esc(ch);
    });
    if (kind) text+='</span>';
    if (chars.join('')!==c.text_orig) text+='…';
    return '<article><h4>'+esc(c.title)+'</h4><p class="quiet">第 '+rank+' 条 · 维基文库标点本 · 修订 '+esc(c.revision_id)+
      '</p><div class="parallel-text">'+text+'</div><a href="'+esc(punctuatedHitLink(c,back))+'">定位原文</a></article>';
  }
  const note=missing?'材料未齐，本次暂停双书释读。未命中不代表原书无记载。':
    best?'<span class="parallel-shared">相同字串</span>　<span class="parallel-variant">未对齐用字</span>　按字面对齐，不能据此判定史实异同。':
      '未找到足够的共同字串，按各书排名展示。请核对是否为同一事件。';
  return {missing,html:'<section class="card parallel-reading"><h3>两书对读</h3><p class="quiet">前五条正文候选 · 保留原字　'+note+
    '</p><div class="parallel-columns">'+selected.map(column).join('')+'</div></section>'};
}

function punctuatedDissuasionEvidence(hit, returnTo) {
  const evidence = hit.evidence_audit?.attached_evidence?.find(item => item.support === 'dissuasion');
  if (!evidence) return '';
  const chunks = [hit.chunk, ...(hit.context_chunks || [])];
  const labels = { speaker: '发言人', recipient: '受议者', action: '所议行动', detail: '理由' };
  const items = Object.entries(labels).map(([key, label]) => {
    const ref = evidence[key];
    const chunk = chunks.find(item => item.chunk_id === ref.chunk_id);
    if (!chunk) return '';
    let offset = 0;
    const parts = [];
    for (const part of chunk.parts || []) {
      const size = part.end - part.start;
      const start = Math.max(ref.start, offset) - offset;
      const end = Math.min(ref.end, offset + size) - offset;
      if (start < end) parts.push({ block_index: part.block_index, start: part.start + start, end: part.start + end });
      offset += size;
    }
    const quote = readingTextHtml(ref.quote, { pb: false });
    const link = parts.length ? ' · <a href="' + punctuatedHitLink({ ...chunk, parts }, returnTo) + '">定位原文</a>' : '';
    return '<dt>' + label + '</dt><dd>' + quote + link + '</dd>';
  });
  return '<dl class="dissuasion-evidence">' + items.join('') + '</dl>';
}

function punctuatedPolityEvidence(evidence, returnTo, advice=false) {
  if (!evidence) return '';
  const supported = evidence.status === 'supported';
  const label = supported ? '有原文依据' : '尚未确认';
  const entries = Object.entries(evidence.citations);
  const primary = ['劝谏理由', '出兵对手', '事发时在位', '政权名称依据'];
  if (advice) primary.unshift('劝谏人', '所劝对象', '所议行动', '原文叙述的撤城背景');
  if (!evidence.citations['事发时在位']) primary.push('战事纪年', '即位记载', '在位终点');
  const item = (role, ref) => {
    const parts = ref.ranges.map(([block_index, start, end]) => ({block_index, start, end}));
    const href = punctuatedHitLink({...ref, parts}, returnTo);
    return `<dt>${esc(role)}</dt><dd>${readingTextHtml(ref.quote,{pb:false})} · <a href="${href}">定位原文</a></dd>`;
  };
  const selected = primary.filter(role => evidence.citations[role])
    .map(role => item(role, evidence.citations[role])).join('');
  const more = entries.filter(([role]) => !primary.includes(role))
    .map(([role, ref]) => item(role, ref)).join('');
  const date = supported && evidence.year != null ? `<p>${esc(evidence.era)}（${num(evidence.year)} 年），当时的对手是${esc(evidence.polity)}的${esc(evidence.ruler)}。</p>` : '';
  return `<section class="polity-evidence" data-status="${esc(evidence.status)}">
    <p><strong>${label}</strong> · ${esc(evidence.message)}</p>${date}
    ${selected ? `<dl class="dissuasion-evidence">${selected}</dl>` : ''}
    ${more ? `<details><summary>${advice?'其他出处':'身份、在位与战事互证'}</summary><dl class="dissuasion-evidence">${more}</dl></details>` : ''}
    </section>`;
}

function punctuatedEvidenceCitations(citations, returnTo) {
  return Object.entries(citations).map(([label, ref]) => {
    const parts = ref.ranges.map(([block_index, start, end]) => ({block_index, start, end}));
    const href = punctuatedHitLink({...ref, parts}, returnTo);
    return `<dt>${esc(label)}</dt><dd>${readingTextHtml(ref.quote,{pb:false})} · <a href="${href}">定位原文</a></dd>`;
  }).join('');
}

function punctuatedCampaignEvidence(evidence, returnTo) {
  if (!evidence) return '';
  return `<section class="polity-evidence" data-status="supported">
    <p><strong>有原文依据</strong> · ${esc(evidence.message)}</p>
    <dl class="dissuasion-evidence">${punctuatedEvidenceCitations(evidence.citations, returnTo)}</dl>
  </section>`;
}

function punctuatedActivityEvidence(evidence, returnTo) {
  if (!evidence) return '';
  const entries = punctuatedEvidenceCitations(evidence.citations, returnTo);
  const identity = evidence.identity;
  return `<section class="polity-evidence" data-status="supported">
    <p><strong>有原文依据</strong> · ${esc(evidence.person)}${esc(evidence.summary || '在这次围城中的行动')}</p>
    <dl class="dissuasion-evidence">${entries}
      ${identity ? `<dt>人物出处</dt><dd>${readingTextHtml(identity.quote,{pb:false})} · ${punctuatedSourceLink(identity.source_url,'本纪固定版本')}</dd>` : ''}
    </dl></section>`;
}

function punctuatedHitContext(hit, returnTo) {
  const c=hit.chunk;
  const scope=['page_id','book_id','revision_id','source_sha256','layer','heading'];
  const neighbors=(hit.context_chunks||[]).filter(n=>n.chunk_id!==c.chunk_id && scope.every(key=>n[key]===c[key]));
  if(!neighbors.length)return '';
  const ordered=[...neighbors,c].sort((a,b)=>a.chunk_id-b.chunk_id);
  return `<details><summary>展开相邻原文</summary>${ordered.map(n=>{
    const label=n.chunk_id===c.chunk_id?'命中片段':n.chunk_id<c.chunk_id?'前文':'后文';
    return `<p class="quiet">${label} · <a href="${punctuatedHitLink(n,returnTo)}">在篇章中定位</a></p>
      <p class="blk-text">${readingTextHtml(n.text_orig,{pb:false})}</p>`;
  }).join('')}</details>`;
}

function spellingSuggestionHtml(notice, returnTo) {
  if(!notice) return '';
  const {name, opening, witnesses}=notice;
  const target='#/search?'+qs({q:opening.name,strategy:'keyword'});
  const evidence=witnesses.map(ref=>
    `<li><a href="${esc(punctuatedHitLink(ref,returnTo))}">${esc(ref.title)}</a> · ${esc(ref.quote)}</li>`).join('');
  return `<details class="card"><summary>你指的是${esc(opening.title)}中的「${esc(opening.name)}」吗？</summary>
    <p>两处引文相近，尚不能确定「${esc(name)}」和「${esc(opening.name)}」是同一人。以下保留原字。</p>
    <ul>${evidence}</ul>
    <a href="${esc(punctuatedHitLink(opening,returnTo))}">查看传记开篇</a> · <a href="${esc(target)}">改查「${esc(opening.name)}」</a></details>`;
}

function punctuatedSearchResults(result) {
  // Carry the complete search state with the source link, including pagination
  // and strategy. This also works after refreshing or opening a new tab.
  const returnTo=/^#\/(?:search|semantic|history-qa)(?:\?|$)/.test(location.hash)
    ? location.hash : `#/${result.mode==='keyword'?'search':'semantic'}?${qs({q:result.query,book:result.book,strategy:result.mode,page:result.page})}`;
  const old=`#/search?${qs({q:result.query,book:result.book,source:'original'})}`;
  if (!result.book_available) return `<p>这部史书尚未收录标点版本。</p><a class="btn" href="${old}">检索所收原底本</a>`;
  const pipeline=result.evidence_pipeline;
  const hasClues=pipeline && result.hits.some(hit=>{
    const evidence=hit.advice_evidence || hit.polity_evidence;
    return evidence ? evidence.status==='supported' : hit.evidence_audit?.status==='clues_present';
  });
  let html=pipeline || result.mode==='preview'?'':`<p class="quiet">${result.mode==='keyword'?`共 ${num(result.total)} 个匹配片段 · 第 ${num(result.page)} 页`:`语义候选 ${num(result.candidate_counts.semantic)} 个 · 关键词／规则候选 ${num(result.candidate_counts.keyword)} 个 · 展示前 ${result.hits.length} 个`}
    · ${num(result.elapsed_ms)} ms</p>`;
  if(result.evidence_unavailable)html+='<p role="status">暂时无法核对证据，以下仅展示检索到的史料。</p>';
  html+=spellingSuggestionHtml(result.spelling_suggestion,returnTo);
  if(pipeline?.courtesy_suggestion){
    const {opening,query}=pipeline.courtesy_suggestion;
    const target='#/search?'+qs({q:query,book:result.book,strategy:'evidence'});
    html+=`<p>「${esc(opening.courtesy)}」可能是表字。<a href="${esc(punctuatedHitLink(opening,returnTo))}">${esc(opening.title)} · ${esc(opening.name)}，字${esc(opening.courtesy)}</a> · <a href="${esc(target)}">改用姓名搜索</a></p>`;
  }
  const people=result.people||[];
  if(people.length){
    html+='<h2>列传姓名与表字</h2><p class="quiet">按传题与开篇原句列出，重名及不同版本分别保留。</p>';
    for(const [i,person] of people.entries()){
      if(i===2)html+=`<details><summary>另有 ${people.length-2} 条传记出处</summary>`;
      const link=punctuatedHitLink(person,returnTo);
      html+=`<article class="card"><h3><a href="${esc(link)}">${esc(person.title)} · ${esc(person.name)}（字${esc(person.courtesy)}）</a></h3><p>${readingTextHtml(person.quote,{pb:false})}</p></article>`;
    }
    if(people.length>2)html+='</details>';
  }
  const biographies=result.biographies||[];
  if(biographies.length){
    html+='<h2>人物本纪</h2><p class="quiet">依据本纪开篇的庙号与名讳定位。打开可阅读本卷的连续记载。</p>';
    for(const entry of biographies){
      const continued=(entry.continuations||[]).map(volume=>
        `<li><a href="#/punctuated/${Number(volume.page_id)}?${qs({back:returnTo})}">${esc(volume.title)} · ${esc(volume.label)}</a>
        · ${punctuatedSourceLink(volume.toc_source_url,'目录依据')}</li>`).join('');
      html+=`<article class="card"><h3><a href="#/punctuated/${Number(entry.page_id)}?${qs({back:returnTo})}">${esc(entry.title)}</a></h3><p>${readingTextHtml(entry.quote,{pb:false})}</p>${continued?`<ul>${continued}</ul>`:''}</article>`;
    }
  }
  if(pipeline){
    html+=`<p class="quiet evidence-pipeline-note" data-pipeline-version="${esc(pipeline.version||'')}">${hasClues
      ? '部分史料包含所问要素和句式线索，请结合出处核对。'
      : '本次找到的史料中，尚未确认有片段能回答这个问题。'}</p>`;
    if(pipeline.grounded_fallback?.hypothesis)html+='<p class="quiet">问题尚未完整解析，本次补充了有原文落点的词语线索。</p>';
    if(pipeline.candidate_scan.truncated)html+='<p>主体候选达到扫描上限，可能遗漏史料。</p>';
  }
  if(result.relation_experiment){
    const experiment=result.relation_experiment;
    html+=`<p class="quiet relation-experiment-note">关系线索实验：${experiment.selection==='baseline_fallback'?'未识别到足够的关系线索，本次使用原有语义＋规则扩展结果。':'结合人物、动作、对象与句式寻找候选；尚不能可靠判断人物归属、否定或因果。'}</p>`;
    if(experiment.candidate_scan.truncated)html+='<p class="quiet">关系候选达到本次扫描上限，结果可能遗漏相关史料。</p>';
  }
  if(pipeline && result.hits.length)html+='<h2>史料片段</h2>';
  for(const hit of result.hits){
    const c=hit.chunk;
    // This is a phrase search in another witness, not a claimed passage alignment.
    const phrase=(c.text_orig.match(/[\u3400-\u9fff]{4,}/)||[''])[0].slice(0,10)||result.query;
    const compare=`#/search?${qs({q:phrase,book:c.book_id,source:'original'})}`;
    const read=punctuatedHitLink(c,returnTo);
    const missing=hit.evidence_audit?.missing||[];
    const evidence=hit.advice_evidence || hit.polity_evidence;
    const focus=(!evidence && punctuatedDissuasionEvidence(hit,returnTo)) || (hit.evidence_focus?.selected?`<p class="quiet">重点比较的原文</p><p>${readingTextHtml(hit.evidence_focus.text,{pb:false})}</p>`:'');
    html+=`<article class="card punctuated-search-hit"><h3>《${esc(c.book_title)}》 ${esc(c.title)}</h3>
      <p class="quiet">标点版 · 维基文库录入本 · ${c.layer==='annotation'?'来源注释':'正文'}${c.status==='partial_render'?' · 来源排版异常':c.status==='insufficient_punctuation'?' · 短篇或低标点':''}</p>
      ${hit.channels?.includes('biography')?'<p class="quiet">按本纪记载的姓名与庙号找到</p>':''}
      ${hit.family_context?.length?`<p class="quiet">「${esc(hit.family_context[0].event)}」前有「${esc(hit.family_context[0].kin)}」的记载，可能涉及亲属。</p>`:''}
      ${hit.name_overlap?`<p class="quiet">传题或正文另见<a href="${esc(punctuatedHitLink(hit.name_overlap,returnTo))}">${esc(hit.name_overlap.name)}</a>，未匹配所问动作。</p>`:''}
      ${hit.person_opening?`<p class="quiet"><a href="${esc(punctuatedHitLink(hit.person_opening,returnTo))}">传记开篇 · ${esc(hit.person_opening.name)}${hit.person_opening.courtesy?'，字'+esc(hit.person_opening.courtesy):''}</a> · 仅核对称谓，事件归属请查正文</p>`:''}
      <div class="blk-text">${readingTextHtml(c.text_orig,{pb:false})}</div>
      ${punctuatedPolityEvidence(evidence,returnTo,Boolean(hit.advice_evidence))}
      ${hit.appointment_parallel?`<section class="polity-evidence"><strong>本段引语边界不明，尚未确认。可对照其他史书同句</strong><dl>${punctuatedEvidenceCitations(hit.appointment_parallel,returnTo)}</dl></section>`:''}
      ${hit.role_detail?`<section class="polity-evidence"><strong>${hit.role_detail.reversed?'原文中的行动方向与问句相反':'原文中的作答线索'}</strong><dl>${punctuatedEvidenceCitations(hit.role_detail.citations,returnTo)}</dl></section>`:''}
      ${hit.biography_detail?`<section class="polity-evidence"><strong>${hit.biography_detail.kind==='sequence'?'受杖前后经过 · 原因尚未确认':'本传中的作答线索'}</strong><dl>${punctuatedEvidenceCitations(hit.biography_detail.citations,returnTo)}</dl></section>`:''}
      ${punctuatedCampaignEvidence(hit.evidence_audit?.campaign_evidence,returnTo)}
      ${punctuatedActivityEvidence(hit.evidence_audit?.activity_evidence,returnTo)}
      ${c.status!=='readable'?`<p class="quiet">${esc(c.reason)}</p>`:''}
      ${pipeline||hit.semantic_score==null?'':`<p class="quiet">语义相似分 ${Number(hit.semantic_score).toFixed(3)}（不是正确概率）</p>`}
      <div class="controls"><a class="btn read-link" href="${read}">标点原文与上下文</a>${punctuatedSourceLink(c.source_url,'固定版本出处')}${punctuatedCitation(c,c.text_orig,c.layer)}</div>
      ${punctuatedHitContext(hit,returnTo)}
      <details class="source-detail"><summary>版本信息与底本对照</summary><p>${punctuatedSourceLink(c.history_url,'修订历史')} · ${punctuatedSourceLink(c.license_url,'CC BY-SA 4.0')}</p>
      <p>${esc(c.attribution)}</p><p>修订 ${num(c.revision_id)} · 原文件校验 ${esc(c.source_sha256)} · 片段 ${num(c.chunk_id)}</p>
      <p><a href="${compare}">在原底本查找此句</a>。按片段文字检索，未确认逐句对应。</p></details>
      ${hit.evidence_audit?`<details class="evidence-audit"><summary>检索线索</summary><p>${missing.length?`${esc(missing.join('；'))}。规则未识别不代表原文没有记载。`:'检索规则找到了所问要素和句式线索。'}${hit.context_truncated?' 相关性比较使用的文字有截断。':''}</p>${focus}</details>`:''}</article>`;
  }
  if(!result.hits.length && !biographies.length && !people.length)html+=`<p>标点版本内未找到匹配片段；这不代表史书没有记载。</p><a href="${old}">改查原底本</a>`;
  if(result.mode==='keyword')html+=`<div class="controls">${result.page>1?`<button class="btn" data-search-page="${result.page-1}">上一页</button>`:''}${result.page*result.page_size<result.total?`<button class="btn" data-search-page="${result.page+1}">下一页</button>`:''}</div>`;
  if(result.query_plan)html+=`<details><summary>本次规则线索</summary><p>${esc((result.query_plan.literal_hypotheses||(result.query_plan.clues||[]).map(c=>c.text)).join('、'))}</p><p>规则和相似性仅用于找候选，人物归属与事件关系尚未核实。</p></details>`;
  if(result.trace_id)html+=`<details><summary>本机查询记录</summary><p>${esc(result.trace_id)}</p></details>`;
  return html;
}
function desktopReadingHtml(data, back) {
  const refs=new Map(data.evidence.map(ref=>[ref.id,ref]));
  function links(ids,focus,caption) {
    return ids.map(id=>{
      const ref=refs.get(id);
      if (!ref) return '';
      const parts=(focus?[focus]:ref.ranges).map(([block_index,start,end])=>({block_index,start,end}));
      const url=punctuatedHitLink({...ref,parts},back);
      return '<a href="'+esc(url)+'">'+esc(ref.title)+' · '+esc(caption || id)+'</a>';
    }).join('　');
  }
  const review=data.review, answer=data.answer;
  if (answer.comparison) {
    const {passages,missing}=answer.comparison;
    const title='<strong>本地对读 · 模型选句</strong>';
    if (!passages) return title+'<p>'+(missing?.length ?
      '证据包缺少可核对的正文：'+missing.map(esc).join('、') : '未能选出两侧有效原句')+'，暂不比较。</p>';
    const excerpts=passages.map(p=>'<p>'+links([p.id],p.focus)+'</p><blockquote>'+esc(p.quote)+'</blockquote>').join('');
    const notes=['common','difference'].map((kind,i)=>{
      const item=answer.claims.find(c=>c.kind===kind);
      const text=item ? esc(item.text)+'　'+passages.map(p=>links([p.id],p.focus)).join('　') : '未通过引文核对';
      return '<p><b>'+['共同点','用字差异'][i]+'</b>　'+text+'</p>';
    }).join('');
    return title+excerpts+notes+'<p class="quiet">只核对所选原句中的引文。释读仍为草稿，不能据此判定两书全文一致或互相矛盾。请对照上方段落。</p>';
  }
  const heading={conflict:'回答与引用不符',partial:'部分说法有依据',insufficient:'引用不足以回答',
    unparsed:'尚无法核对这种表述',needs_review:'尚待核对',literal_match:'所核字段与原句一致',
    equivalent:'所核字段的数值一致'}[review.claim_status];
  const notes=new Set();
  for (const row of review.rows||[]) {
    const d=row.detail;
    if (d.result==='echo') continue;
    if (d.field==='linked_appeal') {
      const note=d.label==='relief_only'?'草稿描述了出兵救援，未说明谁去求救。这两句不支持问题中的求救方向。':
        d.label==='response_as_appeal'?'草稿把出兵救援的人当成了求救使者。':'求救使者与原文相符，派遣人身份由程序补查传首。';
      notes.add('<p>'+note+'</p><p>传首写作「'+esc(d.supplement.quote)+'」。'+
        links([d.id],d.supplement.ranges[0],'程序补查')+'</p>');
      for (const [label,part] of [['求救',d.request],['救援',d.response]]) {
        notes.add('<p>'+label+'　'+links([d.id],part.focus)+'</p><blockquote>'+esc(part.quote)+'</blockquote>');
      }
    } else if (d.field==='family_appeal') {
      const anchor=d.identity;
      if (anchor) notes.add('<p>同段前文出现全名 '+esc(d.sender)+'。查看前文　'+
        links([anchor.id],anchor.focus)+'</p><blockquote>'+esc(anchor.quote)+'</blockquote>');
      notes.add('<p>原文写明遣子'+esc(d.envoy)+'向'+esc(d.recipient)+'求救。「'+esc(d.short)+
        '」是否指'+esc(d.sender)+'仍需核对。查看派遣原句　'+links([d.evidence.id],d.evidence.focus)+
        '</p><blockquote>'+esc(d.evidence.quote)+'</blockquote>');
    } else if (d.field==='envoy_list')
      notes.add('<p>原文记载'+esc(d.sender)+'派'+esc(d.envoys.join('、'))+'向'+esc(d.recipient)+'求援。'+
        (d.result==='role_mismatch'?'草稿颠倒了双方。':'草稿未列全使者。')+'</p><blockquote>'+
        esc(d.evidence.quote)+'</blockquote>'+links([d.evidence.id]));
    else if (d.result==='action_conflict')
      notes.add('<p>原文记载送去做人质，不能据此认定为求救。</p><blockquote>'+esc(d.evidence.quote)+'</blockquote>'+links([d.evidence.id]));
    else if (d.result==='count_conflict')
      notes.add('<p>原文为 '+esc(String(d.cited))+' 人，回答写成 '+esc(String(d.stated))+' 人。</p>');
    else if (d.field==='kinship')
      notes.add('<p>原文写作「'+esc(d.value)+'」，完整姓名仍缺旁证。</p>'+links(Object.values(row.direct).flat()));
    else if (row.missing.length)
      notes.add('<p>尚缺直接记载派遣经过的引文 · '+esc(row.missing.join('、'))+'</p>');
    for (const source of d.by_source||[]) {
      const person=source.envoy==='explicit'?'写明'+source.written:source.envoy==='later_short_form_only'?'后文仅见简称':'使者待核';
      const place={explicit:'明写目的地',via_garrison:'目的地由驻地和求援对象推断'}[source.destination]||'目的地待核';
      notes.add('<p>'+links(row.direct[source.book])+' · '+esc(person+'，'+place)+'</p><blockquote>'+esc(source.quote)+'</blockquote>');
      if (source.scene) notes.add('<p class="quiet">守'+esc(source.scene)+'的背景仍需其他原文核实。</p>');
    }
  }
  const prose=answer.claims.map(c=>'<p>'+esc(c.text)+'　'+links(c.evidence_ids)+'</p>').join('');
  const collapse=heading && !['literal_match','equivalent'].includes(review.claim_status);
  return '<strong>本地释读 · '+(heading||'模型草稿，需核对原文')+'</strong>'+[...notes].join('')+
    (prose ? (collapse?'<details><summary>查看模型草稿与引用</summary>'+prose+'</details>':prose):
      '<p>现有史料不足以作答。</p>');
}

function startDesktopReading(panel,result,current,back) {
  const snapshot=result.reading_snapshot;
  const post=(cancel,signal)=>fetch('/api/desktop/reading',{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify({snapshot,cancel}),signal});
  if (!result.readingTask) {
    const controller=new AbortController();
    let finished=false;
    result.stopReading=()=>{
      if (finished || controller.signal.aborted) return;
      controller.abort();
      post(true).catch(()=>{});
    };
    result.readingTask=post(false,controller.signal).then(async response=>{
      const data=await response.json();
      if (!response.ok || data.snapshot!==snapshot) return {error:data.error||'本地释读不可用'};
      return data;
    }).catch(()=>({error:controller.signal.aborted?'已停止释读':'本地释读未完成'}))
      .finally(()=>{finished=true;});
  }
  panel.innerHTML='<span role="status">正在用本机 Qwen 释读，可先阅读下方史料。</span> <button type="button" class="btn">停止释读</button>';
  panel.querySelector('button').addEventListener('click',result.stopReading);
  result.readingTask.then(data=>{
    if (!current() || !panel.isConnected) return;
    if (data.error) panel.textContent=data.error+'。下方史料仍可阅读。';
    else panel.innerHTML=desktopReadingHtml(data,back);
  }).catch(()=>{if (current()) panel.textContent='释读无法显示，下方史料仍可阅读。';});
}
