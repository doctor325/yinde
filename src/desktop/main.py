"""Desktop entry point: no console, no fixed port, no native JavaScript bridge."""
from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys
import threading
import time

from desktop.runtime import DesktopServer, InstanceLock
from desktop.windows import activate, window_state


def project_root():
    if getattr(sys, "frozen", False):
        marker = Path(sys.executable).parent / "yinde-project.json"
        settings = json.loads(marker.read_text(encoding="utf-8"))
        return (marker.parent / settings["relative_root"]).resolve(strict=True)
    return Path(__file__).resolve().parents[2]


def notify(message, error=False):
    ctypes.windll.user32.MessageBoxW(None, message, "引得", 0x10 if error else 0x40)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke-test", action="store_true", help="运行真实窗口自动验收后退出")
    parser.add_argument("--check-search", help="从真实窗口的搜索框提交一条问题后退出")
    evidence = parser.add_mutually_exclusive_group()
    evidence.add_argument("--expected-comparison", nargs=4, metavar=("LEFT", "RIGHT", "COMMON", "DIFF"),
                          help="定向核对两侧原句、共同字串、差异字及两次返回")
    evidence.add_argument("--expected-reading", help="检查本地释读、出处高亮和返回，填写预期引文片段")
    evidence.add_argument("--expected-reason", help="点开理由与建议，核对指定原句片段后返回")
    evidence.add_argument("--expected-instrument", help="在指定结果卡点开所用器物并核对原文，再返回搜索")
    evidence.add_argument("--expected-appointment", help="核对任命原句并返回")
    parser.add_argument("--expect-reversed", action="store_true", help="要求结果指出任命方向相反")
    parser.add_argument("--parallel-chunk", type=int, help="从引语边界不明的版本点击同句出处")
    parser.add_argument("--expected-chunk", type=int, help="要求在前五条中显示的片段 ID")
    parser.add_argument("--require-semantic", action="store_true", help="验收必须包含实际可用的语义索引")
    parser.add_argument("--require-punctuated", action="store_true", help="验收必须包含本机标点本阅读")
    parser.add_argument("--check-spelling", action="store_true", help="仅验收异写建议、出处返回及改查")
    args = parser.parse_args(argv)
    if args.expected_comparison and (not args.check_search or not all(v.strip() for v in args.expected_comparison)):
        parser.error("--expected-comparison 需要搜索问句与四个非空对照项")
    if args.check_spelling:
        if args.check_search is not None or args.require_semantic or args.require_punctuated or args.smoke_test:
            parser.error("--check-spelling 需单独使用")
        args.smoke_test = True
    if args.expected_appointment is not None and (not args.expected_appointment.strip() or args.check_search is None):
        parser.error("--expected-appointment 需提供原句并与 --check-search 一起使用")
    if (args.expect_reversed or args.parallel_chunk is not None) and not args.expected_appointment:
        parser.error("任命方向和同句对照需与 --expected-appointment 一起使用")
    if args.expected_reading is not None and (not args.expected_reading.strip() or not args.check_search):
        parser.error("--expected-reading 需指定引文并与 --check-search 一起使用")
    if args.expected_reason is not None and (not args.expected_reason.strip() or args.check_search is None):
        parser.error("--expected-reason 需提供理由片段并与 --check-search 一起使用")
    if args.expected_instrument is not None and (not args.expected_instrument.strip() or args.check_search is None):
        parser.error("--expected-instrument 需提供器物名并与 --check-search 一起使用")
    if (args.check_search is None) != (args.expected_chunk is None):
        parser.error("--check-search 和 --expected-chunk 需要一起指定")
    if args.check_search is not None:
        args.smoke_test = True
    server = None
    lock = None
    owns_lock = False
    owner_file = None
    try:
        root = project_root()
        state = root / "src" / "data" / "desktop"
        state.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(state / "desktop.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logging.getLogger().setLevel(logging.INFO)
        logging.getLogger().addHandler(handler)
        lock = InstanceLock(state / "instance.lock")
        owner_file = state / "instance.json"
        if not lock.acquire():
            if args.smoke_test:
                return 3
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                try:
                    owner = json.loads(owner_file.read_text(encoding="utf-8"))
                    # A stale PID must never activate an unrelated executable.
                    if owner.get("executable") == sys.executable and activate(owner.get("pid"), sys.executable):
                        logging.info("Existing desktop window activated")
                        return 0
                except (OSError, ValueError, AttributeError):
                    pass
                time.sleep(0.1)
            notify("检测到引得进程，但未能找到可显示的窗口。请查看 src/data/desktop/desktop.log。", error=True)
            return 1
        owns_lock = True
        owner_file.write_text(json.dumps({"pid": os.getpid(), "executable": sys.executable}), encoding="utf-8")
        import webview
        server = DesktopServer(root).start()
        # WebView storage is kept in the repository, never in a global browser profile.
        profile = state / "webview-profile"
        profile.mkdir(exist_ok=True)
        window = webview.create_window("引得 · 史料检索", server.entry, width=1180, height=820,
                                       min_size=(760, 560), text_select=True, confirm_close=False)
        smoke = {"completed": False, "checks": {}, "error": None}

        def check_window():
            started = time.monotonic()
            try:
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline:
                    if window.evaluate_js("Boolean(document.querySelector('#readingMode') && window.setReadingMode)"):
                        break
                    time.sleep(0.2)
                else:
                    raise TimeoutError("界面未在60秒内就绪")
                finished = threading.Event()
                def receive(result):
                    smoke["checks"] = result
                    finished.set()
                if args.check_spelling:
                    script = r"""(async () => {
                      const find = selector => document.querySelector(selector);
                      const wait = async (predicate, label) => {
                        const deadline = Date.now()+90000;
                        while (!predicate()) {
                          if (Date.now()>deadline) throw new Error(label);
                          await new Promise(resolve=>setTimeout(resolve,100));
                        }
                      };
                      const input = () => find('#punctuatedSearchQuery');
                      const box = () => find('#punctuatedSearchResult[aria-busy="false"]');
                      const notice = () => box()?.querySelector('details.card');
                      const query = '李绩的表字叫什么？';
                      location.hash = '#/search';
                      await wait(input, '搜索框未显示');
                      input().value=query;
                      const start=performance.now();
                      find('#punctuatedSearchForm').requestSubmit();
                      await wait(()=>find('.search-preview .read-link') || box(), '等待候选超时');
                      const preview_ms=Math.round(performance.now()-start);
                      const preview=Boolean(find('.search-preview .read-link')) && !box();
                      await wait(box, '搜索未完成');
                      const search_ms=Math.round(performance.now()-start);
                      if (!notice()) throw new Error('未见建议 '+box().innerText.slice(0,100));
                      notice().querySelector('summary').click();
                      const suggested=notice().open && notice().textContent.includes('李勣');
                      const original=location.hash;
                      notice().querySelector('li a').click();
                      await wait(()=>find('.punctuated-body .punctuated-match') && find('#readerBack:not([hidden])'), '旁证未定位');
                      const quote=find('.punctuated-body .punctuated-match').textContent;
                      find('#readerBack').click();
                      await wait(notice, '未返回建议');
                      const returned=location.hash===original && input().value===query;
                      if (!notice().open) notice().querySelector('summary').click();
                      const change=[...notice().querySelectorAll('a')].find(a=>a.textContent.includes('改查'));
                      const old=box();
                      change.click();
                      await wait(()=>box() && box()!==old && input().value==='李勣','改查未完成');
                      return {preview,preview_ms,suggested,quote,located:/無恩|无恩/.test(quote),returned,
                              changed:box().textContent.includes('懋功'),search_ms};
                    })().catch(error=>({error:String(error)}))"""
                elif args.check_search is not None:
                    script = r"""(async ([query, expected, instrument, reason, appointment, reverse, parallel, reading, comparison]) => {
                      const until = async (ready) => {
                        const deadline = Date.now() + 90000;
                        while (!ready()) {
                          if (Date.now() >= deadline) throw new Error('等待史料检索超时');
                          await new Promise(resolve => setTimeout(resolve, 100));
                        }
                      };
                      location.hash = '#/search';
                      const form = () => document.querySelector('#punctuatedSearchForm');
                      const box = () => document.querySelector('#punctuatedSearchResult');
                      await until(() => form());
                      document.querySelector('#punctuatedSearchQuery').value = query;
                      const start = performance.now();
                      form().requestSubmit();
                      const idsOf = cards => cards.map(card => {
                        const match = card.textContent.match(/· 片段\s+([\d,]+)/);
                        return match ? Number(match[1].replaceAll(',', '')) : null;
                      });
                      await until(() => box()?.querySelector('.search-preview .punctuated-search-hit') ||
                        box()?.getAttribute('aria-busy') === 'false');
                      const previewIds = idsOf([...box().querySelectorAll('.search-preview .punctuated-search-hit')]);
                      const previewMs = previewIds.length ? Math.round(performance.now() - start) : null;
                      await until(() => box()?.getAttribute('aria-busy') === 'false');
                      const cards = [...box().querySelectorAll('.punctuated-search-hit')];
                      const ids = idsOf(cards);
                      const rank = ids.indexOf(expected) + 1;
                      const result = {query, expected, rank, first_five: ids.slice(0, 5),
                        expected_in_top_five: rank > 0 && rank <= 5,
                        evidence_search: Boolean(box().querySelector('.evidence-pipeline-note')),
                        status: cards.length ? 'results' : box().textContent.trim()};
                      result.preview_ms = previewMs;
                      result.preview_ids = previewIds;
                      if (comparison) {
                        result.search_ms = Math.round(performance.now() - start);
                        const [left,right,common,diff] = comparison;
                        const columns = () => [...(box()?.querySelectorAll('.parallel-columns article') || [])];
                        const sides = columns();
                        if (sides.length !== 2) return {...result,error:'未找到两栏对读'};
                        const [a,b] = sides.map(el=>el.getBoundingClientRect());
                        result.widths = [a.width,b.width];
                        result.two_columns = a.width>0 && b.width>0 && a.right<=b.left &&
                          Math.abs(a.top-b.top)<2 && sides.every(el=>el.scrollWidth<=el.clientWidth+1);
                        const has = (el, selector, text) => [...el.querySelectorAll(selector)]
                          .some(node=>node.textContent.includes(text) && node.getClientRects().length);
                        result.aligned = sides.every(el=>has(el,'.parallel-shared',common)) &&
                          sides.some(el=>has(el,'.parallel-variant',diff));
                        const original = location.hash;
                        const fingerprint = () => columns().map(el=>el.innerHTML).join('');
                        const before = fingerprint();
                        const simplify = t => window.YindeEngine.dualText.simplify(t).text;
                        result.visits = [];
                        for (const [i,phrase] of [left,right].entries()) {
                          const side = columns()[i], link = side.querySelector('a');
                          if (!link || !side.querySelector('.parallel-text').textContent.includes(phrase))
                            return {...result,error:'对读原句或链接缺失'};
                          const destination = link.hash;
                          link.click();
                          const marks = () => [...document.querySelectorAll('.punctuated-body .punctuated-match')];
                          const back = () => document.querySelector('#readerBack:not([hidden])');
                          await until(()=>marks().length && back());
                          const highlighted = marks().map(el=>el.textContent).join('');
                          const located = location.hash===destination && simplify(highlighted).includes(simplify(phrase));
                          back().click();
                          await until(()=>columns().length===2);
                          const returned = location.hash===original && fingerprint()===before &&
                            document.querySelector('#punctuatedSearchQuery')?.value===query;
                          result.visits.push({title:side.querySelector('h4').textContent,located,returned});
                        }
                        result.both_sources = result.visits.every(v=>v.located && v.returned);
                        return result;
                      }
                      if (reading) {
                        result.search_ms = Math.round(performance.now() - start);
                        const panel = () => box()?.querySelector('[data-reading]');
                        if (!panel()) return {...result, error: '未返回释读快照'};
                        await until(() => !panel()?.querySelector('button'));
                        result.reading_ms = Math.round(performance.now() - start);
                        result.reading_text = panel().textContent.trim().slice(0, 600);
                        const simplify = value => window.YindeEngine?.dualText?.simplify(value)?.text || value;
                        const link = [...panel().querySelectorAll('a')].find(a =>
                          simplify(a.closest('p')?.nextElementSibling?.textContent || '').includes(simplify(reading)));
                        if (!link) return {...result, error: '未找到对应原句的释读引用'};
                        const original = location.hash;
                        const summary = panel().textContent;
                        link.click();
                        const mark = () => document.querySelector('.punctuated-body .punctuated-match');
                        const back = () => document.querySelector('#readerBack:not([hidden])');
                        await until(() => mark() && back());
                        result.highlight = mark().textContent;
                        result.reading_match = simplify(result.highlight).includes(simplify(reading));
                        back().click();
                        await until(() => panel()?.querySelector('strong'));
                        result.returned = location.hash === original && panel().textContent === summary &&
                          document.querySelector('#punctuatedSearchQuery')?.value === query;
                        return result;
                      }
                      if (instrument || reason || appointment) {
                        result.search_ms = Math.round(performance.now() - start);
                        const card = cards[rank - 1];
                        const field = appointment ? '任命与官职' : reason ? '理由与建议' : '所用器物';
                        const label = [...(card?.querySelectorAll('.polity-evidence dt') || [])]
                          .find(dt => dt.textContent === field);
                        let link = label?.nextElementSibling?.querySelector('a');
                        const heading = label?.closest('section')?.querySelector('strong')?.textContent;
                        if (!link || heading !== (reverse ? '原文中的行动方向与问句相反' : '原文中的作答线索'))
                          return {...result, citation_error: '未见指定方向的证据'};
                        if (appointment) result.direction = heading;
                        if (parallel !== null) {
                          const other = cards[ids.indexOf(parallel)];
                          const section = [...(other?.querySelectorAll('.polity-evidence') || [])]
                            .find(el => el.querySelector('strong')?.textContent.includes('引语边界不明'));
                          const links = [...(section?.querySelectorAll('dd a') || [])];
                          const target = links.slice(1).find(a => a.hash === link.hash);
                          if (!target || links[0].hash.split('?')[0] === target.hash.split('?')[0])
                            return {...result, citation_error: '跨书同句链接不匹配'};
                          result.parallel_rank = ids.indexOf(parallel) + 1;
                          result.parallel_source = target.closest('dd').previousElementSibling.textContent;
                          link = target;
                        }
                        const original = location.hash;
                        const mark = () => document.querySelector('.punctuated-body .punctuated-match');
                        const back = () => document.querySelector('#readerBack:not([hidden])');
                        link.click();
                        await until(() => mark() && back());
                        result.highlight = mark().textContent;
                        const simplify = value => window.YindeEngine?.dualText?.simplify(value)?.text || value;
                        if (reason) result.reason_match = simplify(result.highlight).includes(simplify(reason));
                        else if (appointment) result.appointment_match = simplify(result.highlight) === simplify(appointment);
                        else result.instrument_match = simplify(result.highlight) === simplify(instrument);
                        back().click();
                        await until(() => box()?.querySelector('.punctuated-search-hit'));
                        result.returned = location.hash === original &&
                          document.querySelector('#punctuatedSearchQuery')?.value === query;
                        return result;
                      }
                      const evidence = cards[rank - 1]?.querySelector('.polity-evidence[data-status="supported"]');
                      if (evidence) {
                        const citations = [...evidence.querySelectorAll('dt')].map(label => ({
                          label: label.textContent,
                          link: label.nextElementSibling.querySelector('a')?.getAttribute('href')
                        }));
                        result.evidence_citations = citations;
                        result.evidence_summary = evidence.querySelector('p').textContent;
                        const identity = citations.find(c => c.label === '本纪身份互证') ||
                          citations.find(c => c.label === '本纪身份');
                        if (identity?.link?.startsWith('#/punctuated/')) {
                          location.hash = identity.link;
                          await until(() => document.querySelector('.punctuated-body .punctuated-match'));
                          result.identity_highlight = document.querySelector('.punctuated-body .punctuated-match').textContent;
                        }
                      }
                      return result;
                    })(""" + json.dumps([args.check_search, args.expected_chunk, args.expected_instrument, args.expected_reason,
                                         args.expected_appointment, args.expect_reversed, args.parallel_chunk, args.expected_reading, args.expected_comparison]) + ").catch(error => ({error: String(error)}))"
                else:
                    script = """(async () => {
                  const until = async (predicate, timeout = 30000) => {
                    const deadline = Date.now() + timeout;
                    while (!predicate()) {
                      if (Date.now() > deadline) throw new Error('页面等待超时: ' + document.querySelector('#view').textContent.slice(0, 200));
                      await new Promise(resolve => setTimeout(resolve, 100));
                    }
                  };
                  const health = await fetch('/api/desktop/health').then(r => r.json());
                  const books = await fetch('/api/books').then(r => r.json());
                  const search = await fetch('/api/search?q=' + encodeURIComponent('王安石') + '&variants=1&page_size=3').then(r => r.json());
                  const host = document.createElement('div'); document.body.appendChild(host);
                  const original = '國語，齊桓公𫝊 &KR123;';
                  host.innerHTML = readingTextHtml(original);
                  setReadingMode('simplified');
                  const simplified = host.textContent.includes('国语') && host.textContent.includes('齐桓公');
                  const special = host.textContent.includes('𫝊') && host.textContent.includes('&KR123;');
                  setReadingMode('orig'); const exact = host.textContent === original;
                  const safe = readingTextHtml('<img src=x onerror=alert(1)>').includes('&lt;img');
                  host.remove(); setReadingMode('simplified'); await readingSave;
                  const page = await fetch('/').then(r => r.text());
                  location.hash = '#/books';
                  await until(() => document.querySelector('#view h1')?.textContent.includes('书库'));
                  const bookRoute = document.querySelector('#view').textContent.includes('书库');
                  location.hash = '#/history-qa?source=original';
                  await until(() => document.querySelector('#historyQaForm'));
                  const qaRoute = Boolean(document.querySelector('#historyQaForm'));
                  location.hash = '#/search?source=original&q=' + encodeURIComponent('王安石');
                  await until(() => document.querySelector('#result .blk-text [data-reading-source]'));
                  const searchRoute = Boolean(document.querySelector('#result .read-link'));
                  const passageLink = document.querySelector('#result a[href^="#/p/"]').getAttribute('href');
                  const readLink = document.querySelector('#result .read-link').getAttribute('href');
                  location.hash = passageLink;
                  await until(() => document.querySelector('.readingtext [data-reading-source]') && document.querySelector('#ctxzone .ctx-item'));
                  const contextRoute = true;
                  location.hash = readLink;
                  await until(() => document.querySelector('.read-body [data-reading-source]'));
                  const readRoute = true;
                  const punctuatedStatus = await fetch('/api/punctuated/books').then(r => r.json());
                  let punctuatedCheck = !punctuatedStatus.available;
                  if (punctuatedStatus.available) {
                    const punctuatedBook = punctuatedStatus.books.find(b => b.readable > 0);
                    const chapters = await fetch('/api/punctuated/chapters?book=' + encodeURIComponent(punctuatedBook.book_id)).then(r => r.json());
                    const chapter = chapters.rows.find(r => r.status === 'readable');
                    location.hash = '#/punctuated/' + chapter.page_id;
                    await until(() => document.querySelector('.punctuated-body [data-reading-source]'));
                    const raw = document.querySelector('.punctuated-body [data-reading-source]').dataset.readingSource;
                    setReadingMode('orig');
                    const exactPunctuation = document.querySelector('.punctuated-body [data-reading-source]').textContent === raw;
                    setReadingMode('simplified'); await readingSave;
                    punctuatedCheck = exactPunctuation && document.querySelector('#view').textContent.includes('来源固定版本');
                  }
                  const qaResponse = await fetch('/api/experimental/history-qa', {method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({question: '王安石', generate: false})});
                  const qaResult = await qaResponse.json();
                  const semanticStatus = await fetch('/api/experimental/semantic/status').then(r => r.json());
                  let semanticCheck = !semanticStatus.ready;
                  let expandedCheck = !semanticStatus.ready;
                  let indexedCheck = !semanticStatus.ready;
                  let contextualCheck = !semanticStatus.ready;
                  if (semanticStatus.ready) {
                    location.hash = '#/semantic?source=original';
                    await until(() => document.querySelector('#semanticForm'));
                    document.querySelector('#semanticQuery').value = '王安石出任宰相的记载有哪些？';
                    document.querySelector('#semanticStrategy').value = 'expanded';
                    document.querySelector('#semanticForm').requestSubmit();
                    await until(() => document.querySelector('#semanticResult [data-reading-source]'), 90000);
                    semanticCheck = document.querySelector('#semanticResult').textContent.includes('语义');
                    expandedCheck = document.querySelector('#semanticResult').textContent.includes('字面线索：王安石');
                    indexedCheck = semanticStatus.lexical_backend === 'variant-like-prefilter-v1'
                      && document.querySelector('#semanticResult').textContent.includes('索引加速');
                    if (semanticStatus.modes?.includes('contextual')) {
                      document.querySelector('#semanticStrategy').value = 'contextual';
                      document.querySelector('#semanticForm').requestSubmit();
                      await until(() => document.querySelector('#semanticResult').textContent.includes('检索单位：原文片段'), 90000);
                      contextualCheck = Boolean(document.querySelector('#semanticResult [data-reading-source]'));
                    }
                  }
                  const primaryStatus = await fetch('/api/punctuated/search/status').then(r=>r.json());
                  let primarySearch=false, primaryContext=false, primarySemantic=false, relationExperiment=false, evidencePipeline=false;
                  if(primaryStatus.ready){
                    location.hash='#/search?q='+encodeURIComponent('王安石');
                    await until(()=>document.querySelector('#punctuatedSearchResult .punctuated-search-hit [data-reading-source]'));
                    primarySearch=document.querySelector('#view').textContent.includes('标点版优先')
                      && [...document.querySelectorAll('#punctuatedSearchResult .read-link')].every(a=>a.getAttribute('href').startsWith('#/punctuated/'));
                    const compare=document.querySelector('#punctuatedSearchResult a[href*="source=original"]');
                    const first=document.querySelector('#punctuatedSearchResult .read-link').getAttribute('href');
                    location.hash=first;
                    await until(()=>document.querySelector('.punctuated-location [data-reading-source]'));
                    setReadingMode('orig');await readingSave;
                    const exact=[...document.querySelectorAll('.punctuated-body [data-reading-source]')].every(n=>n.textContent===n.dataset.readingSource);
                    primaryContext=Boolean(compare)&&exact;
                    setReadingMode('simplified');await readingSave;
                    if(semanticStatus.ready){
                      const primaryQuestion='王安石出任宰相的记载有哪些？';
                      location.hash='#/search?'+qs({q:primaryQuestion,strategy:'expanded'});
                      await until(()=>document.querySelector('#punctuatedSearchResult .punctuated-search-hit [data-reading-source]'),90000);
                      primarySemantic=document.querySelector('#punctuatedSearchResult').textContent.includes('语义候选 60')
                        && [...document.querySelectorAll('#punctuatedSearchResult .read-link')].every(a=>a.getAttribute('href').startsWith('#/punctuated/'));
                      location.hash='#/search?'+qs({q:primaryQuestion,strategy:'relation'});
                      await until(()=>document.querySelector('#punctuatedSearchResult .relation-experiment-note')
                        && document.querySelector('#punctuatedSearchResult .punctuated-search-hit [data-reading-source]'),90000);
                      relationExperiment=location.hash.includes('strategy=relation')
                        && [...document.querySelectorAll('#punctuatedSearchResult .read-link')].every(a=>a.getAttribute('href').startsWith('#/punctuated/'));
                      location.hash='#/search?'+qs({q:primaryQuestion,strategy:'evidence'});
                      await until(()=>document.querySelector('#punctuatedSearchResult .evidence-pipeline-note')
                        && document.querySelector('#punctuatedSearchResult .evidence-audit'),90000);
                      evidencePipeline=location.hash.includes('strategy=evidence')
                        && ['部分史料包含所问要素和句式线索，请结合出处核对。',
                            '本次找到的史料中，尚未确认有片段能回答这个问题。']
                          .includes(document.querySelector('.evidence-pipeline-note').textContent)
                        && document.querySelector('.evidence-pipeline-note').dataset.pipelineVersion==='context-evidence-v2';
                    }
                  }
                  return {health: health.status === 'ready', books_loaded: books.length > 0, books_count: books.length,
                    search_has_hits: search.total > 0, search_total: search.total,
                    simplified, original_restored: exact, special_preserved: special, html_escaped: safe,
                    preferences_persisted: page.includes('window.YindeDesktopMode="simplified"'),
                    book_route: bookRoute, qa_route: qaRoute, search_route: searchRoute,
                    context_route: contextRoute, read_route: readRoute,
                    qa_local_evidence: qaResponse.ok && qaResult.evidence?.length > 0,
                    model_calls_zero: qaResult.metrics?.model_calls === 0,
                    semantic_index_ready: semanticStatus.ready, semantic_ui: semanticCheck, semantic_expanded: expandedCheck,
                    semantic_contextual: contextualCheck, semantic_indexed: indexedCheck,
                    punctuated_ready: punctuatedStatus.available, punctuated_reader: punctuatedCheck,
                    punctuated_primary_search:primarySearch,punctuated_primary_context:primaryContext,punctuated_primary_semantic:primarySemantic,
                    punctuated_relation_experiment:relationExperiment,punctuated_evidence_pipeline:evidencePipeline};
                })().catch(error => ({error: String(error)}))"""
                window.evaluate_js(script, callback=receive)
                if not finished.wait(300 if args.check_spelling else 180):
                    raise TimeoutError("窗口验收脚本超时")
                required = {"health", "books_loaded", "search_has_hits", "simplified", "original_restored",
                            "special_preserved", "html_escaped", "preferences_persisted", "book_route", "qa_route",
                            "search_route", "context_route", "read_route", "qa_local_evidence", "model_calls_zero", "semantic_ui"}
                if args.require_semantic:
                    required.add("semantic_index_ready")
                    required.add("semantic_expanded")
                    required.add("semantic_indexed")
                    required.add("semantic_contextual")
                if args.require_punctuated:
                    required.update({"punctuated_ready", "punctuated_reader", "punctuated_primary_search", "punctuated_primary_context"})
                    if args.require_semantic:
                        required.add('punctuated_primary_semantic')
                        required.add('punctuated_relation_experiment')
                        required.add('punctuated_evidence_pipeline')
                if args.check_search is not None:
                    required = {"expected_in_top_five", "evidence_search"}
                    if args.expected_comparison:
                        required.update({"two_columns", "aligned", "both_sources"})
                    if args.expected_reading:
                        required.update({"reading_match", "returned"})
                    if args.expected_reason:
                        required.update({"reason_match", "returned"})
                    if args.expected_appointment:
                        required.update({"appointment_match", "returned"})
                    if args.expected_instrument:
                        required.update({"instrument_match", "returned"})
                if args.check_spelling:
                    required = {"preview", "suggested", "located", "returned", "changed"}
                if (not isinstance(smoke["checks"], dict) or not required.issubset(smoke["checks"])
                        or not all(smoke["checks"][key] is True for key in required)):
                    raise AssertionError(f"window checks failed: {smoke['checks']}")
                smoke["completed"] = True
            except Exception as exc:
                smoke["error"] = str(exc)
                logging.exception("Desktop window smoke test failed")
            finally:
                smoke["elapsed_seconds"] = round(time.monotonic() - started, 3)
                window.destroy()

        def on_start():
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                activate(os.getpid(), sys.executable)
                native = window_state(os.getpid())
                if native and native["visible"] and not native["minimized"]:
                    logging.info("Desktop native window visible")
                    (state / "window-visibility.json").write_text(json.dumps(native), encoding="utf-8")
                    if args.smoke_test:
                        check_window()
                    return
                time.sleep(0.1)
            logging.error("Desktop native window did not become visible")
            if args.smoke_test:
                smoke["error"] = "native window hidden or absent"
                window.destroy()
            else:
                notify("引得窗口未能正常显示，请查看 src/data/desktop/desktop.log。", error=True)
                window.destroy()

        logging.info("Desktop window starting")
        webview.start(on_start, gui="edgechromium", debug=False,
                      private_mode=False, storage_path=str(profile))
        if args.smoke_test:
            server.close()
            smoke["service_stopped"] = not server.thread.is_alive()
            semantic = sys.modules.get("search.semantic_bridge")
            child = semantic.worker.proc if semantic else None
            if child:
                smoke["semantic_worker_pid"] = child.pid
                semantic.worker.close()
                smoke["semantic_worker_stopped"] = child.poll() is not None
            elif args.require_semantic:
                smoke["semantic_worker_stopped"] = False
                smoke["completed"] = False
            report = "window-search.json" if args.check_search is not None else "window-smoke.json"
            if args.expected_comparison:
                report = "window-comparison.json"
            if args.expected_reading:
                report = "window-reading.json"
            if args.check_spelling:
                report = "window-spelling.json"
            (state / report).write_text(json.dumps(smoke, ensure_ascii=False, indent=2), encoding="utf-8")
            return 0 if smoke["completed"] else 1
        return 0
    except Exception:
        logging.exception("Desktop startup failed")
        if not args.smoke_test:
            notify("引得启动失败。请查看项目 src/data/desktop/desktop.log。\n"
                   "请确认史料数据库存在，且本机已安装 Microsoft Edge WebView2 Runtime。", error=True)
        return 1
    finally:
        try:
            if server:
                server.close()
        finally:
            semantic = sys.modules.get("search.semantic_bridge")
            if semantic:
                semantic.worker.close()
            if owns_lock and owner_file:
                owner_file.unlink(missing_ok=True)
            if lock:
                lock.close()
            logging.info("Desktop stopped")


if __name__ == "__main__":
    raise SystemExit(main())
