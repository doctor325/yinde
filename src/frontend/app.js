/* 引得 —— 中文史料全文检索 + 人工检查台（vanilla，无依赖）
 * 路由：#/ home · #/search?q=… · #/p/{id} · #/books · #/book/{id} · #/file/{id} ·
 *       #/read/{id}?row=N（读全文） · #/pending · #/about
 * 文案中文；代码英文。所有列表分页，不一次取全库。
 * 出处只展示数据库真实字段（无则「暂无」），绝不按文件名猜章节；上下文是同文件真实相邻记录。 */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g,
  c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = v => (typeof v === "number" ? v : parseInt(String(v).replace(/,/g, ""), 10) || 0);
const jp = (s, fb) => { try { return s ? JSON.parse(s) : fb; } catch { return fb; } };
const fam = f => (f === "sbck" ? "四部丛刊（SBCK）" : (f || "tls"));

// 显示偏好独立于检索参数；每个片段保留自己的原始字串，切回原文无需逆转换。
let readingMode = "simplified";
let readingSave = Promise.resolve();
try {
  const saved = localStorage.getItem("historyai.readingMode");
  if (saved === "orig" || saved === "simplified") readingMode = saved;
} catch (_) { /* 存储不可用时仍可在当前页面切换。 */ }
if (["orig", "simplified"].includes(window.YindeDesktopMode)) readingMode = window.YindeDesktopMode;
function readingContent(source, opts, terms) {
  let text = source;
  let ok = true;
  if (readingMode === "simplified") {
    // 页码和缺字编码是定位标记，不参与字形转换。
    text = source.split(/(<pb:[^>]*>|&KR[A-Za-z0-9]+;)/g).map(part => {
      if (/^(<pb:|&KR)/.test(part)) return part;
      const converted = window.YindeEngine?.dualText?.simplify(part);
      if (!converted || !converted.ok) { ok = false; return part; }
      return converted.text;
    }).join("");
    if (!ok) text = source;
  }
  const highlights = readingMode === "simplified" && ok && window.YindeEngine?.dualText
    ? terms.map(t => window.YindeEngine.dualText.simplify(t).text) : terms;
  return mark(rich(text, opts), highlights) + (!ok
    ? '<small class="hit-notes">转换未能可靠完成，本段显示原文。</small>' : "");
}
function readingTextHtml(source, opts = { pb: false }, terms = []) {
  source = String(source ?? "");
  const stored = esc(source).replace(/\r/g, '&#13;').replace(/\n/g, '&#10;').replace(/\t/g, '&#9;');
  return `<span data-reading-source="${stored}" data-reading-options="${esc(JSON.stringify(opts))}" data-reading-terms="${esc(JSON.stringify(terms))}">${readingContent(source, opts, terms)}</span>`;
}
function updateReadingControls() {
  for (const id of ["readingMode", "stext", "atext"]) {
    const control = $("#" + id);
    if (control) control.value = readingMode;
  }
  const note = $("#readingModeNote");
  if (note) note.textContent = readingMode === "simplified"
    ? "简体为程序转换，仅供阅读；引用请切换原文核对。"
    : "按收录底本显示，保留原有字形。";
}
window.setReadingMode = value => {
  readingMode = value === "orig" ? "orig" : "simplified";
  try { localStorage.setItem("historyai.readingMode", readingMode); } catch (_) { /* 可选持久化 */ }
  if (window.YindeDesktopMode !== undefined) {
    const selectedMode = readingMode;
    readingSave = readingSave.then(() => fetch("/api/desktop/preferences", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ readingMode: selectedMode }) })).then(r => {
        if (!r.ok) throw new Error("显示偏好未保存");
      }).catch(() => {
        const note = $("#readingModeNote");
        if (note) note.textContent += " 下次启动的显示偏好未能保存。";
      });
  }
  searchState.text = readingMode;
  askState.text = readingMode;
  document.querySelectorAll("[data-reading-source]").forEach(node => {
    node.innerHTML = readingContent(node.dataset.readingSource,
      JSON.parse(node.dataset.readingOptions), JSON.parse(node.dataset.readingTerms));
  });
  updateReadingControls();
};
updateReadingControls();

/* 唯一的取数接缝。两种模式在这里分流，其余代码一行都不知道自己跑在哪：
 *   · API 模式 —— 本地 `python -m api.main` 在跑，原样 fetch（第一到第四阶段的行为）；
 *   · 静态模式 —— 公开站上没有 Python 进程，由 engine/static_api.js 在浏览器里
 *     重放同一组接口，数据结构、错误消息都与真 API 一致（对拍见
 *     scripts/site/check_engine.py 的 static-api 检查）。
 * 模式由 boot.js 探测一次，此后不再逐请求回退 —— 详见 boot.js 的说明。 */
async function api(path, options = {}) {
  const boot = window.YindeBoot ? await window.YindeBoot : { mode: "api" };
  if (options.signal?.aborted) throw new DOMException("请求已取消", "AbortError");
  if (boot.mode === "api") {
    const r = await fetch(path, options);
    const j = await r.json().catch(() => ({ error: r.status === 501
      ? "当前本地服务不支持此请求，请重启引得后端服务后重试（HTTP 501）。"
      : `响应非 JSON（HTTP ${r.status}）` }));
    if (!r.ok || j.error) throw new Error(j.error || `HTTP ${r.status}`);
    return j;
  }
  if (!boot.site) throw new Error(boot.error || "静态模式：数据不可用");
  return boot.site.get(path);   // 出错时抛 Error(消息)，与上面同契约
}
const qs = obj => { const u = new URLSearchParams(); for (const k in obj)
  if (obj[k] !== "" && obj[k] != null) u.set(k, obj[k]); return u.toString(); };

/* 空结果的归因（第六点三阶段）。**只在本地 API 模式下问**：静态模式（公开演示与
 * 本地静态导出）没有 Python 进程，回答不了「语料里到底有没有这个串」——那要全表
 * 计数。那边保持原有文案与横幅（boot.js），本函数返回 null，调用方什么都不做。
 * 出错一律吞掉：归因是锦上添花，不能让它把「没有结果」变成「检索失败」。 */
async function tryDiagnose(q, book, edition, options = {}) {
  const boot = window.YindeBoot ? await window.YindeBoot : { mode: "api" };
  if (boot.mode !== "api" || !q) return null;
  // book/edition 必须一起传：归因的「收录范围」是**按这次检索的范围**算的。
  // 只传 q 会让「在《北齊書》里搜不到」被答成「全库 19 部里没有」——
  // 那正是本阶段要消灭的那种含糊话（§25 情况三）。
  try { return await api(`/api/diagnose?${qs({ q, book, edition })}`, options); }
  catch (e) { return null; }
}

/* 语料收录进度（第六点三阶段）。同样是**只在本地 API 模式问**：真实书单不能进
 * 发布产物（发布闸门判据②），演示站上根本没有这条路由。返回 null 时调用方少画
 * 一块，不报错。快照过期与否由页面自己标注生成时间。 */
async function tryCatalog() {
  const boot = window.YindeBoot ? await window.YindeBoot : { mode: "api" };
  if (boot.mode !== "api") return null;
  try {
    const c = await api("/api/catalog");
    return c && c.available ? c : null;
  } catch (e) { return null; }
}

/* ---------- 会话缓存（stats 60 秒；books 列表本会话内） ---------- */
let statsCache = { t: 0, v: null };
async function getStats() {
  const now = Date.now();
  if (!statsCache.v || now - statsCache.t > 60000)
    statsCache = { t: now, v: await api("/api/stats") };
  return statsCache.v;
}
let booksCache = null;
async function getBooks() {
  if (!booksCache) booksCache = await api("/api/books");
  return booksCache;
}

/* ---------- 文本渲染 ---------- */
// 富文本：<pb:> 可藏可显；¶ 灰；&KR…; 橙；注释候选整段紫
function rich(text, opts = {}) {
  const { pb = true, cand = false, sourceRange } = opts;
  let from = 0, to = 0;
  if (sourceRange) {
    const chars = Array.from(text);
    from = chars.slice(0, sourceRange[0]).join('').length;
    to = from + chars.slice(sourceRange[0], sourceRange[1]).join('').length;
  }
  const renderText = (value, offset) => {
    const start = Math.max(from - offset, 0), end = Math.min(to - offset, value.length);
    if (start >= end) return esc(value);
    return `${esc(value.slice(0, start))}<mark class="punctuated-match">${esc(value.slice(start, end))}</mark>${esc(value.slice(end))}`;
  };
  const re = /(<pb:[^>]*>)|(¶)|(&KR[A-Za-z0-9]+;)/g;
  const parts = [];
  let last = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > last) parts.push(renderText(text.slice(last, m.index), last));
    if (m[1]) parts.push(pb ? `<span class="pbmark">${renderText(m[1], m.index)}</span>` : "");
    else if (m[2]) parts.push(`<span class="para">${renderText(m[2], m.index)}</span>`);
    else parts.push(`<span class="chip kr">${renderText(m[3], m.index)}</span>`);
    last = m.index + m[0].length;
  }
  parts.push(renderText(text.slice(last), last));
  return `<span class="${cand ? "wrap-cand" : ""}">${parts.join("")}</span>`;
}
// 已在转义文本上高亮检索词（检索词已转繁）
function mark(escapedText, terms) {
  const pats = [...new Set(terms)].map(t => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"))
    .filter(Boolean);
  if (!pats.length) return escapedText;
  return escapedText.replace(new RegExp("(" + pats.join("|") + ")", "g"),
    "<mark>$1</mark>");
}
/* ---------- 工具 ---------- */
function chip(txt, cls, title) {
  return `<span class="chip ${cls || ""}"${title ? ` title="${esc(title)}"` : ""}>${esc(txt)}</span>`;
}
function pagerBlock(total, page, pageSize, toFn) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const cur = Math.min(page, pages);
  return `<div class="pager">
    <span>共 <b>${num(total).toLocaleString()}</b> 条 · 第 ${cur} / ${pages} 页</span>
    <span class="spacer"></span>
    <select id="pgSize" title="每页条数" onchange="setPageSize(this.value)">
      ${[20, 50, 100].map(n => `<option value="${n}" ${pageSize === n ? "selected" : ""}>${n}</option>`).join("")}
    </select>
    <button class="btn" onclick="${toFn}(${cur - 1})" ${cur <= 1 ? "disabled" : ""}>← 上一页</button>
    <button class="btn" onclick="${toFn}(${cur + 1})" ${cur >= pages ? "disabled" : ""}>下一页 →</button>
  </div>`;
}
// 每页条数改变：按当前页类型重载（各页保留各自状态）
window.onSize = v => {
  const { seg } = parseHash();
  if (seg[0] === "search") { searchState.pageSize = v; searchState.page = 1; doSearch(); }
  else if (seg[0] === "pending") { pv.pageSize = v; pv.page = 1; pvGo(1); }
  else if (seg[0] === "file" && fv.tab === "recs") { fv.pageSize = v; fv.page = 1; loadRecsPage(); }
};
function setPageSize(v) { window.onSize(+v); }

// source_ref JSON：对象或数组 → 取第一段可读出处
function srcRefOf(s) {
  const arr = Array.isArray(s) ? s : (s ? [s] : []);
  return arr.find(x => x && (x.raw || x.section_ref)) || null;
}
// SELECT * 行 → 前端统一形态（解析 JSON 列）
function rowNorm(r) {
  return { ...r, special_chars: jp(r.special_chars_json, []),
           source_ref: jp(r.source_ref_json, null) };
}
function dataTable(m) {
  const f = (k, v) => `<tr><td class="mono">${k}</td><td>${v == null || v === ""
    ? '<span class="quiet">暂无</span>' : esc(v)}</td></tr>`;
  const sp = m.special_chars || [];
  const sr = srcRefOf(m.source_ref);
  const ctxloc = [m.juan, m.section, m.subsection, m.division, m.ab].filter(Boolean).join(" · ");
  return `<div class="overflow"><table class="dev">
    ${f("passage_id", m.passage_id)}${f("book / file", `${m.book_id} · ${m.file_id}`)}
    ${f("kind 记录类型", m.kind)}${f("layer 层级", m.layer)}${f("status 状态", m.status)}
    ${f("row_no / seq 行号", m.row_no != null ? `${m.row_no} / ${m.seq}` : null)}
    ${f("char_start–end 行内偏移", m.char_start != null && m.char_end != null
      ? `${m.char_start}–${m.char_end}` : null)}
    ${f("卷/篇/节/部字段", ctxloc || null)}
    ${f("text_orig 原文（显示依据）", m.text_orig)}
    ${f("normalized_text 检索文本", m.normalized_text)}
    ${f("pb_raw 页码原样", m.pb_raw)}${f("pb_block / pb_page", m.pb_block != null
      ? `${m.pb_block}${m.pb_page ? ` · ${m.pb_page}` : ""}` : null)}
    ${f("special_chars 缺字码", sp.length ? sp.join(" ") : null)}
    ${f("source_ref 出处", sr ? (sr.raw || "") + (sr.section_ref ? ` → ${sr.section_ref}` : "") : null)}
    ${f("notes 备注", jp(m.notes_json, null) ? JSON.stringify(jp(m.notes_json, null)) : null)}
    ${f("sha256 文件校验", m.sha256)}${f("file_name 原文件", m.file_name)}
  </table></div>`;
}

/* ---------- 路由 ---------- */
function parseHash() {
  const h = location.hash.replace(/^#/, "") || "/";
  const [path, q] = h.split("?");
  const params = {};
  if (q) for (const [k, v] of new URLSearchParams(q)) params[k] = v;
  return { path, seg: path.split("/").filter(Boolean), params };
}
function navActive() {
  const section = parseHash().seg[0] || "home";
  const key = ["book", "read", "file", "punctuated"].includes(section) ? "books" : section === "semantic" ? "search" : section;
  document.querySelectorAll("nav a").forEach(a =>
    a.classList.toggle("active",
      a.dataset.nav === key || (key === "p" && a.dataset.nav === "search")));
}
let routeRevision = 0;
let historyQaRequest = null;
function setReaderBack(destination, label = "返回", throughHistory = false) {
  const link = $("#readerBack");
  if (!link) return;
  link.hidden = !destination;
  link.onclick = null;
  if (!destination) {
    link.removeAttribute("href");
    return;
  }
  link.href = destination;
  link.setAttribute("aria-label", label);
  if (throughHistory) {
    link.onclick = event => {
      if (history.length <= 1 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      history.back();
    };
  }
}

async function route() {
  const revision = ++routeRevision;
  const hash = location.hash;
  cancelSearch();
  if (historyQaRequest) historyQaRequest.abort();
  historyQaRequest = null;
  setReaderBack(null);
  navActive();
  const { seg, params } = parseHash();
  const view = $("#view");
  try {
    if (!seg.length || seg[0] === "home") return await homeView();
    if (seg[0] === "search") return await searchView(params, revision, hash);
    if (seg[0] === "ask") return await askView(params);
    if (seg[0] === "history-qa") return await historyQaView(revision);
    if (seg[0] === "semantic") return await semanticView(revision);
    if (seg[0] === "p") return await passageView(+seg[1], params);
    if (seg[0] === "books") return await booksView();
    if (seg[0] === "punctuated") return await punctuatedView(seg[1], params, revision);
    if (seg[0] === "coverage") return await coverageView();
    if (seg[0] === "book") return await bookView(seg[1]);
    if (seg[0] === "file") return await fileView(+seg[1], params);
    if (seg[0] === "read") return await readView(+seg[1], params);
    if (seg[0] === "pending") return await pendingView();
    if (seg[0] === "about") return await aboutView();
    view.innerHTML = `<div class="card">页面不存在：${esc(seg.join("/"))}</div>`;
  } catch (e) {
    if (revision !== routeRevision || hash !== location.hash) return;
    view.innerHTML = `<div class="card"><b>出错了</b><br>${esc(e.message)}<br>
      <a class="backlink" href="#/">← 回首页</a></div>`;
  }
}
window.addEventListener("hashchange", route);

/* ================= 首页 ================= */
async function homeView() {
  const view = $("#view");
  const revision = routeRevision;
  const [st, books] = await Promise.all([getStats(), getBooks()]);
  if (revision !== routeRevision) return;
  let html = `<div class="hero">
    <div class="eyebrow">古籍检索与阅读</div>
    <h1>循字入史</h1>
    <div class="sub">优先阅读标点史料，保留原底本对照与出处。</div>
    <div class="searchline">
      <input id="q" type="search" aria-label="搜索史料或提问" placeholder="输入人物、事件、原文或问题" autocomplete="off">
      <button class="btn primary" onclick="homeSearch()">搜索 <span aria-hidden="true">→</span></button>
    </div>
    <div class="examples"><b>试试：</b>
      <a href="#/search?q=齐桓公">齐桓公</a><a href="#/search?q=管仲">管仲</a>
      <a href="#/search?q=城濮">城濮</a>
    </div>
  </div>
  <div class="home-books">
    <div class="section-heading"><h2>从书中开始</h2><a href="#/books">浏览全部 ${books.length} 部 →</a></div><div class="book-grid">`;
  for (const b of books.slice(0, 6)) {
    html += `<a class="book-card" href="#/book/${encodeURIComponent(b.book_id)}">
      <div class="t">《${esc(b.title)}》</div>
      <div class="n">${esc(b.edition || fam(b.family))}</div>
      <div class="m">浏览收录文本 <span aria-hidden="true">↗</span></div>
    </a>`;
  }
  html += `</div>
    <p><a href="#/punctuated">标点本书库：按卷阅读新增版本 →</a></p>
    <p class="collection-note">原底本收录 ${books.length} 部 · ${num(st.passages).toLocaleString()} 个检索片段（含正文、括注等）；标点版范围在检索页单独列明。
      收录可能不完整，未命中不代表原书没有记载。<a href="#/about">了解来源与范围</a></p>
  </div>`;
  view.innerHTML = html;
  const qi = $("#q");
  qi.addEventListener("keydown", e => { if (e.key === "Enter") homeSearch(); });
}
function homeSearch(word) {
  const v = word ?? $("#q").value.trim();
  if (!v) { $("#q").focus(); return; }
  void recordSearchHistory({
    q: v, book: "", bookLabel: "全部标点史书", kind: "punctuated",
    strategy: typeof unifiedSearchStrategy === "function"
      ? unifiedSearchStrategy(v, undefined) : "keyword",
    at: Date.now(),
  });
  location.hash = `#/search?q=${encodeURIComponent(v)}`;
}

/* Independent local-only evidence/answer experiment. No generated HTML is trusted. */
async function semanticView(revision) {
  if (typeof punctuatedSearchView === 'function' && await punctuatedSearchView(parseHash().params,revision,true)) return;
  const view = $("#view");
  view.innerHTML = '<div class="load">正在检查本地语义索引…</div>';
  let status;
  try { status = await api('/api/experimental/semantic/status'); }
  catch (_) { status = {ready: false, reason: '当前服务未提供本地语义检索，请使用更新后的桌面版。'}; }
  if (revision !== routeRevision) return;
  const books = await getBooks();
  if (revision !== routeRevision) return;
  const supportsExpanded = (status.modes || []).includes('expanded');
  const supportsContextual = (status.modes || []).includes('contextual');
  view.innerHTML = `<div class="page-heading"><p class="eyebrow">原底本 · 本地模型 · 实验</p><h1>按含义寻找史料</h1>
    <p class="quiet">描述想找的人物关系或事件。相似性不能证明史实，结果仍需核对原文。</p></div>
    <p class="collection-note">${esc(status.reason)}${status.ready
      ? ` · ${num(status.manifest.books)}部书，${num(status.manifest.chunks).toLocaleString()}个正文／括注片段` : ''}
      · 仅覆盖已收录语料，<a href="#/about">缺卷与来源说明</a></p>
    <form id="semanticForm" class="card"><label for="semanticQuery">想查什么</label>
      <textarea id="semanticQuery" rows="3" maxlength="300" required style="width:100%;font:inherit"
        placeholder="可以用现代汉语描述事件或关系，不必先猜原文措辞"></textarea>
      <div class="controls"><label>范围 <select id="semanticBook"><option value="">全部史书</option>
        ${books.map(b => `<option value="${esc(b.book_id)}">${esc(b.title)}</option>`).join('')}</select></label>
      <label>方式 <select id="semanticStrategy">${supportsContextual ? '<option value="contextual">片段增强：语义＋上下文</option>' : ''}
        <option value="expanded" ${supportsExpanded ? 'selected' : 'disabled'}>增强：语义＋规则扩展${supportsExpanded ? '' : '（需更新桌面版）'}</option>
        <option value="hybrid" ${supportsExpanded ? '' : 'selected'}>原始混合：语义＋关键词</option>
        <option value="semantic">仅语义</option></select></label>
      <button class="btn primary" ${status.ready ? '' : 'disabled'}>查找史料</button></div>
      <p class="quiet">模型在本机CPU运行；首次加载较慢。此入口不调用生成式模型，也不会上传问题和史料。</p></form>
    <div id="semanticResult" aria-live="polite"></div>`;
  $('#semanticForm').addEventListener('submit', async event => {
    event.preventDefault();
    const query = $('#semanticQuery').value.trim();
    if (!query) return;
    if (historyQaRequest) historyQaRequest.abort();
    const controller = historyQaRequest = new AbortController();
    const box = $('#semanticResult');
    const current = () => revision === routeRevision && historyQaRequest === controller && box === $('#semanticResult');
    box.setAttribute('aria-busy', 'true');
    box.textContent = '正在查找候选并比较相关性…首次查询需要加载本地模型。';
    try {
      const path = '/api/experimental/semantic/search?q=' + encodeURIComponent(query)
        + '&book=' + encodeURIComponent($('#semanticBook').value)
        + '&strategy=' + encodeURIComponent($('#semanticStrategy').value);
      const result = await api(path, {signal: controller.signal});
      if (current()) box.innerHTML = semanticResultsHtml(result);
    } catch (error) {
      if (current() && error.name !== 'AbortError') box.textContent = error.message;
    } finally {
      if (current()) box.setAttribute('aria-busy', 'false');
    }
  });
}

function semanticResultsHtml(result) {
  let html = `<p class="quiet">语义候选 ${num(result.candidate_counts.semantic)} 个，${result.query_plan ? '规则检索' : '关键词'}片段 ${num(result.candidate_counts.keyword_chunks)} 个；
    耗时 ${num(result.elapsed_ms)} ms · ${esc(result.model)} · 未生成回答</p>`;
  for (const hit of result.hits) {
    const c = hit.chunk;
    const first = c.parts[0];
    html += `<article class="card"><h3>《${esc(c.book_title)}》 ${esc(c.section || c.juan || '')}</h3>
      <p class="quiet">${esc(c.edition || '版本未提供')} · ${c.layer === 'commentary_candidate' ? '原刊括注候选，归属未核定' : '正文'}
        ${c.boundary_known ? '' : ' · 篇章边界未知'}</p>
      <div class="blk-text">${readingTextHtml(c.text_orig)}</div>
      <p class="quiet">通道：${hit.channels.map(x => x === 'semantic' ? '语义' : result.query_plan ? '规则检索' : '关键词').join('＋')}
        ${hit.semantic_score == null ? '' : ` · 语义分 ${Number(hit.semantic_score).toFixed(3)}（不是正确概率）`}</p>
      <a class="btn" href="#/p/${Number(first.passage_id)}?ctx=1">原文出处与上下文</a>
      <details class="source-detail"><summary>定位与检索信息</summary><p>${esc(c.origin_path)} · 行 ${num(c.row_first)}–${num(c.row_last)}</p>
        <p>来源校验 ${esc(c.sha256)} · 片段 ${num(c.chunk_id)} · ${c.parts.length}条记录或记录切片</p>
        <p>通道内名次 ${esc(JSON.stringify(hit.ranks))}；融合分 ${Number(hit.rrf).toFixed(5)}</p>
        ${hit.context_clues ? `<p>片段内线索：${esc(hit.context_clues.anchors_present.join('、'))}；动作表达：${esc(hit.context_clues.relations_present.join('、') || '未命中')}；主体与关系尚未核实。</p>` : ''}</details></article>`;
  }
  if (!result.hits.length) html += '<p>当前范围没有可展示的候选。</p>';
  if (result.query_plan) {
    const plan = result.query_plan;
    html += `<details><summary>本次检索线索</summary><p>字面线索：${esc((plan.literal_hypotheses || []).join('、') || '未提取到')}</p>
      <p>关系表达：${esc((plan.relation_terms || []).join('、') || '未识别')}</p>
      ${result.lexical_backend === 'variant-like-prefilter-v1' ? '<p>索引加速：保留原匹配规则与排序。</p>' : ''}
      ${plan.retrieval_unit === 'source_chunk' ? '<p>检索单位：原文片段（保留出处与层级边界）。</p>' : ''}
      ${plan.substring_ambiguities?.length ? '<p>部分线索来自词组切分，身份或指代仍有歧义。</p>' : ''}</details>`;
  }
  html += result.notes.map(note => `<p class="quiet">${esc(note)}</p>`).join('');
  if (result.trace_id) html += `<details><summary>本机查询记录</summary><p class="quiet">${esc(result.trace_id)}</p></details>`;
  return html;
}

async function historyQaView(revision) {
  if (typeof punctuatedSearchView === 'function' && await punctuatedSearchView(parseHash().params,revision,true)) return;
  const view = $("#view");
  const boot = window.YindeBoot ? await window.YindeBoot : { mode: "api" };
  if (revision !== routeRevision) return;
  if (boot.mode !== "api") {
    view.innerHTML = `<h1>历史问答实验</h1><p>此功能需要本地 Python 服务。静态站点不调用模型，也不读取真实史料。</p>`;
    return;
  }
  const books = await getBooks();
  if (revision !== routeRevision) return;
  view.innerHTML = `<h1>历史问答实验</h1><p class="quiet">本入口检索原底本。<a href="#/semantic">返回标点版检索</a></p>
    <p class="quiet">先查看候选史料与上下文，再根据证据形成回答。</p>
    <form id="historyQaForm">
      <label for="historyQaQuestion">你想了解什么历史问题？</label>
      <textarea id="historyQaQuestion" rows="3" maxlength="500" required
        style="width:100%;box-sizing:border-box" placeholder="描述事件、人物，以及你想了解的时间、经过或原因"></textarea>
      <div class="filters"><label>史料范围 <select id="historyQaBook"><option value="">全部收录</option>
        ${books.map(b => `<option value="${esc(b.book_id)}">${esc(b.title)}</option>`).join("")}</select></label>
        <label><input type="checkbox" id="historyQaGenerate"> 使用已配置的 AI 生成回答草稿</label>
      </div>
      <p class="quiet">默认仅本地检索。勾选 AI 后会把问题及选中的原文发送给服务端配置的模型；未配置时不可调用。</p>
      <button class="btn primary" type="submit">查找史料</button>
    </form><div id="historyQaResult" aria-live="polite"></div>`;
  $("#historyQaForm").addEventListener("submit", async event => {
    event.preventDefault();
    const text = $("#historyQaQuestion").value.trim();
    if (!text) return;
    if (historyQaRequest) historyQaRequest.abort();
    const controller = new AbortController();
    historyQaRequest = controller;
    const box = $("#historyQaResult");
    const current = () => revision === routeRevision && historyQaRequest === controller
      && box === $("#historyQaResult");
    box.setAttribute("aria-busy", "true");
    box.textContent = "正在查找史料与上下文…";
    try {
      const result = await api("/api/experimental/history-qa", {
        method: "POST", signal: controller.signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: text, book: $("#historyQaBook").value,
                               generate: $("#historyQaGenerate").checked })
      });
      if (current()) box.innerHTML = historyQaHtml(result);
    } catch (error) {
      if (current() && error.name !== "AbortError") box.textContent = error.message;
    } finally {
      if (current()) box.setAttribute("aria-busy", "false");
    }
  });
}

function historyQaHtml(result) {
  const plan = result.plan;
  let html = `<h2>${result.answer ? "回答草稿" : "候选史料"}</h2>`;
  if (plan.clarification) html += `<p>${esc(plan.clarification)}</p>`;
  if (result.answer) {
    html += `<p class="quiet">引文存在性及逐字匹配已检查；结论是否受史料支持尚未核验。</p>`;
    for (const claim of result.answer.claims) {
      const label = { record: "记载概述", inference: "解释性推断", disagreement: "记载差异" }[claim.kind];
      html += `<div class="card"><span class="quiet">${esc(label)}</span><p>${esc(claim.text)}</p>`;
      for (const cite of claim.citations) {
        // Build only local links from validated numeric IDs, never model URLs.
        html += `<blockquote>${esc(cite.quote)} <a href="#/p/${Number(cite.passage_id)}?ctx=1">查看原文</a></blockquote>`;
      }
      html += `</div>`;
    }
    html += result.answer.limitations.map(x => `<p class="quiet">${esc(x)}</p>`).join("");
  } else {
    html += `<p class="quiet">本次没有生成回答。以下为检索候选，出现相关文字不等于已证明事件或因果关系。</p>`;
  }
  html += `<details><summary>查看检索计划与取样范围</summary>
    <p>计划来源：${result.planner === "model" ? "模型检索假设" : "本地规则（未接入语义理解）"}</p>
    <p>实体：${esc(plan.entities.join("、") || "未可靠识别")}；关系词：${esc(plan.relation_terms.join("、") || "未识别")}</p>
    <p>语料中存在的检索词：${esc((plan.lexical_anchors || []).join("、") || "无额外词项")}（词面命中，不表示人物或事件已消歧）</p>
    ${result.searches.map(s => `<p>${esc(s.query)}：命中 ${num(s.total)} 条，取样 ${num(s.sampled)} 条</p>`).join("")}
    ${result.trace ? `<p>查询记录：${esc(result.trace.id)} · ${result.trace.saved ? "已保存本机日志" : "日志未保存"}</p>` : ""}
    <p>上下文词面检查保留在证据包中；时间、地点与人物归属尚未作语义核验。</p></details>`;
  for (const evidence of result.evidence) {
    html += `<article class="card"><h3>《${esc(evidence.book_title)}》 ${esc(evidence.edition || "版本未提供")}</h3>
      <p class="quiet">${esc([evidence.juan, evidence.section].filter(Boolean).join(" · ") || "篇卷信息未提供")}
      ${evidence.boundary_known ? "" : " · 上下文篇章边界未核定"}</p>`;
    // Preserve original order and annotation boundaries, while avoiding one
    // paragraph per database fragment. Every original record remains accessible.
    const runs = [];
    for (const row of evidence.records) {
      const annotation = row.layer === "commentary_candidate";
      if (!runs.length || runs[runs.length - 1].annotation !== annotation)
        runs.push({ annotation, text: "" });
      runs[runs.length - 1].text += row.text_orig || "";
    }
    for (const run of runs) html += `<p>${run.annotation ? '<span class="quiet">原刊括注（归属未核定）</span> ' : ""}
      ${readingTextHtml(run.text, { pb: false, cand: run.annotation })}</p>`;
    html += `<details><summary>逐条原文与出处</summary>${evidence.records.map(row =>
      `<p>${esc(row.text_orig || "")} <a href="#/p/${Number(row.passage_id)}?ctx=1">出处</a></p>`).join("")}</details>`;
    html += `</article>`;
  }
  if (!result.evidence.length) html += `<p>本轮未找到可展示的候选史料，可以补充人物、事件名或缩小史料范围。</p>`;
  html += result.notes.map(x => `<p class="quiet">${esc(x)}</p>`).join("");
  html += `<p class="quiet">耗时 ${num(result.metrics.elapsed_ms)} ms · 模型调用 ${num(result.metrics.model_calls)} 次</p>`;
  return html;
}

/* ================= 全文检索 ================= */
/* 第三阶段：一个结果 = 一个「史料片段」（Result Block），不再是单条短句。
 * 正文仍是数据库里的 text_orig 原样相接——不生成、不润色、不补标点。 */
const BLOCK_MODES = [["short", "简短"], ["standard", "标准"], ["long", "完整"]];
const MODE_TIP = {
  short: "简短：每段尽量收敛到约 120 字，适合快速扫读",
  standard: "标准：每段尽量给到约 420 字，能读出一件事的来龙去脉",
  long: "完整：每段尽量给到约 1200 字，接近一整段史料的完整体量",
};
let searchState = { q: "", book: "", edition: "", page: 1, pageSize: 20,
                    mode: "standard", text: readingMode, total: 0, hitTotal: 0,
                    terms: [], simpleTerms: [], results: [], items: [] };
let activeSearch = null;
function cancelSearch() {
  if (activeSearch) {
    activeSearch.controller.abort();
    activeSearch.box.setAttribute("aria-busy", "false");
  }
  activeSearch = null;
  searchState.lastRes = null;
}
function isCurrentSearch(request) {
  return request && activeSearch === request &&
    request.revision === routeRevision && request.hash === location.hash &&
    request.box === $("#result");
}

/* ---------- 搜索历史（本机） ----------
 * 只记录主搜索框的检索，不上传。桌面版每次启动用随机端口，localStorage 的
 * origin 会变，所以桌面版走本机后端 JSON；网页/静态模式用 localStorage。
 * 历史是可选功能：读不到或存不下都不影响检索本身。 */
const SEARCH_HISTORY_KEY = "historyai.searchHistory";
const SEARCH_HISTORY_LIMIT = 100;
const SEARCH_HISTORY_KINDS = new Set(["punctuated", "original"]);
const SEARCH_HISTORY_STRATEGIES = new Set(
  ["keyword", "expanded", "evidence", "relation", "hybrid", "semantic", "original"]);
let searchHistory = null;
let searchHistoryPromise = null;
let searchHistorySave = Promise.resolve();
let searchHistoryLoadError = false;
let searchHistorySaveError = false;

function historyKey(item) {
  return JSON.stringify([item.kind, item.q, item.book, item.edition]);
}
function sanitizeSearchHistory(value) {
  if (!Array.isArray(value)) return [];
  const seen = new Set(), out = [];
  for (const raw of value) {
    if (!raw || typeof raw !== "object") continue;
    const q = typeof raw.q === "string" ? raw.q.trim() : "";
    if (!q || q.length > 300) continue;
    const kind = SEARCH_HISTORY_KINDS.has(raw.kind) ? raw.kind : "";
    if (!kind) continue;
    const book = typeof raw.book === "string" ? raw.book.trim().slice(0, 64) : "";
    const bookLabel = typeof raw.bookLabel === "string" ? raw.bookLabel.trim().slice(0, 100) : "";
    const edition = kind === "original" && typeof raw.edition === "string"
      ? raw.edition.trim().slice(0, 32) : "";
    let strategy = typeof raw.strategy === "string" && SEARCH_HISTORY_STRATEGIES.has(raw.strategy)
      ? raw.strategy : "";
    if (kind === "original") strategy = "original";
    if (kind === "punctuated" && strategy === "original") strategy = "";
    const at = Number.isFinite(raw.at) && raw.at > 0 ? Math.floor(raw.at) : 0;
    const item = { q, kind, book, bookLabel, edition, strategy, at };
    const key = historyKey(item);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(item);
    if (out.length >= SEARCH_HISTORY_LIMIT) break;
  }
  return out;
}
function localSearchHistory() {
  try { return sanitizeSearchHistory(JSON.parse(localStorage.getItem(SEARCH_HISTORY_KEY) || "[]")); }
  catch (_) { return []; }
}
async function loadSearchHistory() {
  if (searchHistory !== null) return searchHistory;
  if (!searchHistoryPromise) searchHistoryPromise = (async () => {
    if (window.YindeDesktopMode === undefined) {
      searchHistory = localSearchHistory();
      return searchHistory;
    }
    try {
      const response = await fetch("/api/desktop/search-history");
      if (!response.ok) throw new Error("history unavailable");
      const data = await response.json();
      searchHistory = sanitizeSearchHistory(data && data.history);
    } catch (_) {
      searchHistoryLoadError = true;
      searchHistory = localSearchHistory();
    }
    return searchHistory;
  })();
  return searchHistoryPromise;
}
function persistSearchHistory() {
  if (window.YindeDesktopMode === undefined) {
    try {
      localStorage.setItem(SEARCH_HISTORY_KEY, JSON.stringify(searchHistory));
      if (searchHistorySaveError) { searchHistorySaveError = false; refreshSearchHistory(); }
    } catch (_) {
      if (!searchHistorySaveError) { searchHistorySaveError = true; refreshSearchHistory(); }
    }
    return;
  }
  const payload = JSON.stringify({ history: searchHistory });
  searchHistorySave = searchHistorySave.then(() => fetch("/api/desktop/search-history", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: payload,
  })).then(response => {
    if (!response.ok) throw new Error("history not saved");
    if (searchHistorySaveError) { searchHistorySaveError = false; refreshSearchHistory(); }
  }).catch(() => {
    if (!searchHistorySaveError) { searchHistorySaveError = true; refreshSearchHistory(); }
  });
}
function saveSearchHistory(items) {
  searchHistory = sanitizeSearchHistory(items);
  window.YindeSearchHistory = searchHistory;
  persistSearchHistory();
}
async function recordSearchHistory(entry) {
  try {
    await loadSearchHistory();
    // Read the latest list after awaiting: two quick searches must not overwrite each other.
    const item = sanitizeSearchHistory([{ ...entry, at: entry.at || Date.now() }])[0];
    if (!item) return;
    const key = historyKey(item);
    const next = [item, ...(searchHistory || []).filter(x => historyKey(x) !== key)]
      .slice(0, SEARCH_HISTORY_LIMIT);
    saveSearchHistory(next);
    refreshSearchHistory();
  } catch (_) { /* 历史是可选功能，不能影响检索。 */ }
}
function formatHistoryTime(at) {
  if (!at) return "";
  const date = new Date(at);
  if (Number.isNaN(date.getTime())) return "";
  const pad = n => String(n).padStart(2, "0");
  const clock = `${pad(date.getHours())}:${pad(date.getMinutes())}`;
  const today = new Date();
  if (date.toDateString() === today.toDateString()) return `今天 ${clock}`;
  const yesterday = new Date(today); yesterday.setDate(today.getDate() - 1);
  if (date.toDateString() === yesterday.toDateString()) return `昨天 ${clock}`;
  if (date.getFullYear() === today.getFullYear())
    return `${date.getMonth() + 1}月${date.getDate()}日 ${clock}`;
  return `${date.getFullYear()}年${date.getMonth() + 1}月${date.getDate()}日`;
}
function historyHref(item) {
  if (item.kind === "original") {
    return `#/search?${qs({ q: item.q, book: item.book, edition: item.edition, source: "original" })}`;
  }
  return `#/search?${qs({ q: item.q, book: item.book, strategy: item.strategy })}`;
}
function historyMeta(item) {
  const parts = [item.kind === "original" ? "原底本" : "标点"];
  if (item.kind === "original" && item.edition)
    parts.push(item.edition === "sbck" ? "SBCK" : item.edition);
  if (item.kind === "punctuated") {
    const strategies = { keyword: "关键词", expanded: "扩展", evidence: "提问",
      relation: "关系", hybrid: "混合", semantic: "语义" };
    if (strategies[item.strategy]) parts.push(strategies[item.strategy]);
  }
  parts.push(item.bookLabel || (item.kind === "original" ? "全部史书" : "全部标点史书"));
  const time = formatHistoryTime(item.at);
  if (time) parts.push(time);
  return parts.join(" · ");
}
function searchHistoryHtml(open = false) {
  const items = searchHistory || [];
  if (!items.length)
    return `<details class="search-history" id="searchHistoryPanel" hidden></details>`;
  const rows = items.map(item => `<li class="search-history-item"><a href="${esc(historyHref(item))}">
    <span class="search-history-query">${esc(item.q)}</span>
    <span class="search-history-meta">${esc(historyMeta(item))}</span></a></li>`).join("");
  return `<details class="search-history" id="searchHistoryPanel"${open ? " open" : ""}>
    <summary>最近搜索 <span class="quiet">${items.length} 条</span></summary>
    <ul class="search-history-list">${rows}</ul>
    <div class="search-history-actions"><span class="quiet">只保存在本机，不上传</span>
      <button type="button" class="btn" onclick="clearSearchHistory()">清空历史</button></div>
    ${searchHistorySaveError ? '<p class="quiet">历史未能保存到本机；本次仍可在当前窗口查看。</p>' : ""}
    ${searchHistoryLoadError ? '<p class="quiet">历史未能从本机读取，当前列表可能不完整。</p>' : ""}
  </details>`;
}
function refreshSearchHistory() {
  const panel = $("#searchHistoryPanel");
  if (!panel) return;
  const open = panel.open;
  panel.outerHTML = searchHistoryHtml(open);
}
window.clearSearchHistory = function () {
  if (!window.confirm("清空本机搜索历史？此操作不能撤销。")) return;
  searchHistorySaveError = false;
  saveSearchHistory([]);
  refreshSearchHistory();
};

/* 在册未入库的书（第六点四阶段 §25 情况四）。数据来自 /api/catalog 的 planned；
 * 演示模式下拿不到目录，集合为空 —— 于是公开站的下拉里只有演示书，
 * **真实书名一个都不进产物**（§22）。 */
let plannedBooks = [];
/* 这本书在不在「在册未入库」里？**判据只有这一处**。判错的方向不对称：
 * 判成「在库」→ 送去 /api/search → engine 抛「未识别的史书」→ 用户看到错误框；
 * 判成「未入库」→ 送去 diagnose → 用户看到「这部史书尚未收录」。后者才是真话。
 * 空 id 一律 false（「全部史书」不能被判成某本未入库的书）。 */
const isPlannedBook = (id, list = plannedBooks) =>
  !!id && (list || []).some(p => p.book_id === id);

async function searchView(params, revision = routeRevision, hash = location.hash) {
  if (typeof punctuatedSearchView === 'function' && await punctuatedSearchView(params,revision,false)) return;
  const view = $("#view");
  const books = await getBooks();
  if (revision !== routeRevision || hash !== location.hash) return;
  // §25 情况四：把「在册未入库」的书也列进下拉。**必须能选中它们** —— 否则
  // 「这部史书尚未收录」这句话在浏览器里根本没有入口，「情况四」也就无从验收。
  const cat = await tryCatalog();
  if (revision !== routeRevision || hash !== location.hash) return;
  await loadSearchHistory();
  if (revision !== routeRevision || hash !== location.hash) return;
  plannedBooks = (cat && cat.planned) || [];
  searchState = { ...searchState, q: params.q ?? "", book: params.book ?? "",
                  edition: params.edition ?? "", page: +(params.page || 1),
                  mode: params.mode || searchState.mode || "standard",
                  text: readingMode,
                  total: 0, hitTotal: 0, results: [], items: [] };
    view.innerHTML = `<div class="page-heading"><p class="eyebrow">原底本对照检索</p><h1>在原文中寻找</h1><p><a href="#/search?${qs({q:searchState.q,book:searchState.book})}">返回标点版检索</a></p></div><div class="searchbar">
      <div class="search-main">
      <input id="sq" type="text" value="${esc(searchState.q)}"
        aria-label="检索关键词" placeholder="人物、地名或原文词句">
      <button class="btn primary" onclick="doSearch(null,true)">检索原文</button></div>
      <details class="search-options"${searchState.book || searchState.edition ? " open" : ""}><summary>筛选与阅读设置</summary><div class="search-filters">
      <label class="filter-label">史书
      <select id="sbook">
        <option value="">全部史书</option>
        ${books.map(b => `<option value="${esc(b.book_id)}"
          ${searchState.book === b.book_id ? "selected" : ""}>《${esc(b.title)}》</option>`).join("")}
        ${plannedBooks.length ? `<optgroup label="尚未收录（搜不到）">${
          plannedBooks.map(p => `<option value="${esc(p.book_id)}"
            ${searchState.book === p.book_id ? "selected" : ""}>《${esc(p.title)}》</option>`).join("")
        }</optgroup>` : ""}
      </select></label>
      <label class="filter-label">版本
      <select id="sedition">
        <option value="">全部版本</option>
        <option value="sbck" ${searchState.edition === "sbck" ? "selected" : ""}>四部丛刊（SBCK）</option>
        <option value="tls" ${searchState.edition === "tls" ? "selected" : ""}>tls</option>
      </select></label>
      <label class="modepick" title="每个史料片段展示多长；只影响取多少相邻原文，不改动原文">
        显示长度
        <select id="smode" onchange="onModeChange(this.value)">
          ${BLOCK_MODES.map(([v, t]) => `<option value="${v}"
            ${searchState.mode === v ? "selected" : ""}>${t}</option>`).join("")}
        </select>
      </label>
      <label class="modepick" title="${esc(TEXT_MODE_TIP[searchState.text])}">
        史料显示
        <select id="stext" onchange="onTextChange(this.value)">
          ${TEXT_MODES.map(([v, t]) => `<option value="${v}"
            ${searchState.text === v ? "selected" : ""}>${t}</option>`).join("")}
        </select>
      </label>
      </div></details>
    </div>
    ${searchHistoryHtml()}
    <div id="result"><div class="load">输入关键词开始检索<br>例：「齐桓公」「城濮」「殽之战」均可；空结果可换用更短词（如「殽」）</div></div>`;
  $("#sq").addEventListener("keydown", e => { if (e.key === "Enter") doSearch(null, true); });
  if (searchState.q) doSearch();
}
// 显示长度改变：记住选择并重搜（只取当前页，避免整库重跑两次历史记录）
window.onModeChange = v => {
  searchState.mode = v || "standard";
  try { localStorage.setItem("historyai.mode", searchState.mode); } catch (e) { /* 隐私模式 */ }
  if (searchState.q) doSearch(1);
};
window.onTextChange = v => window.setReadingMode(v);
try { const m = localStorage.getItem("historyai.mode");
      if (BLOCK_MODES.some(x => x[0] === m)) searchState.mode = m; } catch (e) { /* 忽略 */ }


async function doSearch(page, record = false) {
  const box = $("#result");
  if (!box || parseHash().seg[0] !== "search") return;
  cancelSearch();
  if (page != null) searchState.page = page;
  const sq = $("#sq"); if (sq) searchState.q = sq.value.trim();
  const sb = $("#sbook"); if (sb) searchState.book = sb.value;
  const se = $("#sedition"); if (se) searchState.edition = se.value;
  const sm = $("#smode"); if (sm) searchState.mode = sm.value;
  const sx = $("#stext"); if (sx) searchState.text = sx.value;
  if (!searchState.q) {
    box.innerHTML = `<div class="load">输入关键词开始检索</div>`;
    if (sq) sq.focus();
    return;
  }
  if (record) {
    void recordSearchHistory({
      q: searchState.q, book: searchState.book,
      bookLabel: sb?.selectedOptions?.[0]?.textContent || "全部史书",
      edition: searchState.edition, kind: "original", strategy: "original", at: Date.now(),
    });
  }
  const rp = { q: searchState.q, book: searchState.book, edition: searchState.edition, source: 'original',
               page: searchState.page, page_size: searchState.pageSize,
               mode: searchState.mode, text: searchState.text };
  if (window.YindeEngine?.variants?.needsGlyphExpansion?.(rp.q)) rp.variants = 1;
  history.replaceState(null, "", `#/search?${qs(rp)}`);
  const request = {
    controller: new AbortController(), box, hash: location.hash, revision: routeRevision,
  };
  activeSearch = request;
  box.setAttribute("aria-busy", "true");
  // §25 情况四：**在册未入库的书不送去 /api/search** —— engine.resolve_book 只认
  // 库里的书，会抛「未识别的史书」（engine 没错，它的职责就只管库里的书）。
  // 正确答案是 diagnose 的四态之一 not_imported：「这部史书尚未收录」，还带上
  // 它有多少卷。送去 /api/search 的话，用户看到的是一个错误框 —— 那等于把
  // 「我还没收这本书」说成了「这次检索坏了」。
  try {
    if (isPlannedBook(searchState.book)) {
      box.innerHTML = `<div class="load">正在查收录范围…</div>`;
      await renderNotImported(box, rp, request);
      return;
    }
    box.innerHTML = `<div class="load">正在查找史料…</div>`;
    const res = await api(`/api/search?${qs(rp)}`, { signal: request.controller.signal });
    if (!isCurrentSearch(request)) return;
    renderResults(res);
  } catch (e) {
    if (!isCurrentSearch(request) || e.name === "AbortError") return;
    box.innerHTML = `<div class="card"><b>检索失败</b><br>${esc(e.message)}</div>`;
  } finally {
    if (isCurrentSearch(request)) box.setAttribute("aria-busy", "false");
  }
}
function renderResults(res) {
  const box = $("#result");
  if (!res || !box) return;              // 字体切换时若还没有结果，什么都不做
  searchState.lastRes = res;
  searchState.simpleTerms = res.terms_simplified || [];
  searchState.total = res.total; searchState.page = res.page;
  searchState.hitTotal = num(res.hit_total);
  searchState.results = res.results || []; searchState.items = [];
  const terms = (res.q_traditional || "").split(/\s+/).filter(Boolean);
  searchState.terms = terms;          // 展开更多上下文时也要继续高亮
  if (!res.results || !res.results.length) {
    box.innerHTML = `<div class="empty"><b>没有找到匹配片段</b><br>
      可缩短关键词，或选择“全部史书”再搜。<br>检索仅覆盖已收录文本，未命中不代表原书没有记载。</div>`;
    renderDiagnosis(box, res);
    return;
  }
  const scope = [];
  if (res.book !== "全部") scope.push("限定所选史书");
  if (res.edition !== "全部") scope.push("限定所选版本");
  const hits = num(res.hit_total);
  const blocks = num(res.total);
  // 说清两种计数：片段是翻页单位，原始命中是检索命中条数。两者之差
  // 正是「同一段史料被拆成许多短句」的程度，如实展示，不掩饰。
  let html = `<div class="resulthead">
      共 <b>${blocks.toLocaleString()}</b> 段史料${scope.length ? `（${scope.join("、")}）` : ""}
      · 第 ${(res.page - 1) * res.page_size + 1}–${Math.min(blocks, res.page * res.page_size)} 段
      <span class="quiet">· 命中 ${hits.toLocaleString()} 条记录</span>
      ${res.truncated ? `<br><span class="quiet">命中过多，本次只组装了前 ${blocks.toLocaleString()} 段</span>` : ""}
      ${res.section_truncated ? `<br><span class="quiet">命中的篇名过多，篇名结果只列了前若干条（正文结果不受影响）</span>` : ""}
    </div>`;
  html += partialBanner(res.scope);
  searchState.results.forEach((b, i) => {
    html += blockCard(b, terms, i, searchState.text, searchState.simpleTerms); });
  html += pagerBlock(blocks, res.page, res.page_size, "doSearch");
  html += `<p class="collection-note">片段按相邻原文展示，可能包含括注；引用前请核对版本与上下文。
    <a href="#/about">来源与使用范围</a></p>`;
  box.innerHTML = html;
}

/* 空结果的逐层归因（第六点三阶段 6.3-H）。判据与测试报告同源（search/diagnose.py），
 * 所以页面上说「语料尚未收录」时，`tests/recall.py` 的报告里也是同一句话。
 * 只在本地 API 模式下拿得到（见 tryDiagnose）；拿不到就保持上面那句通用提示。 */
async function renderDiagnosis(box, res, request = activeSearch) {
  if (!isCurrentSearch(request)) return;
  const d = await tryDiagnose(res.q || searchState.q, res.book, res.edition,
    { signal: request.controller.signal });
  // 竞态：等回来时用户可能已经搜了别的 —— 那一格已经被覆盖，别再写回去。
  if (!isCurrentSearch(request) || !d || !d.summary || searchState.lastRes !== res) return;
  const mark = ok => (ok === true ? "✓" : (ok === false ? "✗" : "–"));
  // 标题由**归因给的 result_status** 决定，不在这里另判一次（§7~§9）。
  // 六点三时这里写死「没有找到相关史料」—— 那句话在 5 部残缺正史和 9 部未导入
  // 正史上都是错的：它把「我们没有」说成了「史书里没有」。§28 的门面就是这一段。
  const st = d.result_status;
  const head = st === "partial_no_hit" ? "所收版本不完整，未收录的部分无从判断"
    : st === "not_imported" ? "这部史书尚未收录"
    : st === "complete_no_hit" ? "所收版本内没有找到"
    : "没有找到相关史料";
  let html = `<div class="empty"><b>${esc(head)}</b><br>${esc(d.summary)}</div>`;
  html += scopeCard(d.scope);
  if ((d.layers || []).length) {
    html += `<details class="card maintenance"><summary>检索依据与诊断详情</summary>
      <div class="quiet">从「语料在册」到「块组装」，每层给结论与证据：</div>
      <ul class="diag">${d.layers.map(l =>
        `<li><span class="mono">${mark(l.ok)} ${esc(l.title)}</span> ${esc(l.detail)}</li>`
      ).join("")}</ul></details>`;
  }
  if ((d.suggestions || []).length) {
    html += `<div class="card"><b>可以试试</b><ul class="diag">${d.suggestions
      .map(s => `<li>${esc(s)}</li>`).join("")}</ul></div>`;
  }
  box.innerHTML = html;
}

/* §25 情况四：查一部**在册未入库**的史书。不调 /api/search（理由见 doSearch），
 * 直接问 diagnose 并复用 renderDiagnosis —— 四态标题、收录范围卡、逐层排查都在
 * 那一处；两处各写一套，早晚会给出两个说法。
 *
 * 这里只塞一个最小 res：renderDiagnosis 使用 q/book/edition，
 * 并同时核对请求、路由、结果节点和 lastRes，防止过期诊断写回。 */
function renderNotImported(box, rp, request = activeSearch) {
  const res = { q: rp.q, book: rp.book, edition: rp.edition };
  searchState.lastRes = res;
  return renderDiagnosis(box, res, request);
}

/* 有结果时的残缺提示（第六点四阶段 §28）。
 *
 * **这是本阶段最容易漏的一半**：§25 的四种情况全部是「搜不到」时说什么，
 * 而一个搜到了的用户同样会误判 —— 搜《北齊書》得到 1 段「高歡」，他自然
 * 以为那就是北齊書里关于高歡的全部，而这本书只有 35/50 卷，缺的 15 卷
 * 根本不在检索范围里。**结果是对的，结论是错的。**
 *
 * 只在限定了单一史书时出现（服务端只在那种情况下给 scope），且只在残缺时画：
 * 每页都挂一条免责声明，说多了等于没说。完整史书不给。 */
function partialBanner(sc) {
  const b = sc && sc.book;
  if (!b || b.volume_status !== "partial") return "";
  const miss = b.expected_missing || [];
  return `<div class="card"><b>⚠ 所收版本不完整</b>
    <div class="quiet">《${esc(b.title)}》的这部底本只收到
      <b>${esc(b.range_text || `${b.declared}/${b.expected} 卷`)}</b>${
      miss.length ? `（缺 ${miss.length} 卷）` : ""}。
      <b>下面的结果全部来自已收录的卷</b>；未收录的部分没有参与检索，
      所以这不等于「${esc(b.title)}里只有这些」。
      <a class="backlink" href="#/coverage">收录范围 →</a></div></div>`;
}

/* 收录范围卡（第六点四阶段 §6/§25）。**一张卡只讲一件事：这次搜的范围里，
 * 我们手上到底有多少卷。** 数来自 search/diagnose.py 的 scope_status()，
 * 与 #/coverage 页、tests/recall.py 同源；页面不自己算，也不算第二遍。
 *
 * 为什么残缺书必须显示这一块：用户搜《北齊書》搜不到「齊桓公」，页面若只说
 * 「没有找到」，他得到的结论是「北齊書里没有齊桓公」。而事实是我们只有 35 卷，
 * 卷三十六以后根本没进来 —— 那 15 卷里有没有，我们不知道。§28：
 * 「宁可明确告诉用户我的史料不完整，也不能让用户误以为史书中没有」。 */
function scopeCard(sc) {
  if (!sc) return "";
  const b = sc.book;
  const rows = [];
  if (b && b.title) {
    let line = `<b>《${esc(b.title)}》</b>`;
    if (b.edition) line += ` <span class="quiet">· ${esc(b.edition)}</span>`;
    if (b.range_text) line += ` · 已收 <b>${esc(b.range_text)}</b>`;
    else if (b.upstream_text) line += ` · ${esc(b.upstream_text)}`;
    rows.push(`<li>${line}</li>`);
    if (b.volume_status === "partial") {
      const miss = (b.expected_missing || []);
      rows.push(`<li class="quiet">这是<b>上游数字化</b>的边界，不是检索出错：
        这部底本只到卷 ${b.declared}，通行本共 ${b.expected} 卷${
          miss.length ? `（未收 ${miss.length} 卷，如卷 ${miss.slice(0, 6).join("、")}${
            miss.length > 6 ? " 等" : ""}）` : ""}。</li>`);
    }
    if (b.caveat) rows.push(`<li class="quiet">${esc(b.caveat)}</li>`);
  } else if (sc.books_in_scope) {
    rows.push(`<li>检索范围：全库 <b>${sc.books_in_scope}</b> 部</li>`);
    const inc = sc.incomplete || [];
    if (inc.length) rows.push(`<li><b>${inc.length} 部底本残缺</b>：${
      inc.map(x => `《${esc(x.title)}》${esc(x.range_text || "卷数不详")}`).join("、")}
      <br><span class="quiet">这些书未收录的部分没有参与检索。</span></li>`);
    const ni = sc.not_imported || [];
    if (ni.length) rows.push(`<li class="quiet">另有 ${ni.length} 部正史尚未导入${
      ni.length <= 8 ? `：${ni.map(t => `《${esc(t)}》`).join("、")}` : ""}。</li>`);
  }
  if (!rows.length) return "";
  return `<div class="card"><b>本次检索的收录范围</b>
    <div class="quiet">来自语料目录与库内实测卷号（不是文件数）。</div>
    <ul class="diag">${rows.join("")}</ul></div>`;
}

/* ---------- 史料片段卡片 ---------- */
// layer 是第一阶段已判定的字段，这里只做**如实转述**，不重新判定任何归属。
// 带注候选的片段本来就短（原刊行内括注常只有十几个字），说清楚来由，
// 免得看起来像「检索结果不全」。
/* 这一块**是怎么**命中的（第六点一阶段）。「篇名命中」与「正文命中」不是一回事：
 * 搜「秦始皇本紀」时正文里一处都没有，命中的是篇名本身。不标出来，读者会看到
 * 一个「没有高亮、也没有命中计数」的片段，合理地读成「搜到了却什么都没有」。 */
const MATCH_TIP = {
  section: ["篇名命中",
    "命中的是篇名，正文里没有这个词；这里给的是该篇开头，可继续向下读"],
  both: ["正文 + 篇名命中", "这一篇既命中了篇名，正文里也出现了检索词"],
};
const LAYER_TIP = {
  commentary_candidate: ["原刊括注",
    "按括号自动分离，注者与正文归属未经逐条核定；保留原文，不据此认定作者"],
  preface: ["序跋", "第一阶段判定的序/跋部分，与正文分列"],
  appendix: ["附录", "第一阶段判定的附录部分"],
  backmatter: ["后附", "第一阶段判定的书末附载内容"],
  toc: ["目录", "第一阶段判定的目录部分"],
  main: ["正文", ""],
};
/* 繁简双轨渲染（第四阶段）。原文那一路永远照旧渲染，简体只是**附加**的一行：
 * 两者分别高亮（简体用接口给的 terms_simplified），不做任何位置对齐上的猜测。
 * 转换不可靠时接口会把 text_simplified 回退成原文并置 simplified_ok=false，
 * 这里就不再声称它是简体。 */
function dualTextHtml(b, tmode, terms, sterms) {
  return `<div class="blk-text">${readingTextHtml(b.text || "", { pb: false }, terms || [])}</div>`;
}

function blockCard(b, terms, idx, tmode, sterms) {
  const loc = [b.juan, b.section, b.subsection,
    b.division && `${b.division}部`, b.ab && `经传${b.ab}`].filter(Boolean).join(" · ");
  const pageSpan = b.pb_first
    ? (b.pb_last && b.pb_last !== b.pb_first ? `第 ${b.pb_first}–${b.pb_last} 页` : `第 ${b.pb_first} 页`)
    : null;
  const ly = LAYER_TIP[b.layer] || (b.layer ? [b.layer, ""] : null);
  const mt = MATCH_TIP[b.match_type] || null;
  const btns = [];
  if (b.more_before) btns.push(`<button class="btn" onclick="expandBlock(${idx},'before',this)">← 继续向上文</button>`);
  if (b.more_after) btns.push(`<button class="btn" onclick="expandBlock(${idx},'after',this)">继续向下文 →</button>`);
  btns.push(`<a class="btn" href="#/p/${b.hit_passage_id}?ctx=1">出处与上下文</a>`);
  // 读全文（§17）：搜索页只是「找到哪里」，读整篇要换一页——那一页没有表格、
  // 没有行号，只有连续的正文，落点就在这一段的起始行。
  // 说的是「全文」而不是「本篇全文」：那一页按**文件**连续读（先秦一文件即一卷），
  // 篇的边界在那里并没有标出来，写「本篇」会承诺一个页面上不存在的范围。
  if (b.file_id && b.row_first != null)
    btns.unshift(`<a class="btn read-link" href="#/read/${b.file_id}?row=${b.row_first}"
      title="按原文件连续阅读，从这一段的开头进入">阅读全文 →</a>`);
  return `<div class="card blk${b.layer && b.layer !== "main" ? " blk-side" : ""}" id="blk${idx}">
    <div class="hit-head">
      <span class="hit-book">《${esc(b.book_title || "暂无")}》</span>
      ${loc ? `<span class="hit-loc">${esc(loc)}</span>` : `<span class="chip structure">卷/篇暂无</span>`}
      ${pageSpan ? chip(pageSpan, "page") : ""}
      ${ly && b.layer !== "main" ? chip(ly[0], b.layer === "commentary_candidate" ? "cand" : "structure", ly[1]) : ""}
      ${mt ? chip(mt[0], "cand", mt[1]) : ""}
      ${b.match_count > 1
        ? chip(`本段命中 ${num(b.match_count)} 处`, "main", "该片段内命中检索词的记录条数")
        : ""}
    </div>
    ${b.layer === "commentary_candidate"
      ? `<div class="hit-notes">括号内原文，按形式自动分离；注者及正文归属未核定。</div>` : ""}
    ${dualTextHtml(b, tmode, terms, sterms)}
    <div class="hit-meta">
      <span>出处：${esc(b.juan || "暂无")}${b.section ? ` · ${esc(b.section)}` : ""}${b.subsection ? ` · ${esc(b.subsection)}` : ""}</span>
      <span>版本：${esc(fam(b.family))}</span>
      <details class="source-detail"><summary>原文件与定位信息</summary>
        <span>原文件：${esc(b.file_name || "未提供")} · 行号 ${b.row_first != null ? esc(b.row_first) : "未提供"}${b.row_last != null ? `–${esc(b.row_last)}` : ""}</span>
      </details>
    </div>
    <div class="hit-actions">${btns.join("")}</div>
  </div>`;
}

/* 展开更多上下文：继续从数据库读同一文件内的真实相邻记录，不生成任何文本。
 * 以片段首/末记录为锚点向外取，因此新读到的行与已显示部分不重叠。 */
window.expandBlock = async function (idx, dir, btn) {
  const b = searchState.results[idx];
  if (!b) return;
  const box = $("#blk" + idx);
  const textEl = box && box.querySelector(".blk-text");
  if (!textEl) return;
  const label = btn.textContent;
  btn.disabled = true; btn.textContent = "正在读取原文…";
  // 锚点方向与请求方向同名：向前展开要从片段首条往「前」问。
  const rp = { direction: dir, count: 40 };
  if (dir === "before") rp.before_passage_id = b.first_passage_id;
  else rp.after_passage_id = b.last_passage_id;
  try {
    const r = await api(`/api/blocks/${b.hit_passage_id}?${qs(rp)}`);
    if (!r.rows || !r.rows.length) { btn.textContent = "已读到本段开头"; btn.disabled = true; return; }
    const add = document.createElement("span");
    add.className = dir === "before" ? "blk-add lead" : "blk-add";
    add.innerHTML = readingTextHtml(r.rows.map(x => x.text_orig || "").join(""), { pb: true }, searchState.terms);
    if (dir === "before") textEl.insertBefore(add, textEl.firstChild);
    else textEl.appendChild(add);
    // 更新锚点与状态，让按钮可反复点（读到尽头则换成提示）
    if (dir === "before") {
      b.first_passage_id = r.rows[0].passage_id;
      b.more_before = !r.reaches_head && r.added > 0;
    } else {
      b.last_passage_id = r.rows[r.rows.length - 1].passage_id;
      b.more_after = !r.reaches_tail && r.added > 0;
    }
    b.n_chars = num(b.n_chars) + r.rows.reduce((s, x) => s + (x.text_orig || "").length, 0);
    b.n_passages = num(b.n_passages) + r.rows.length;
    const meta = box.querySelector(".hit-meta");
    if (meta) meta.lastElementChild.textContent = `片段：${b.n_passages} 条记录 · ${b.n_chars} 字`;
    if (dir === "before" ? b.more_before : b.more_after) {
      btn.textContent = dir === "before" ? "← 继续向上文" : "继续向下文 →";
      btn.disabled = false;
    } else {
      btn.textContent = dir === "before" ? "已读到本段开头" : "已读到本段末尾";
      btn.disabled = true;
    }
  } catch (e) {
    btn.textContent = label; btn.disabled = false;
    alert("读取相邻原文失败：" + e.message);
  }
};

/* ================= 史料详情页（阅读式） ================= */
async function passageView(id, params) {
  const view = $("#view"), revision = routeRevision;
  setReaderBack("#/search", "返回上一页", true);
  view.classList.add("reading");
  let d;
  try { d = await api(`/api/passages/${id}`); }
  catch (e) { if (revision !== routeRevision) return; view.classList.remove("reading");
    view.innerHTML = `<div class="card"><b>记录不存在</b><br>${esc(e.message)}<br>
      <a class="backlink" href="#/search">← 返回检索</a></div>`; return; }
  let ctx = null;
  try { ctx = await api(`/api/passages/${id}/context`); }
  catch (e) { /* 上下文端点失败时详情与数据面板仍可用 */ }
  if (revision !== routeRevision) return;
  if (!ctx) {
    view.innerHTML = `<div class="card"><b>上下文不可用</b>（该记录可能刚被重建移除，或端点异常）<br>
      <a class="backlink" href="#/search">← 返回检索</a></div>`;
    view.classList.remove("reading");
    return;
  }
  const it = ctx.current;
  const loc = [it.juan, it.section, it.subsection,
    it.division && `${it.division}部`, it.ab && `经传${it.ab}`].filter(Boolean).join(" · ");
  const sr = srcRefOf(it.source_ref);
  const m = { ...d, book_title: it.book_title, file_name: it.file_name,
              sha256: it.file_sha256, special_chars: it.special_chars,
              source_ref: it.source_ref };
  view.innerHTML = `<div class="card">
      <div class="passage-top">
        <span class="hit-book">《${esc(it.book_title)}》</span>
        ${loc ? `<span class="hit-loc">${esc(loc)}</span>` : `<span class="chip structure">卷/篇暂无</span>`}
        ${it.page ? chip(`第 ${esc(it.page)} 页`, "page") : ""}
        ${it.commentary_candidate ? chip("原刊括注（归属未核定）", "cand") : ""}
        <span class="quiet">原文行 ${it.row_no} · ${esc(fam(it.family))}</span>
      </div>
      <div class="readingtext">${readingTextHtml(it.text_orig, { pb: false })}</div>
      <div class="hit-meta">
        <span>出处：《${esc(it.book_title)}》${it.juan ? ` · ${esc(it.juan)}` : ""}${it.section ? ` · ${esc(it.section)}` : ""}${it.subsection ? ` · ${esc(it.subsection)}` : ""}</span>
        <span>版本：${esc(fam(it.family))}</span>
        <span>原文件：${esc(it.file_name || "暂无")}</span>
        ${sr ? `<span title="${esc(sr.raw || "")}">出处注：${esc((sr.raw || "").slice(0, 60))}</span>` : ""}
      </div>
    </div>
    <div id="ctxzone"></div>
    <details class="card maintenance"><summary class="sum">技术定位信息</summary>${dataTable(m)}</details>`;
  renderCtx(ctx);
  if (params.ctx != null) setTimeout(() => {
    const z = $("#ctxzone"); if (z) z.scrollIntoView({ behavior: "smooth", block: "start" });
  }, 60);
  view.classList.remove("reading");
}
function renderCtx(ctx) {
  const z = $("#ctxzone");
  if (!z) return;
  const item = (x, cur) => `<div class="ctx-item ${cur ? "ctx-cur" : ""}"
      onclick="location.hash='#/p/${x.passage_id}${cur ? '?ctx=1' : ''}'">${readingTextHtml(x.text_orig, { pb: false })}</div>`;
  const para = xs => xs.length ? `<div class="ctxlist">${xs.map(x => item(x)).join("")}</div>`
    : `<p class="quiet">（该文件内无相邻记录）</p>`;
  z.innerHTML = `<div class="ctxcap">— 上文 · 同文件前 ${ctx.before.length} 段 —</div>
    ${para(ctx.before)}
    ${item(ctx.current, true)}
    <div class="ctxcap">— 下文 · 同文件后 ${ctx.after.length} 段 —</div>
    ${para(ctx.after)}
    <p class="quiet">上下文取自同文件真实相邻原文记录（同一原始文件，按行序），非任何模型补写；点击任意段跳转。</p>`;
}

/* ================= 数据检查（保留第一阶段检查台） ================= */
function collectionStatus(volume) {
  if (!volume || !volume.known || volume.status === "unknown") return "卷次信息不全";
  if (volume.status === "partial") return "收录不全";
  if (volume.status === "complete") return "已收卷次齐备";
  return "收录范围见说明";
}
async function booksView() {
  const view = $("#view"), revision = routeRevision;
  const [books, catalog] = await Promise.all([getBooks(), tryCatalog()]);
  if (revision !== routeRevision) return;
  const volumes = new Map(((catalog && catalog.books) || []).map(b => [b.book_id, b.volume]));
  view.innerHTML = `<div class="page-heading"><p class="eyebrow">收录书目</p><h1>书库 <span>${books.length}</span></h1>
    <p>按收录版本阅读。卷次齐备不代表已经校勘。</p></div>
    <p><a class="btn" href="#/punctuated">标点本书库 →</a></p>
    ${catalog ? `<p class="collection-note">卷次信息来自目录快照 ${esc((catalog.volume_generated_at || catalog.generated_at || "日期未提供").slice(0, 10))}。</p>`
      : `<p class="collection-note">当前模式未提供卷次完整性资料，不据此认定收录完整。</p>`}
    <div class="book-grid library-grid">${books.map(b => `<a class="book-card" href="#/book/${encodeURIComponent(b.book_id)}">
      <div class="t">《${esc(b.title)}》</div><div class="n">${esc(b.edition || fam(b.family))}</div>
      <div class="m"><span>${esc(collectionStatus(volumes.get(b.book_id)))}</span><span>阅读 →</span></div></a>`).join("")}</div>
    <p class="collection-note">搜索只覆盖已收录文本。<a href="#/about">查看来源与局限</a></p>`;
}

/* -------- 收录进度（#/coverage 顶部，6.3-I）--------
 * 「这一页只讲已经入库的书有没有归篇」不够 —— 用户真正会问的是「《宋書》为什么
 * 搜不到」。所以顶部先回答覆盖：按时代分组，每组「已收录 / 在册总数」。
 *
 * 三个状态是**算出来的，不是标的**：该时代在册的书写全在库里＝已收录；一部都没
 * 入库＝未开始；两头都不占＝部分。数据来自 /api/catalog（即 manifest 的五态快照，
 * 判据只有一份），cat 为 null 时整块不画。 */
const STATUS_CN = { verified: "已核验", partial: "残缺", imported: "已入库",
                    warning: "有告警", failed: "失败", planned: "未开始" };
function eraProgress(cat) {
  if (!cat) return "";
  const groups = cat.by_era_group || {};
  const names = Object.keys(groups);
  if (!names.length) return "";
  const planned = cat.planned || [];
  const rows = names.map(name => {
    const g = groups[name] || {};
    const inLib = num(g.in_library), plan = num(g.planned);
    const total = inLib + plan;
    const pct = total ? inLib / total * 100 : 0;
    const [txt, cls] = plan === 0 ? ["已收录", "main"]
      : (inLib === 0 ? ["未开始", ""] : ["部分", "warn"]);
    const pend = planned.filter(p => (p.era_group || "未分组") === name);
    const pendHtml = pend.map(p =>
      `《${esc(p.title)}》${p.on_disk ? "（已下载）" : ""}`).join("");
    const tip = pend.length ? `尚未收录：${pend.map(p => p.title).join("、")}`
      : "该书系的在册书目都在库里";
    return `<div class="era-row">
      <span class="era-name">${esc(name)}</span>
      <span class="era-bar" title="${esc(tip)}"><i style="width:${pct.toFixed(1)}%"></i></span>
      <span class="era-num mono">${inLib} / ${total} 部</span>
      ${chip(txt, cls)}
      <span class="era-pend quiet">${pendHtml}</span></div>`;
  }).join("");
  const counts = cat.counts || {};
  // partial 是 6.4 加的第六态：底本卷不全（上游只数字化到某一卷）。
  // 它必须出现在这里 —— 少了它，5 部残缺正史会从这一行里凭空消失。
  const five = ["verified", "partial", "imported", "warning", "failed"]
    .filter(k => num(counts[k]))
    .map(k => `${STATUS_CN[k] || k} ${num(counts[k])}`).join("、");
  const stamp = String(cat.generated_at || "").slice(0, 16).replace("T", " ");
  let warn = "";
  if ((cat.not_in_catalog || []).length)
    warn += `<p class="quiet">库里有、语料目录未登记：${cat.not_in_catalog.map(t => `《${esc(t)}》`).join("")}
      —— 补进 corpus_catalog.json，否则它的状态永远停在「已入库」。</p>`;
  if ((cat.uncatalogued_dirs || []).length)
    warn += `<p class="quiet">磁盘上有未登记的书目录：<span class="mono">${cat.uncatalogued_dirs.map(esc).join("、")}</span></p>`;
  return `<div class="card">
    <b>收录进度（按时代）</b>
    <span class="quiet">${five ? `库内 ${cat.in_library} 部：${five}；` : ""}在册
      ${cat.in_library + planned.length} 部（语料目录 v${cat.catalog_version}）。
      快照 ${esc(stamp)} UTC —— 这是审计脚本跑出来的结果，不是实时查询。</span>
    ${rows}
    <p class="quiet">「部分」＝该时代还有在册未入库的书；进度条填的是已入库的比例。
      未入库的书任何检索都搜不到 —— 搜不到某个词时，先看它属不属于哪个「未开始」的时代。</p>
    ${warn}</div>`;
}

/* -------- 篇名覆盖（#/coverage）：Section Coverage Audit 的页面版 --------
 * 数据全部来自 /api/books（静态演示模式下是 data-demo/books.json）——**不新增
 * 任何发布文件、不动 check_publish 白名单**。字段与 scripts/pipeline/manifest.py
 * 的审计表同源同判据，两处给同一个答案（改一处必须改另一处）。
 *
 * 覆盖率的算法是 section 的**区间模型**：一条 section 覆盖它所在文件内自 first_row
 * 起至该文件下一条 section（最后一条到文件末）。所以口径是「正文行有没有落在本
 * 文件第一条 section 之后」，与 passages.section 字段无关。缺口有三类成因
 * （结构行 / 源转录缺卷首题 / 篇题识别失败），页面上直说，不粉饰成一个百分比。
 */
async function coverageView() {
  const view = $("#view");
  const books = await getBooks();
  const cat = await tryCatalog();
  // book_id → 卷级行。卷数只在语料快照里（/api/catalog），书单（/api/books）
  // 没有这个字段；这里按 book_id 关联，不另取一次数、也不在前端算覆盖率。
  const volMap = {};
  ((cat && cat.books) || []).forEach(b => { volMap[b.book_id] = b.volume || null; });
  const body = books.reduce((s, b) => s + num(b.body_rows), 0);
  const covered = books.reduce((s, b) => s + num(b.covered_rows), 0);
  const secs = books.reduce((s, b) => s + num(b.sections), 0);
  const worst = books.reduce((a, b) =>
    (a === null || num(b.section_coverage) < num(a.section_coverage)) ? b : a, null);
  let html = `<a class="backlink" href="#/books">← 数据检查</a>
    <h3>篇名覆盖审计 · ${books.length} 部史书</h3>
    ${eraProgress(cat)}
    ${volumeTotalsCard(cat)}
    <p class="quiet">这一页回答两个不同的问题，左右两栏分开答：
      <b>「每卷正文有没有一个篇名可归」</b>（篇名覆盖，我们的解析质量，能修）
      与<b>「这部书我们到底收了多少卷」</b>（卷级覆盖，上游给了多少，修不了）。
      归了篇，篇名检索与「定位到命中句」才知道自己在哪一篇里；没归篇的正文照样能
      全文检索，只是没有篇名。</p>
    <div class="overflow"><table class="dev"><tr>
      <th>书名</th><th>版本</th><th>篇名</th><th>卷</th><th>正文行</th><th>已归篇</th>
      <th>篇名覆盖</th><th>状态</th>
      <th>已收/应有卷</th><th>卷覆盖率</th><th>卷状态</th><th></th></tr>`;
  for (const b of books) {
    const pct = (num(b.section_coverage) * 100).toFixed(1) + "%";
    html += `<tr><td><b>《${esc(b.title)}》</b></td>
      <td>${chip(fam(b.family), b.family === "sbck" ? "structure" : "")}</td>
      <td>${num(b.sections).toLocaleString()}</td>
      <td>${num(b.juans) ? num(b.juans).toLocaleString() : "—"}</td>
      <td>${num(b.body_rows).toLocaleString()}</td>
      <td>${num(b.covered_rows).toLocaleString()}</td>
      <td class="mono">${pct}</td>
      <td>${covChip(b.coverage_status)}</td>
      ${volCells(volMap[b.book_id])}
      <td><a class="backlink" href="#/book/${encodeURIComponent(b.book_id)}">文件列表 →</a></td></tr>`;
  }
  html += `</table></div>
    <p class="quiet">合计 ${secs.toLocaleString()} 条篇名区间，覆盖
      ${covered.toLocaleString()} / ${body.toLocaleString()} 行正文
      （${(body ? covered / body * 100 : 100).toFixed(1)}%）。</p>
    <div class="card"><b>覆盖不到的行是什么</b>
      <ul class="quiet">
        <li><b>结构行</b>——卷首的撰者/注者署名、總目、四庫叢書题。每文件一两行，
          本就不属于任何一篇。</li>
        <li><b>源转录缺卷首题</b>——个别文件的首行直接是正文，卷名只在卷末版心题里
          出现，整卷无所归。这是源文件如此，不硬凑。</li>
        <li><b>篇题识别失败</b>——这才是要修的 bug，也是本页 <span class="chip fail">FAIL</span>
          判据（整本书一条篇名都没认出来）要抓的。</li>
      </ul></div>`;
  if (worst && num(worst.section_coverage) < 0.99) {
    html += `<p class="quiet">当前覆盖最低：<b>《${esc(worst.title)}》</b>
      ${(num(worst.section_coverage) * 100).toFixed(1)}%
      （${num(worst.uncovered_rows).toLocaleString()} 行未归篇）。</p>`;
  }
  view.innerHTML = html;
}
/* 卷级覆盖（第六点四阶段 §6）。**只加不改**：这一页原有的篇名覆盖口径一字未动，
 * 卷级信息是新增的三列 + 一块总账，因为它们回答的是另一个问题。 */
function volCells(v) {
  // undefined（这一格没有数据）与 known:false（有数据，但这部书没有卷级模型）
  // 是两回事：前者是**我们没拿到**（静态演示模式、或快照缺这本书），后者是
  // 「这部底本本来就不按卷分」。混成一格会让演示站上每本书都显示「无卷级模型」，
  // 那是句假话。发布产物里没有真实卷数（§22），所以这条路径必然走到。
  if (v === undefined || v === null) {
    return `<td class="quiet">—</td><td class="quiet">—</td>
      <td class="quiet" title="本地 API 模式才有卷级数据（真实卷数不进发布产物）">未提供</td>`;
  }
  if (!v.known) return `<td class="quiet">—</td><td class="quiet">—</td>
    <td>${chip("无卷级模型", "", "该底本以篇为单位，文件头 JUAN 是文件序号不是卷次")}</td>`;
  const av = v.available, ex = v.expected;
  const have = (av == null) ? "—" : num(av).toLocaleString();
  const want = ex ? num(ex).toLocaleString() : "—";
  const pct = (v.coverage_ratio == null) ? "—"
    : (num(v.coverage_ratio) * 100).toFixed(1) + "%";
  return `<td class="mono">${have} / ${want}</td>
    <td class="mono">${pct}</td>
    <td>${volChip(v)}</td>`;
}
function volChip(v) {
  const s = v.status;
  if (s === "partial") {
    const miss = num(v.expected) - num(v.available);
    return chip("残缺", "warn",
      `上游数字化只到卷 ${v.declared}，通行本共 ${v.expected} 卷（缺 ${miss} 卷）`
      + ` —— 这是上游的边界，不是我们漏了，也不是检索出错`);
  }
  if (s === "complete") {
    const gap = num(v.expected) - num(v.available);
    // 「完整」不等于「每一卷都被机器数到」。魏書显示 113/114 却是完整的：
    // 卷一百五在源文件里被拆成「之一…之四」，文件头认不出卷题，那 1 卷是人
    // 逐卷豁免的（catalog 的 volume_notes）。差额不解释就等于说我们丢了一卷。
    const why = gap > 0
      ? `底本卷数与通行本相符；卷号差额 ${gap} 卷已在语料目录里逐卷说明（源文件如此）`
      : v.witness === "declared"
        ? "底本卷数与通行本相符 —— 该底本无卷级证据，此卷数是人工登记的"
        : "底本卷数与通行本相符，机器逐卷核对过";
    return chip("完整", "main", why);
  }
  if (s === "unknown") return chip("无卷级模型", "");
  return chip(s || "—", "");
}

/* 卷级总账（§4/§13）。数字来自 manifest 的 volume_totals，页面不重算。
 * 「文件数量 ≠ 卷数量」这句话必须跟着数字走 —— 否则 1013/1275 会被读成
 * 「我们的语料是残的」或者更糟「史书里没有」。 */
function volumeTotalsCard(cat) {
  if (!cat || !cat.available) return "";
  if (cat.volume_available === false) {
    return `<div class="card"><b>卷级覆盖</b>
      <div class="quiet">卷级快照不可用：${esc(cat.volume_reason || "未知原因")}
        —— 卷数一栏显示「—」，不代表这些书没有卷，只代表现在读不到卷级信息。</div></div>`;
  }
  const t = cat.volume_totals || {}, lib = t.in_library || {}, pl = t.planned || {};
  if (!lib.books) return "";
  const pct = lib.ratio == null ? "—" : (num(lib.ratio) * 100).toFixed(1) + "%";
  const bs = lib.by_status || {};
  const stamp = String(cat.volume_generated_at || cat.generated_at || "")
    .slice(0, 16).replace("T", " ");
  const up = lib.upstream_partial || [];
  return `<div class="card"><b>卷级覆盖（库内 ${lib.books} 部）</b>
    <p>已收 <b>${num(lib.available).toLocaleString()}</b> /
      应有 <b>${num(lib.expected).toLocaleString()}</b> 卷
      <span class="mono">（${pct}）</span>
      <span class="quiet">· 完整 ${num(bs.complete)} 部、残缺 ${num(bs.partial)} 部、
        无卷级模型 ${num(bs.unknown)} 部 · 快照 ${esc(stamp)} UTC</span></p>
    ${up.length ? `<p class="quiet"><b>${up.length} 部底本残缺</b>：
      ${up.map(t => `《${esc(t)}》`).join("")}
      —— 上游数字化本身只到某一卷为止（Kanripo 就是这样）。搜索这些书时，
      未收录的卷不在检索范围里，页面会说「所收版本不完整」而不是「书里没有」。</p>` : ""}
    ${num(pl.books) ? `<p class="quiet">另有 ${num(pl.books)} 部正史尚未导入
      （登记 ${num(pl.expected).toLocaleString()} 卷）
      ${(pl.upstream_partial || []).length ? `，其中
        ${pl.upstream_partial.map(t => `《${esc(t)}》`).join("")} 上游本身也不全` : ""}。</p>` : ""}
    <p class="quiet">口径：应有卷数 = <b>通行本</b>卷数（外证，稳定）；已收卷数 =
      库内<b>实测卷号数</b>。是卷号口径，<b>不是文件数</b> —— Kanripo 的
      <span class="mono">_000.txt</span> 是目録、考證文件不是卷，北齊書 36 个文件
      只是 35 卷，後漢書 125 个文件只是 120 卷。${esc(cat.volume_note || "")}</p>
  </div>`;
}

function covChip(status) {
  const s = status || "OK";
  if (s === "FAIL") return chip("FAIL", "fail", "整本书没有一条篇名——篇名检索不可用");
  if (s === "WARN") return chip("WARN", "warn", "缺口超过 10%，需要人看一眼");
  return chip("OK", "main");
}

async function bookView(bookId) {
  const view = $("#view"), revision = routeRevision;
  const [files, books, catalog] = await Promise.all([
    api(`/api/books/${encodeURIComponent(bookId)}/files`), getBooks(), tryCatalog()]);
  if (revision !== routeRevision) return;
  if (!files.length) { view.innerHTML = `<div class="empty">暂无可阅读的收录文本。</div>`; return; }
  const b = books.find(x => x.book_id === bookId) || {};
  const entry = ((catalog && catalog.books) || []).find(x => x.book_id === bookId);
  const volume = entry && entry.volume;
  view.innerHTML = `<a class="backlink" href="#/books">← 书库</a>
    <div class="page-heading"><p class="eyebrow">${esc(b.edition || fam(b.family))}</p>
      <h1>《${esc(b.title || bookId)}》</h1><p>${esc(collectionStatus(volume))} · 按收录文件阅读</p></div>
    ${volume && volume.status === "partial" ? `<p class="scope-notice">本版本收录不全。未收部分不参与检索，未命中不代表原书没有记载。</p>` : ""}
    ${volume && volume.note ? `<p class="collection-note">${esc(volume.note)}</p>` : ""}
    <div class="book-actions"><a class="btn primary" href="#/search?${qs({book:bookId})}">在本书中检索</a>
      <a class="btn" href="#/punctuated?${qs({book:bookId})}">查看标点版</a></div>
    <p class="collection-note">以下按原文件排列；文件名不是篇名或卷号，页面不据此推断章节。</p>
    <div class="file-list">${files.map((f,i) => `<a class="file-item" href="#/read/${f.file_id}">
      <span class="file-number">${String(i+1).padStart(2,"0")}</span><span><strong>${esc(f.file_name)}</strong>
      <small>${f.pb_range ? `页码 ${esc(f.pb_range)}` : "页码信息未提供"}</small></span><span aria-hidden="true">→</span></a>`).join("")}</div>
    <details class="maintenance"><summary>版本与技术资料</summary><p>${esc(bookId)} · ${esc(fam(b.family))}</p>
      ${files.map(f => `<p><a href="#/file/${f.file_id}?tab=raw">${esc(f.file_name)} · 原文对照</a></p>`).join("")}</details>`;
}

/* -------- 文件页（解析记录 | 原文对照 两页签） -------- */
const fv = { id: 0, page: 1, pageSize: 50, kind: "", layer: "", status: "", q: "", tab: "recs",
             rawStart: 1 };
async function fileView(fileId, params) {
  fv.id = fileId; fv.page = 1;
  fv.kind = params.kind ?? ""; fv.layer = params.layer ?? "";
  fv.status = params.status ?? ""; fv.q = ""; fv.rawStart = 1;
  fv.tab = params.tab === "raw" ? "raw" : "recs";
  let f;
  try { f = await api(`/api/files/${fileId}`); }
  catch (e) { $("#view").innerHTML = `<div class="card">文件加载失败：${esc(e.message)}</div>`; return; }
  const meta = f.meta || {};
  const kls = (f.kind_layer_counts || []).slice(0, 16);
  const spec = fv.status ? chip(`仅看待确认：${fv.status}`, "cand") : "";
  $("#view").innerHTML = `<a class="backlink" href="#/book/${encodeURIComponent(f.book_id)}">← 返回文件列表</a>
    <div class="card" style="margin-top:6px">
      <div class="passage-top"><b class="mono" style="font-size:15px">${esc(f.file_name)}</b>
        <span class="quiet">${esc(f.book_id)}</span>${spec}
        <span class="quiet mono">sha ${esc((f.sha256 || "").slice(0, 12))}…</span>
      </div>
      <div class="quiet" style="margin-top:4px">${Object.entries(meta).slice(0, 12)
        .map(([k, v]) => chip(`${k} ${v}`, "structure")).join(" ")}
        ${f.pb_range ? chip(`页 ${esc(f.pb_range)}`, "page") : ""}</div>
      <div class="quiet" style="margin-top:6px">${kls.map(k =>
        chip(`${k.kind}/${k.layer}/${k.status} ${num(k.n).toLocaleString()}`, "main")).join(" ")}</div>
    </div>
    <div class="controls">
      <button class="btn ${fv.tab === "recs" ? "primary" : ""}" onclick="switchFTab('recs')">解析记录</button>
      <button class="btn ${fv.tab === "raw" ? "primary" : ""}" onclick="switchFTab('raw')">原文对照</button>
      <span class="quiet" style="font-size:13px">原件逐行 vs 解析层；行号可回溯 library 原件。</span>
    </div>
    <div id="fbody"><div class="load">正在加载…</div></div>`;
  if (fv.tab === "recs") loadRecsPage();
  else loadRawPage();
}
function switchFTab(tab) {
  if (tab === fv.tab) return;
  fv.tab = tab;
  history.replaceState(null, "", `#/file/${fv.id}?tab=${tab}`);
  const body = $("#fbody");
  body.innerHTML = `<div class="load">正在加载…</div>`;
  const v = $("#view");
  const btns = v.querySelectorAll(".controls > .btn");
  btns.forEach(b => b.classList.toggle("primary", b.textContent === (tab === "recs" ? "解析记录" : "原文对照")));
  if (tab === "recs") loadRecsPage(); else loadRawPage();
}
function fCtlRow(total) {
  const opts = (vals, cur) => `<option value="">全部</option>` + vals.map(v =>
    `<option value="${v}" ${v === cur ? "selected" : ""}>${v}</option>`).join("");
  return `<div class="controls">
    <label>类型</label><select id="f-kind">${opts(["page", "heading", "comment", "part", "noise", "passage"], fv.kind)}</select>
    <label>层级</label><select id="f-layer">${opts(["main", "preface", "appendix", "backmatter", "toc", "structure", "commentary_candidate", "unknown"], fv.layer)}</select>
    <label>状态</label><select id="f-status">${opts(["ok", "pending_commentary", "pending_section", "pending_line"], fv.status)}</select>
    <input id="f-q" placeholder="行内文本（原件）" value="${esc(fv.q)}" style="width:170px">
    <button class="btn primary" onclick="applyF()">查询</button></div>`;
}
async function loadRecsPage() {
  const fb = $("#fbody");
  if (!fb) return;
  const rp = qs({ kind: fv.kind, layer: fv.layer, status: fv.status, q: fv.q || undefined,
                  offset: (fv.page - 1) * fv.pageSize, limit: fv.pageSize });
  let d;
  try { d = await api(`/api/files/${fv.id}/passages?${rp}`); }
  catch (e) { fb.innerHTML = `<div class="card">加载失败：${esc(e.message)}</div>`; return; }
  fb.innerHTML = pagerBlock(d.total, fv.page, fv.pageSize, "fGo") + fCtlRow(d.total);
  const tb = document.createElement("div");
  tb.className = "overflow";
  let html = `<table class="dev"><tr><th>行号</th><th>类型/层</th><th>状态</th>
    <th>上下文</th><th>文本（text_orig 原样）</th><th>数据</th><th>阅读</th></tr>`;
  for (const r of d.rows) {
    const m = rowNorm(r);
    const cand = m.layer === "commentary_candidate";
    const ctx = [m.juan && `卷${m.juan}`, m.section && `篇${m.section}`,
                 m.subsection && `节${m.subsection}`, m.division,
                 m.ab && `经传${m.ab}`].filter(Boolean).join(" · ");
    html += `<tr><td class="row-no">${m.row_no}</td>
      <td>${chip(m.kind, m.kind === "passage" ? "main" : "structure")}
          ${chip(m.layer, cand ? "cand" : "main")}</td>
      <td>${m.status === "ok" ? chip("正常", "main") : chip(m.status, "pending")}</td>
      <td class="quiet">${esc(ctx || "—")}</td>
      <td><div class="celltext">${rich(m.text_orig, { pb: true, cand })}</div></td>
      <td><details class="dev"><summary>数据</summary>${dataTable(m)}</details></td>
      <td><a class="backlink" href="#/p/${m.passage_id}?ctx=1">上下文 →</a></td></tr>`;
  }
  html += `</table>`;
  tb.innerHTML = html;
  fb.appendChild(tb);
  for (const id of ["f-kind", "f-layer", "f-status"]) {
    const el = $("#" + id); if (el) el.onchange = applyF;
  }
  const q = $("#f-q"); if (q) q.addEventListener("keydown", e => { if (e.key === "Enter") applyF(); });
}
function applyF() {
  fv.kind = $("#f-kind").value; fv.layer = $("#f-layer").value;
  fv.status = $("#f-status").value; fv.q = $("#f-q").value.trim();
  fv.page = 1; loadRecsPage();
}
function fGo(p) { fv.page = Math.max(1, p); loadRecsPage(); }

async function loadRawPage() {
  const fb = $("#fbody");
  if (!fb) return;
  let d;
  try { d = await api(`/api/files/${fv.id}/raw?start=${fv.rawStart}&end=${fv.rawStart + 199}`); }
  catch (e) { fb.innerHTML = `<div class="card">加载失败：${esc(e.message)}</div>`; return; }
  fv.rawStart = d.start;
  let html = `<div class="controls">
      <button class="btn" onclick="rawGo(${fv.rawStart - 200})" ${fv.rawStart <= 1 ? "disabled" : ""}>← 前 200 行</button>
      <label>从行</label><input id="rawgo" type="number" value="${fv.rawStart}" min="1" max="${d.total_lines}" style="width:90px">
      <button class="btn" onclick="rawJump()">跳转</button>
      <button class="btn" onclick="rawGo(${fv.rawStart + 200})" ${fv.rawStart + 199 >= d.total_lines ? "disabled" : ""}>后 200 行 →</button>
      <span class="quiet">共 ${num(d.total_lines).toLocaleString()} 行 · 原件（library 只读）</span></div>
    <p class="quiet">文件头与空行不入库（管线设计使然）；紫色标注 = 该行拆出括号注候选。</p>
    <div class="overflow"><table class="dev"><tr><th>行</th><th>标注</th><th>原件</th></tr>`;
  for (const l of d.lines) {
    const anns = l.annotation.map(a => chip(a, a.includes("pending") || a.includes("commentary_candidate")
      ? "cand" : a.includes("文件头") ? "structure" : "main")).join(" ");
    html += `<tr><td class="row-no">${l.no}</td><td>${anns}</td>
      <td><div class="celltext" style="max-width:640px">${rich(l.text, { pb: false })}</div></td></tr>`;
  }
  html += `</table></div>`;
  fb.innerHTML = html;
}
function rawJump() { rawGo(Math.max(1, parseInt($("#rawgo").value, 10) || 1)); }
function rawGo(n) { fv.rawStart = Math.max(1, n); loadRawPage(); }

/* ================= 阅读全文（#/read/{file_id}?row=N） ================= */
/* 任务书 §17：搜索页负责「找到哪里」，这一页负责「读全部内容」。
 *
 * 与「检查台」（#/file/）的分工：检查台是逐条核对的**表格**（类型/层/状态/行号
 * 一列不少），这一页是**读**的——连续正文，一页 500 条，没有列头、没有行号。
 * 两者看着像，用途相反，所以是两条路由，不是同一个页面的两个标签。
 *
 * 只渲染 kind='passage' 的记录，与结果片段的取舍一致：标题行、`# src:` 解析
 * 元数据行不是史料正文，混进阅读流里会读成正文的一部分。跳过的条数如实写在页顶。
 */
const rv = { id: 0, offset: 0, limit: 500, total: 0, anchorRow: null, info: null };

/** 第一条 row_no >= target 的记录在文件里的**下标**。
 *
 *  为什么不直接按行号算下标：page/heading/comment 层记录也占位置，第 N 行的
 *  下标不是 N（史記文件 82 有 17,410 行、22,000+ 条记录）。而接口只认 offset，
 *  所以按 (row_no, seq) 升序二分找 —— 记录本来就是按这个序返回的。
 *  代价是约 log2(条数) ≈ 15 次 limit=1 的请求，比「从头翻到目标页」少一个量级。 */
async function offsetOfRow(fileId, target) {
  let lo = 0, hi = Math.max(0, rv.total - 1);
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    const d = await api(`/api/files/${fileId}/passages?offset=${mid}&limit=1`);
    rv.total = num(d.total);
    if (!d.rows || !d.rows.length) break;
    if (num(d.rows[0].row_no) < target) lo = mid + 1; else hi = mid;
  }
  return lo;
}

async function readView(fileId, params) {
  const view = $("#view"), revision = routeRevision;
  let f;
  try { f = await api(`/api/files/${fileId}`); }
  catch (e) { if (revision === routeRevision) view.innerHTML = `<div class="card">文件加载失败：${esc(e.message)}</div>`; return; }
  if (revision !== routeRevision) return;
  setReaderBack(`#/book/${encodeURIComponent(f.book_id)}`, "返回书目");
  rv.id = fileId; rv.info = f; rv.anchorRow = params.row ? num(params.row) : null;
  const d0 = await api(`/api/files/${fileId}/passages?limit=1&offset=0`);
  if (revision !== routeRevision) return;
  rv.total = num(d0.total);
  rv.offset = rv.anchorRow ? await offsetOfRow(fileId, rv.anchorRow) : 0;
  if (revision !== routeRevision) return;
  rv.offset = Math.max(0, Math.min(rv.offset, Math.max(0, rv.total - 1)));
  view.innerHTML = `<div class="card">
      <div class="passage-top"><b style="font-size:15px">${esc(f.file_name)}</b>
        <span class="quiet">${esc(f.book_id)}</span></div>
      <div class="quiet" style="margin-top:4px">按原文件连续阅读，保留正文与括注的区分。
        可通过页面顶部切换原文与简体阅读。</div>
    </div>
    <div id="rbody"><div class="load">正在加载…</div></div>`;
  loadReadPage();
}

async function loadReadPage() {
  const rb = $("#rbody");
  if (!rb) return;
  let d;
  try { d = await api(`/api/files/${rv.id}/passages?offset=${rv.offset}&limit=${rv.limit}`); }
  catch (e) { rb.innerHTML = `<div class="card">加载失败：${esc(e.message)}</div>`; return; }
  rv.total = num(d.total);
  const rows = d.rows || [];
  const body = rows.filter(r => r.kind === "passage");
  const skipped = rows.length - body.length;
  const shownFrom = rv.offset + 1, shownTo = rv.offset + rows.length;
  const atHead = rv.offset <= 0, atTail = shownTo >= rv.total;
  let html = `<div class="controls">
      <button class="btn" onclick="readGo(${rv.offset - rv.limit})" ${atHead ? "disabled" : ""}>← 上一页</button>
      <label>跳到行</label><input id="rgo" type="number" min="1" style="width:100px">
      <button class="btn" onclick="readJump()">跳转</button>
      <button class="btn" onclick="readGo(${rv.offset + rv.limit})" ${atTail ? "disabled" : ""}>下一页 →</button>
      <span class="quiet">第 ${shownFrom.toLocaleString()}–${shownTo.toLocaleString()} 条 /
        共 ${rv.total.toLocaleString()} 条</span></div>
    ${skipped ? `<p class="quiet">本页另有 ${skipped} 条非正文记录（标题/注释/解析元数据），
      不在当前阅读流中显示。</p>` : ""}
    <div class="read-body">`;
  let hitAnchor = false;
  for (const r of body) {
    const isAnchor = rv.anchorRow !== null && !hitAnchor && num(r.row_no) >= rv.anchorRow;
    if (isAnchor) hitAnchor = true;
    html += `<span class="read-rec${isAnchor ? " read-anchor" : ""}"
      ${r.layer === "commentary_candidate" ? 'title="原刊括注，自动识别；归属未核定"' : ""}
      ${isAnchor ? 'id="readAnchor"' : ""}>${readingTextHtml(r.text_orig || "", {pb:false, cand:r.layer === "commentary_candidate"})}</span>`;
  }
  if (!body.length) html += `<p class="quiet">本页没有正文记录。</p>`;
  html += `</div>`;
  if (rv.anchorRow !== null) {
    html += `<p class="quiet">${hitAnchor
      ? `已定位到第 ${rv.anchorRow} 行（黄底那一条）。`
      : `第 ${rv.anchorRow} 行不在本页范围内。`}</p>`;
  }
  rb.innerHTML = html;
  const a = $("#readAnchor");
  if (a && a.scrollIntoView) a.scrollIntoView({ block: "center" });
}

function readGo(off) {
  rv.offset = Math.max(0, Math.min(off, Math.max(0, rv.total - 1)));
  rv.anchorRow = null;              // 手动翻页后不再声称「已定位」
  loadReadPage();
}
async function readJump() {
  const n = parseInt($("#rgo").value, 10);
  if (!n || n < 1) return;
  rv.anchorRow = n;
  rv.offset = await offsetOfRow(rv.id, n);
  loadReadPage();
}

/* ================= 待确认注释（原刊括号） ================= */
const pv = { bookId: "", fileId: 0, page: 1, pageSize: 50 };
async function pendingView() {
  const view = $("#view");
  const books = await getBooks();
  const withCand = books.filter(b => b.pending > 0);
  if (!withCand.length) {
    view.innerHTML = `<div class="card">当前没有待确认注释</div>`; return;
  }
  if (!pv.bookId || !withCand.some(b => b.book_id === pv.bookId)) pv.bookId = withCand[0].book_id;
  view.innerHTML = `<a class="backlink" href="#/books">← 数据检查</a>
    <h3>括注识别记录（维护）</h3>
    <p class="quiet">这些内容按原刊括号自动分离，注者与正文归属未核定。
    本页供追溯识别结果，不是读者需要完成的校对任务；原文及内部状态保持不变。</p>
    <div class="controls">
      <label>史书</label><select id="pv-book">${withCand.map(b =>
        `<option value="${esc(b.book_id)}" ${b.book_id === pv.bookId ? "selected" : ""}>
         《${esc(b.title)}》（待确认 ${num(b.pending).toLocaleString()}）</option>`).join("")}</select>
      <label>文件</label><select id="pv-file"></select>
      <button class="btn primary" onclick="pvGo(1)">查看</button>
      <span class="quiet">「查看」列出仅状态待确认的括号片段</span>
    </div><div id="pvbody"><div class="load">正在加载…</div></div>`;
  const bs = $("#pv-book");
  bs.onchange = async () => { pv.bookId = bs.value; pv.fileId = 0;
    pv.page = 1; await fillFileSel(); pvGo(1); };
  await fillFileSel();
  if (!pv.fileId) {
    const files = await api(`/api/books/${encodeURIComponent(pv.bookId)}/files`);
    const cand = files.filter(f => f.commentary > 0);
    pv.fileId = (cand.length ? cand[0] : files[0]).file_id;
    await fillFileSel();
  }
  pvGo(1);
}
async function fillFileSel() {
  const files = await api(`/api/books/${encodeURIComponent(pv.bookId)}/files`);
  const fsel = $("#pv-file");
  if (!fsel) return;
  fsel.innerHTML = files.map(f => `<option value="${f.file_id}" ${f.file_id === pv.fileId ? "selected" : ""}>
    ${esc(f.file_name)}${f.commentary ? `（括号注 ${num(f.commentary).toLocaleString()}）` : ""}</option>`).join("");
  fsel.onchange = () => { pv.fileId = +fsel.value; pv.page = 1; pvGo(1); };
}
async function pvGo(page) {
  pv.page = page;
  const body = $("#pvbody");
  if (!body) return;
  const files = await api(`/api/books/${encodeURIComponent(pv.bookId)}/files`);
  const cur = files.find(f => f.file_id === pv.fileId) || files[0];
  if (!cur) { body.innerHTML = `<div class="card">无文件可选</div>`; return; }
  body.innerHTML = `<div class="load">正在加载…</div>`;
  const rp = qs({ layer: "commentary_candidate", status: "pending_commentary", kind: "passage",
                  offset: (pv.page - 1) * pv.pageSize, limit: pv.pageSize });
  const d = await api(`/api/files/${pv.fileId}/passages?${rp}`);
  let html = pagerBlock(d.total, pv.page, pv.pageSize, "pvGo");
  html += `<div class="overflow"><table class="dev"><tr><th>行号</th><th>片段</th>
    <th>文本（原刊括号原样，紫色 = 候选）</th><th>数据</th><th>阅读</th></tr>`;
  for (const r of d.rows) {
    const m = rowNorm(r);
    html += `<tr><td class="row-no">${m.row_no}</td><td>${chip("括号注候选", "cand")}</td>
      <td><div class="celltext">${rich(m.text_orig, { pb: false, cand: true })}</div></td>
      <td><details class="dev"><summary>数据</summary>${dataTable(m)}</details></td>
      <td><a class="backlink" href="#/p/${m.passage_id}?ctx=1">看上下文 →</a></td></tr>`;
  }
  html += `</table></div>
    <p class="quiet">核对方法：点「阅读」打开上下文页对照前后文，判断该括号是否注文；
    状态改动只由人工完成，系统不自动变更任何 status。</p>`;
  body.innerHTML = html;
}

/* ================= 项目说明 ================= */
async function aboutView() {
  const view = $("#view"), revision = routeRevision;
  const [books, catalog, boot] = await Promise.all([
    getBooks(), tryCatalog(), window.YindeBoot || Promise.resolve({mode:"api"})]);
  if (revision !== routeRevision) return;
  const demo = boot.kind === "demo";
  const summary = catalog && catalog.volume_totals && catalog.volume_totals.in_library;
  view.innerHTML = `<div class="page-heading"><p class="eyebrow">来源与使用范围</p><h1>原文有出处，使用有边界</h1>
    <p>这里说明文本从哪里来、收录了多少，以及哪些判断尚不能替你作出。</p></div>
    <section class="prose-section"><h2>文本来源</h2>
      <p>${demo ? "当前为自制演示样例，不含真实史料，不能用于史料引用。" : "本地文本来自收录的 Kanripo 数字文本，具体版本随书目与出处展示。它们是数字转录文本，不等同于原刻扫描或经过人工逐字校勘的版本。"}</p>
      <p>书名、版本、原文件和页码有记录时会随结果提供；缺失时明确显示未提供，不推测补齐。
      <a href="#/books">浏览当前 ${books.length} 部收录书目 →</a></p></section>
    <section class="prose-section"><h2>收录完整性</h2>
      ${summary ? `<p>目录快照记载：${num((summary.by_status || {}).partial)} 部收录不全，${num((summary.by_status || {}).unknown)} 部卷次信息不全。
        快照日期：${esc((catalog.volume_generated_at || catalog.generated_at || "未提供").slice(0,10))}。这不是本次实时校验结果。</p>`
      : `<p>当前模式没有提供可核验的卷次完整性资料，不能据书目数量认定收录完整。</p>`}
      <p>未收录的部分不会参与检索。没有搜到，只能说明本次查询没有在收录范围内命中。</p>
      ${catalog ? `<p><a href="#/coverage">查看详细收录范围 →</a></p>` : ""}</section>
    <section class="prose-section"><h2>正文与括注</h2><p>部分括号内容由程序自动分离，显示为“原刊括注”。
      这种标记只描述文本形式，不能确定注者或正文归属；原文仍保留，你无需承担逐条校对任务。</p>
      <p>正文阅读流会包含自动识别的括注，并使用独立样式提示，不会把它们无声混入正文。
      简体显示是阅读辅助，引用应核对收录原文。</p></section>
    <section class="prose-section"><h2>如何判断可用性</h2><p>文件哈希和字符对账只能验证解析结果与所收录文件一致，
      不能证明上游转录无误、史实正确或版本完整。本页不将历史校验报告当成实时“已通过”认证。</p>
      <p>引用前请查看版本、出处和上下文；需要严谨校勘时，还应对照相应底本或影印本。</p></section>
    <details class="maintenance"><summary>维护工具与实验功能</summary><p>以下入口供维护与诊断，不属于日常阅读步骤。</p>
      <p><a href="#/coverage">篇卷覆盖资料</a> · <a href="#/pending">括注识别记录</a> ·
      <a href="#/ask">提问检索（实验）</a></p></details>`;
}

/* ================= 提问（第四阶段） ================= */
/* 用户直接问一句自然语言，系统做的是：问题分析 → 实体/意图识别 → 古代表达扩展
 * → 召回 → 排序 → 事件级聚合 → 不同史书对照。
 * **不生成答案**：页面上出现的每一段正文都是数据库里的 text_orig 原样相接，
 * 系统只负责把线索摆出来，判断留给读者。 */
const TEXT_MODES = [["simplified", "简体阅读"], ["orig", "原文"]];
const TEXT_MODE_TIP = {
  orig: "保留收录底本的原有字形",
  simplified: "程序转换，仅供阅读；引用请核对原文",
};
const INTENT_LABEL = {
  death: "死亡", flight: "出亡/流亡", duration: "时长", birth: "出身",
  identity: "身份", relation: "关系", event: "事件", reason: "原因",
  time: "时间", place: "地点",
};
let askState = { q: "", mode: "standard", text: readingMode, loading: false,
                 terms: [], simpleTerms: [], blocks: [] };

async function askView(params) {
  if (typeof punctuatedSearchView === 'function' && await punctuatedSearchView(params,routeRevision,true)) return;
  const view = $("#view");
  askState = { ...askState, q: params.q ?? "", mode: params.mode || "standard",
               text: readingMode };
  view.innerHTML = `<div class="searchbar">
      <input id="aq" type="text" value="${esc(askState.q)}"
        placeholder="用一句话问，如：齐桓公是什么时候死的？">
      <label class="modepick" title="${esc(MODE_TIP.standard)}">显示长度
        <select id="amode" onchange="onAskMode(this.value)">
          ${BLOCK_MODES.map(([v, t]) => `<option value="${v}"
            ${askState.mode === v ? "selected" : ""}>${t}</option>`).join("")}
        </select>
      </label>
      <label class="modepick" title="${esc(TEXT_MODE_TIP[askState.text])}">史料显示
        <select id="atext" onchange="onAskText(this.value)">
          ${TEXT_MODES.map(([v, t]) => `<option value="${v}"
            ${askState.text === v ? "selected" : ""}>${t}</option>`).join("")}
        </select>
      </label>
      <button class="btn primary" onclick="doAsk()">提问</button>
    </div>
    <div id="result"><div class="load">直接问一句试试：<br>
      「齐桓公是什么时候死的？」「晋文公重耳流亡了多少年？」「商鞅变法是怎么回事？」<br>
      <span class="quiet">系统只检索并聚合史料原文，不生成答案；未命中不代表原书没有记载。</span></div></div>`;
  const aq = $("#aq");
  aq.addEventListener("keydown", e => { if (e.key === "Enter") doAsk(); });
  if (askState.q) doAsk(); else aq.focus();
}
window.onAskMode = v => {
  askState.mode = v || "standard";
  if (askState.q) doAsk();
};
window.onAskText = v => window.setReadingMode(v);

function doAsk() {
  if (askState.loading) return;
  const aq = $("#aq"); if (aq) askState.q = aq.value.trim();
  const am = $("#amode"); if (am) askState.mode = am.value;
  const at = $("#atext"); if (at) askState.text = at.value;
  if (!askState.q) { $("#aq").focus(); return; }
  const rp = { q: askState.q, level: "question", mode: askState.mode,
               text: askState.text };
  history.replaceState(null, "", `#/ask?${qs(rp)}`);
  const box = $("#result");
  box.innerHTML = `<div class="load">正在分析问题、查找相关史料…</div>`;
  askState.loading = true;
  api(`/api/search?${qs(rp)}`)
    .then(res => { askState.loading = false; renderAsk(res); })
    .catch(e => { askState.loading = false;
      box.innerHTML = `<div class="card"><b>提问失败</b><br>${esc(e.message)}</div>`; });
}

function askAnalysisCard(res) {
  const qq = res.question || {};
  const ents = (qq.entities || []).map(e =>
    chip(`${e.entity}`, "main",
         `问句里写作「${e.matched}」，权重 ${e.weight}：${e.why}`)).join(" ");
  const ints = (qq.intents || []).map(i =>
    chip(INTENT_LABEL[i] || i, "structure", `意图 ${i}`)).join(" ");
  const groups = (res.expanded && res.expanded.groups) || [];
  const rows = groups.map(g => `<tr><td class="mono">${esc(g.role)}</td>
      <td>${(g.terms || []).map(t => `<span class="tok">${esc(t)}</span>`).join("")}</td>
      <td class="quiet">${esc(g.note || "")}</td></tr>`).join("");
  return `<details class="card" open><summary class="sum">系统从这个问题里读出了什么
      <span class="quiet">（全部由确定性规则得出，可逐条复核）</span></summary>
    <div class="askqa">
      <div><b>问句</b>：${esc(res.q || "")}</div>
      <div><b>繁简统一</b>：${esc((qq.text && qq.text !== res.q)
        ? `${res.q} → ${qq.text}` : "无需转换")}</div>
      <div><b>人物实体</b>：${ents || `<span class="quiet">未识别到人物实体</span>`}</div>
      <div><b>意图</b>：${ints || `<span class="quiet">未识别到明确意图</span>`}</div>
      ${qq.years && qq.years.length ? `<div><b>纪年</b>：${esc(qq.years.join("、"))}</div>` : ""}
    </div>
    ${rows ? `<div class="overflow"><table class="dev">
      <tr><th>检索词组</th><th>扩展出的词（组内任一命中）</th><th>依据</th></tr>${rows}</table></div>` : ""}
    <p class="quiet">扩展出的每个词都在语料里实际出现，系统不生成任何语料里没有的词。</p>
  </details>`;
}

function renderAsk(res) {
  askState.last = res;
  const box = $("#result");
  const ag = res.aggregation || { events: [], sources: [], notes: [] };
  const notes = (res.notes || []).concat(ag.notes || []);
  const terms = (res.expanded && res.expanded.all_terms) || [];
  askState.terms = terms;
  askState.simpleTerms = res.terms_simplified || [];
  // expandBlock 靠 searchState.results[idx] 取片段，这里把事件里的片段按同一
  // 顺序摊平，序号与页面上的 blk{i} 一一对应，展开上下文不用另写一套。
  askState.blocks = [];
  ag.events.forEach(ev => (ev.blocks || []).forEach(b => askState.blocks.push(b)));
  searchState.results = askState.blocks;
  searchState.terms = terms;

  let html = askAnalysisCard(res);
  html += `<div class="asknotes">${notes.map(n =>
    `<div class="quiet">· ${esc(n)}</div>`).join("")}</div>`;

  if (!ag.events.length) {
    html += `<div class="card"><b>语料中没有找到相关史料</b><br>
      系统如实返回空，不编造答案。可以换个问法，或改用
      <a class="backlink" href="#/search?q=${encodeURIComponent(res.q || "")}">全文检索</a>。<br>
      <span class="quiet">这句话说的是<b>我们的语料</b>里没有，不是「史书上没有」——
      语料收了多少部、多少卷，见
      <a class="backlink" href="#/coverage">收录范围</a>。</span></div>`;
    box.innerHTML = html;
    return;
  }

  const nBlocks = ag.n_blocks || askState.blocks.length;
  html += `<div class="resulthead">
      共 <b>${ag.events.length}</b> 件事 · ${num(nBlocks)} 段史料 ·
      涉及 <b>${ag.sources.length}</b> 部史书
      <span class="quiet">· 同一件事在不同史书里各自成条，系统不合并、不裁决异同</span>
    </div>`;
  html += `<div class="srclist">${ag.sources.map(s =>
    `<span class="chip structure" title="该书的记载各自成条">《${esc(s.book_title)}》
      ${num(s.n_events)} 件事</span>`).join("")}</div>`;

  let i = 0;
  ag.events.forEach((ev, ei) => {
    const loc = [ev.juan, ev.section, ev.subsection,
      ev.division && `${ev.division}部`].filter(Boolean).join(" · ");
    html += `<div class="eventcard">
      <div class="evhead">
        <span class="evno">${ei + 1}</span>
        <span class="hit-book">《${esc(ev.book_title || "暂无")}》</span>
        ${loc ? `<span class="hit-loc">${esc(loc)}</span>` : `<span class="chip structure">卷/篇暂无</span>`}
        ${chip(`相关度 ${num(ev.relevance)}`, "main", "第四阶段打分：实体/意图/同段共现逐项相加")}
        ${ev.match_count > 1 ? chip(`本段命中 ${num(ev.match_count)} 处`, "main") : ""}
        <span class="quiet">${whyText(ev)}</span>
      </div>`;
    ev.blocks.forEach(b => {
      html += blockCard(b, terms, i, askState.text, askState.simpleTerms); i += 1; });
    html += `</div>`;
  });
  html += `<p class="quiet">以上正文全部来自数据库 <span class="mono">text_orig</span>，
    按同一文件内的真实次序相接，不改写、不补标点、不摘要。相关度是排序用的分数，
    不是对史料可信度的评判。简体为程序按系统字符表转换所得，引用以收录底本原文为准。</p>`;
  box.innerHTML = html;
}

// 把打分明细翻成人话：为什么这一段被判为相关。
// 按分值从高到低取前几项 —— 明细的键名本身就是说明（「实体:管仲」「问句原词:重耳」
// 「2个实体同段」），分值最高的那条才是判它相关的首要理由。
function whyText(ev) {
  const d = (ev.blocks[0] && ev.blocks[0].why && ev.blocks[0].why.detail) || {};
  const parts = Object.keys(d).sort((a, b) => d[b] - d[a]).slice(0, 4);
  return parts.length ? `判为相关：${parts.join("；")}` : "";
}

/* ---------- 启动 ---------- */
async function headerStats() {
  try {
    const st = await getStats();
    const el = $("#statsMini");
    if (el) el.textContent = `${st.books} 部收录`;
  } catch (e) { /* 服务器未就绪时静默 */ }
}

/* 页脚书目（6.3-I）：原先写死 7 个书名，每加一本书它就说一次假话。改成按数据填。
 * **只在本地 API 模式填**：演示模式的页脚由 boot.js 换成「本站不含真实史料」的
 * 声明（那里一个真实书名都不许出现），静态导出同理 —— 两处都不填，页脚只剩
 * 那句通用说明，宁可不列书名，也不列一份错的。 */
async function footBooks() {
  const boot = window.YindeBoot ? await window.YindeBoot : { mode: "api" };
  const el = $("#footBooks");
  if (!el || boot.mode !== "api") return;
  try {
    const books = await getBooks();
    el.textContent = `${books.length} 部收录 · `;
  } catch (e) { /* 取不到就留空，通用说明那句话还在 */ }
}
route();
headerStats();
footBooks();
