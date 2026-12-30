"""Search a separate, source-bound punctuated edition; never relabel old hits."""
from contextlib import ExitStack, contextmanager
import hashlib
import json
import logging
from pathlib import Path
import re
import sqlite3
import time
import unicodedata

from search import punctuated, zh
from search.variants import GLYPH_GROUPS

VERSION = 'punctuated-chunks-v1'
MAX_CHARS = 240
OVERLAP = 40
# Windows script conversion leaves some attested historical character forms intact.
# Apply only to lookup expressions, never to quotations or source identities.
LOOKUP_EQUIVALENTS = (('於', '于'),) + tuple(
    # Only residual spellings need SQL replacement. Already simplified forms
    # can still use the trigram index without falling back to a table scan.
    (form, group[0]) for group in GLYPH_GROUPS for form in group[1:]
    if zh.to_simplified(form) != group[0]
)


def folder():
    return punctuated.index_path().parent / 'search-index'


def identity(path):
    s = path.stat()
    return dict(bytes=s.st_size, mtime_ns=s.st_mtime_ns)


def normalize(text):
    # Punctuation is ignored only in a derived lookup field, never in the quote.
    return ''.join(c for c in zh.to_simplified(text).lower()
                   if unicodedata.category(c)[0] in 'LN')


def lookup_text(text):
    for old, new in LOOKUP_EQUIVALENTS:
        text = text.replace(old, new)
    return text


def lookup_expression(column, term):
    # Existing indexes keep the original derived script forms. The same fold
    # must be applied to both sides of the LIKE predicate, on demand.
    for old, new in LOOKUP_EQUIVALENTS:
        if new in term:
            column = f"replace({column},'{old}','{new}')"
    return column


def tokens(query):
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 300:
        raise ValueError('检索内容须为1至300字')
    terms = list(dict.fromkeys(lookup_text(normalize(t)) for t in query.split()))
    terms = [t for t in terms if t]
    if not terms or len(terms) > 12:
        raise ValueError('请输入文字，最多12组空格分隔的词句')
    return terms


def iter_chunks(conn):
    """Contiguous source blocks, with hard boundaries at layers/tables/images."""
    rows = conn.execute('SELECT c.*,b.title AS book_title FROM chapters c JOIN books b USING(book_id) ORDER BY c.page_id')
    cid = 0
    for row in rows:
        d = dict(row)
        if d['status'] not in ('readable','insufficient_punctuation','partial_render'):
            continue
        blocks = json.loads(d['blocks_json'])
        runs, current, layer, heading = [], [], None, ''
        def flush():
            nonlocal current
            if current:
                runs.append((current, layer, heading))
                current = []
        for i, b in enumerate(blocks):
            kind = b.get('kind')
            next_layer = 'annotation' if kind == 'annotation' else 'body' if kind in ('body','glyph') else None
            if next_layer != layer or next_layer is None:
                flush()
            if kind == 'heading':
                heading = b.get('text', '')
            layer = next_layer
            if layer and b.get('text'):
                current.append((i,b['text']))
        flush()
        for run, layer, heading in runs:
            text = ''.join(t for _,t in run)
            offsets, at = [], 0
            for block, value in run:
                offsets.append((block,at,at+len(value)))
                at += len(value)
            start = 0
            while start < len(text):
                end = min(start + MAX_CHARS, len(text))
                if end < len(text):
                    boundaries = [m.end()+start for m in re.finditer(r'[。！？；\n]',text[start:end])]
                    end = max([b for b in boundaries if b >= start+MAX_CHARS//2], default=end)
                quote = text[start:end]
                if normalize(quote):
                    cid += 1
                    parts = [dict(block_index=i,start=max(start,a)-a,end=min(end,b)-a)
                             for i,a,b in offsets if a < end and b > start]
                    yield dict(chunk_id=cid,page_id=d['page_id'],book_id=d['book_id'],book_title=d['book_title'],
                               title=d['title'],heading=heading,layer=layer,status=d['status'],reason=d['reason'],
                               text_orig=quote,parts=parts,edition='维基文库录入本 · 标点版',
                               revision_id=d['revision_id'],source_url=d['source_url'],history_url=d['history_url'],
                               license_url=d['license_url'],attribution=d['attribution'],source_sha256=d['source_sha256'],
                               text_sha256=hashlib.sha256(quote.encode()).hexdigest())
                if end == len(text):
                    break
                start = max(start+1,end-OVERLAP)


def status():
    try:
        manifest = json.loads((folder()/'manifest.json').read_text(encoding='utf8'))
        if (not manifest.get('complete') or manifest.get('version') != VERSION
                or manifest['library'] != identity(punctuated.index_path())):
            return dict(ready=False,reason='标点版索引尚未完成或已过期')
        if not (folder()/'chunks.sqlite').is_file() or not (folder()/'vectors.npy').is_file():
            return dict(ready=False,reason='标点版索引文件缺失')
        return dict(ready=True,reason='直接检索标点版独立索引',manifest=manifest)
    except (OSError,ValueError,KeyError):
        return dict(ready=False,reason='标点版索引尚未完成')


@contextmanager
def connect(path=None):
    if path is None:
        if not status()['ready']:
            raise FileNotFoundError(status()['reason'])
        path = folder()/'chunks.sqlite'
    conn = sqlite3.connect(Path(path).as_uri()+'?mode=ro',uri=True)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute('PRAGMA temp_store=MEMORY')
        yield conn
    finally:
        conn.close()


def _fts_eligible(term):
    return len(term) >= 3 and not any(new in term for _, new in LOOKUP_EQUIVALENTS)


def lexical(conn, query, book=None, page=1, page_size=20, *, exists_only=False, identity=()):
    terms = tokens(query)
    if not 1 <= page <= 10000 or not 1 <= page_size <= 100:
        raise ValueError('页码或每页数量超出范围')
    if book and not conn.execute('SELECT 1 FROM books WHERE book_id=?',(book,)).fetchone():
        return dict(hits=[],total=0,book_available=False)
    # The FTS sidecar preserves simplified source text. An equivalence-expanded
    # term must not be prefiltered by just one form (which would lose the other).
    literal_terms = terms[1:] if identity else terms
    longer = [t for t in literal_terms if _fts_eligible(t)]
    table = 'chunks c'
    if not longer and conn.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='chunks_lookup'").fetchone():
        # A covering index avoids scanning large citation JSON for short words.
        # LIKE remains the final predicate; no candidate or rank is approximated.
        table += ' INDEXED BY chunks_lookup'
    where, args = [], []
    if longer:
        table += ' JOIN chunk_fts ON chunk_fts.rowid=c.chunk_id'
        where.append('chunk_fts MATCH ?')
        args.append(' AND '.join('"'+t.replace('"','""')+'"' for t in longer))
    for term in literal_terms:
        expression = lookup_expression('c.search_text', term)
        where.append(expression+' LIKE ?')
        args.append('%'+term+'%')  # normalize retained only letters/numbers.
    source_pages = []
    if identity:
        title, name = identity[0]['aliases']
        source_pages = sorted({volume['page_id'] for e in identity
                               for volume in (e,*e.get('continuations', ()))})
        placeholders = ','.join('?' for _ in source_pages)
        def alias_condition(alias):
            term = lookup_text(normalize(alias))
            args.append('%' + term + '%')
            return lookup_expression('c.search_text', term) + ' LIKE ?'

        person_terms = [alias_condition(title), alias_condition(name)]
        if not any(entry.get('short_titles') for entry in identity):
            args.extend(source_pages)
            person_terms.append(f'(c.page_id IN ({placeholders}) AND {alias_condition(title[1:])})')
        else:
            # Catalog-backed epithets may be shared across dynasties or editions.
            for entry in identity:
                forms = entry.get('short_titles', ())
                if not forms:
                    continue
                for volume in (entry, *entry.get('continuations', ())):
                    if not volume.get('source_sha256'):
                        continue
                    args.extend([volume['page_id'], volume['revision_id'], volume['source_sha256']])
                    matching = ' OR '.join(alias_condition(form) for form in forms)
                    person_terms.append(f"(c.page_id=? AND json_extract(c.payload,'$.revision_id')=? "
                                        f"AND json_extract(c.payload,'$.source_sha256')=? AND ({matching}))")
        where.append('(' + ' OR '.join(person_terms) + ')')
    if book:
        where.append('c.book_id=?');args.append(book)
    sql = ' FROM '+table+' WHERE '+' AND '.join(where)
    if exists_only:
        present = conn.execute('SELECT 1'+sql+' LIMIT 1',args).fetchone() is not None
        return dict(hits=[],total=int(present),book_available=True)
    total = conn.execute('SELECT count(*)'+sql,args).fetchone()[0]
    if total <= (page-1)*page_size:
        return dict(hits=[], total=total, book_available=True)
    order = 'bm25(chunk_fts),c.chunk_id' if longer else 'c.chunk_id'
    if source_pages:
        order = f'CASE WHEN c.page_id IN ({placeholders}) THEN 0 ELSE 1 END,'+order
    rows = conn.execute('SELECT c.payload'+sql+' ORDER BY '+order+' LIMIT ? OFFSET ?',
                        args+source_pages+[page_size,(page-1)*page_size]).fetchall()
    channel = 'biography' if identity else 'keyword'
    return dict(hits=[dict(chunk=json.loads(r[0]),channels=[channel]) for r in rows],total=total,book_available=True)


def _shared_scan(conn, anchor, tails, book):
    """First page and exact totals for LIKE-only probes with a common term."""
    if book and not conn.execute('SELECT 1 FROM books WHERE book_id=?', (book,)).fetchone():
        return [dict(hits=[], total=0, book_available=False) for _ in tails]
    table = 'chunks c'
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='chunks_lookup'").fetchone():
        table += ' INDEXED BY chunks_lookup'
    args = []

    def predicate(term):
        args.append('%' + term + '%')
        return lookup_expression('c.search_text', term) + ' LIKE ?'

    # Evaluate the remaining AND conditions only for matching rows. Keep
    # payloads out of the scan, including for probes with many thousands of hits.
    flags = [' AND '.join(map(predicate, tail)) or '1' for tail in tails]
    sql = f"SELECT c.chunk_id, {', '.join(flags)} FROM {table} WHERE " + predicate(anchor)
    if book:
        sql += ' AND c.book_id=?'
        args.append(book)
    totals = [0] * len(tails)
    pages = [[] for _ in tails]
    for row in conn.execute(sql + ' ORDER BY c.chunk_id', args):
        for i, match in enumerate(row[1:]):
            if match:
                totals[i] += 1
                if totals[i] <= 20:
                    pages[i].append(row[0])
    ids = sorted({cid for page in pages for cid in page})
    payloads = {}
    if ids:
        placeholders = ','.join('?' for _ in ids)
        payloads = dict(conn.execute(
            f'SELECT chunk_id,payload FROM chunks WHERE chunk_id IN ({placeholders})', ids))
    return [dict(hits=[dict(chunk=json.loads(payloads[cid]), channels=['keyword']) for cid in page],
                 total=total, book_available=True) for page, total in zip(pages, totals)]


def _expanded_probes(conn, queries, book=None):
    """Preserve plan order for fusion. FTS probes retain their own BM25 ranking."""
    groups = {}
    for i, query in enumerate(queries):
        terms = tokens(query)
        key = i if any(map(_fts_eligible, terms)) else terms[0]
        groups.setdefault(key, []).append((i, terms[1:]))
    results = [None] * len(queries)
    for key, group in groups.items():
        start = time.perf_counter()
        # A standalone two-character LIKE probe needs the count and first page.
        # Reuse the same covering scan as grouped probes instead of scanning twice.
        if len(group) == 1 and not (isinstance(key, str) and len(key) == 2 and not group[0][1]):
            found = [lexical(conn, queries[group[0][0]], book, page_size=20)]
        else:
            found = _shared_scan(conn, key, [tail for _, tail in group], book)
        elapsed = (time.perf_counter() - start) * 1000
        for (i, _), result in zip(group, found):
            probe = dict(query=queries[i], total=result['total'], elapsed_ms=round(elapsed / len(group), 2))
            if len(group) > 1:
                probe.update(shared_term=key, amortized_over=len(group))
            results[i] = (result, probe)
    return results


def fused(dense, batches, limit=20):
    candidates = {}
    # One lexical channel, interleaved across rule probes to limit entity-only domination.
    lexical_hits, seen = [], set()
    for offset in range(max((len(b) for b in batches),default=0)):
        for batch in batches:
            if offset < len(batch):
                hit = batch[offset];cid = hit['chunk']['chunk_id']
                if cid not in seen:
                    seen.add(cid);lexical_hits.append(hit)
    for label,hits in (('semantic',dense),('keyword',lexical_hits[:60])):
        for rank,hit in enumerate(hits,1):
            cid = hit['chunk']['chunk_id']
            value = candidates.setdefault(cid,dict(chunk=hit['chunk'],channels=[],ranks={},rrf=0))
            value['channels'].append(label);value['ranks'][label]=rank;value['rrf']+=1/(60+rank)
            if 'semantic_score' in hit:value['semantic_score']=hit['semantic_score']
    selected = []
    def overlap(a,b):
        if a['page_id']!=b['page_id']:return False
        shared = sum(max(0,min(x['end'],y['end'])-max(x['start'],y['start']))
                     for x in a['parts'] for y in b['parts'] if x['block_index']==y['block_index'])
        return shared/max(1,min(len(a['text_orig']),len(b['text_orig'])))>=.8
    for value in sorted(candidates.values(),key=lambda h:(-h['rrf'],h['chunk']['chunk_id'])):
        if not any(overlap(value['chunk'],v['chunk']) for v in selected):selected.append(value)
        if len(selected)>=limit:break
    return selected


def _role_preview(query, frame, fused_hits, supplement, dense):
    """Surface one source early. Never attach a provisional audit to a result."""
    from search import role_detail
    first = fused_hits[:5]
    # The final scorer receives the original hits, in their original order.
    # Only copy the source payload into a temporary review record.
    unique = {}
    source = 'person_opening' if frame['kind'] == 'advice' else 'grounded'
    for group, channel in ((first, None), (supplement, source),
                           (fused_hits[5:], None), (dense, 'semantic')):
        for hit in group:
            c = hit['chunk']
            row = dict(chunk=c, channels=[channel]) if channel else hit
            unique.setdefault(c['chunk_id'], row)
    candidates = [dict(chunk=h['chunk'], evidence_audit={}) for h in unique.values()]
    try:
        role_detail.review(query, candidates, frame=frame)
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
        logging.getLogger(__name__).warning('预览核对不可用，保留原候选', exc_info=True)
        return first
    for hit in candidates:
        # A contrary passage without its role warning can be misleading.
        if hit.get('role_detail', {}).get('reversed') is False:
            chunk = hit['chunk']
            if any(h['chunk']['chunk_id'] == chunk['chunk_id'] for h in first):
                return first
            return [unique[chunk['chunk_id']], *first[:4]]
    return first


def _event_location_probe(query, raw):
    """Form a conjunction for a short military event with an explicit location."""
    if not raw['hits'] or raw['total'] != len(raw['hits']):
        return None
    match = re.fullmatch(
        r'[\u3400-\u9fff]{1,6}?[伐攻克破败袭围]'
        r'(?P<object>[\u3400-\u9fff]{1,4})[于於](?P<place>[\u3400-\u9fff]{1,5})',
        zh.to_simplified(query.strip()),
    )
    if not match or match['object'] == match['place']:
        return None
    return f"{match['object']} {match['place']}"


def _attested_place_batches(conn, query, book, groups):
    """Add only whole location forms from explicitly paired original sources."""
    from search import activity_context
    from search.polity_evidence import Sources

    frame = activity_context.parse(zh.to_simplified(query))
    if not frame or not frame.get('anchor'):
        return [], []
    anchor = normalize(frame['anchor'])
    matches = [group for group in groups if any(normalize(item['place']) == anchor for item in group)]
    if not matches:
        return [], []
    if len(matches) != 1:
        raise ValueError('同一地名有多组异体出处')
    group = matches[0]
    forms = [normalize(item['place']) for item in group]
    if len(group) != 2 or len(set(forms)) != 2 or any(len(form) < 2 for form in forms):
        raise ValueError('异体地名须提供两种完整写法')
    try:
        with punctuated.connect() as library:
            sources = Sources(conn, library, {})
            refs = [sources.check(item['reference']) for item in group]
    except (FileNotFoundError, ValueError) as exc:
        logging.getLogger(__name__).warning('Skipped place expansion with unavailable source: %s', exc)
        return [], []
    if len({ref['page_id'] for ref in refs}) != 2 or any(
        item['place'] not in ref['quote'] for item, ref in zip(group, refs)
    ):
        raise ValueError('地名写法须能在不同篇章的出处中核对')

    alternative = next(form for form in forms if form != anchor)
    started = time.perf_counter()
    found = lexical(conn, alternative, book, page_size=20)
    hits = [h for h in found['hits'] if h['chunk']['layer'] == 'body'
            and normalize(h['chunk']['heading']) != '校勘记']
    return [hits], [dict(query=alternative, kind='attested_place_variant', anchor=anchor,
                         total=found['total'], sampled=len(hits), references=refs,
                         elapsed_ms=round((time.perf_counter()-started)*1000, 2))]


def run(query, book=None, mode='keyword', page=1, cur=None, *, place_attestations=(), preload_reranker=False, on_preview=None,
        strike_budget=False, event_budget=False, parallel_recall=False):
    if type(parallel_recall) is not bool or (parallel_recall and mode != 'evidence'):
        raise ValueError('并行召回实验仅支持证据检索')
    if (type(strike_budget) is not bool or type(event_budget) is not bool
            or (strike_budget and event_budget)
            or ((strike_budget or event_budget) and mode != 'evidence')):
        raise ValueError('精排实验仅支持证据检索，请只启用一个布尔开关')
    tokens(query)
    if mode not in ('keyword','semantic','hybrid','expanded','relation','evidence'):
        raise ValueError('未知标点版检索方式')
    if mode != 'keyword' and page != 1:
        raise ValueError('语义候选仅提供前20条')
    started = time.perf_counter()
    timings = {}
    with connect() as conn, ExitStack() as stack:
        phase = time.perf_counter()
        from search.biography_lookup import resolved
        identity = resolved(query.split()[0]) if mode == 'keyword' else []
        raw = lexical(conn,query,book,page,identity=identity)
        timings['literal_ms'] = round((time.perf_counter()-phase)*1000,2)
        plan, probes, dense = None, [], []
        short_probes = {}
        batches = [raw['hits']] if mode != 'semantic' else []
        if mode == 'evidence' and place_attestations and raw['book_available']:
            variants, variant_probes = _attested_place_batches(conn, query, book, place_attestations)
            batches.extend(variants)
            probes.extend(variant_probes)
        location_probe = _event_location_probe(query, raw) if mode in ('keyword', 'evidence') else None
        annotation_only = location_probe and all(h['chunk']['layer'] == 'annotation' for h in raw['hits'])
        if mode == 'evidence' and location_probe:
            from search.evidence_pipeline import _quoted_reference
            phrase = normalize(query)
            if annotation_only or all(h['chunk']['layer'] == 'annotation'
                                      or _quoted_reference(phrase, h['chunk']['text_orig']) for h in raw['hits']):
                probe_started = time.perf_counter()
                found = lexical(conn, location_probe, book, page_size=20)
                literal_ids = {h['chunk']['chunk_id'] for h in raw['hits']}
                # Some editions store their collation notes as body blocks.
                additional = [h for h in found['hits']
                              if h['chunk']['layer'] == 'body'
                              and normalize(h['chunk'].get('heading', '')) != '校勘记'
                              and h['chunk']['chunk_id'] not in literal_ids][:5]
                batches.append(additional)
                probes.append(dict(query=location_probe, total=found['total'], sampled=len(additional),
                                   elapsed_ms=round((time.perf_counter()-probe_started)*1000,2)))
        def semantic_hits():
            from search.semantic_bridge import worker
            begin = time.perf_counter()
            response = worker.query(query, book=book, top_k=60, _punctuated=True,
                                    _preload=preload_reranker and mode == 'evidence')
            return response['hits'], round((time.perf_counter()-begin)*1000, 2)

        pending = None
        if mode in ('expanded','relation','evidence') and not raw['total'] and raw['book_available']:
            # Only the local model request leaves this thread. Both SQLite
            # connections and the query plan stay on the caller's thread.
            if parallel_recall:
                from concurrent.futures import ThreadPoolExecutor
                pool = stack.enter_context(ThreadPoolExecutor(max_workers=1))
                pending = pool.submit(semantic_hits)
            from search.semantic_candidates import plan_query
            # Request-local memoization only: repeated grounding checks share
            # the same read connection, edition and book scope.
            grounded = {}
            def exists(term):
                if term not in grounded:
                    grounded[term] = bool(lexical(conn,term,book,exists_only=True)['total'])
                return grounded[term]
            phase = time.perf_counter()
            plan = plan_query(cur,query,book,literal_exists=exists)
            timings['planning_ms'] = round((time.perf_counter()-phase)*1000,2)
            phase = time.perf_counter()
            for found, probe in _expanded_probes(conn, plan['search_queries'], book):
                batches.append(found['hits'])
                probes.append(probe)
                if mode == 'evidence' and not book:
                    terms = tokens(probe['query'])
                    if len(terms) == 1 and len(terms[0]) == 2:
                        short_probes[terms[0]] = found
            timings['expanded_lexical_ms'] = round((time.perf_counter()-phase)*1000,2)
        if mode != 'keyword' and raw['book_available']:
            if pending is None:
                dense, timings['semantic_ms'] = semantic_hits()
            else:
                wait = time.perf_counter()
                dense, timings['semantic_ms'] = pending.result()
                timings['semantic_wait_ms'] = round((time.perf_counter()-wait)*1000, 2)
                stack.close()
        phase = time.perf_counter()
        hits = raw['hits'] if mode == 'keyword' else fused(dense,batches)
        timings['fusion_ms'] = round((time.perf_counter()-phase)*1000,2)
        evidence_options = {'strike_budget': True} if strike_budget else {}
        if event_budget:
            evidence_options['event_budget'] = True
        if mode == 'evidence' and on_preview is not None and raw['book_available']:
            from search import role_detail
            frame = role_detail.parse(query)

            def preview(rows):
                if rows:
                    on_preview(dict(query=query, book=book, mode='preview', hits=rows,
                                    book_available=True, elapsed_ms=round((time.perf_counter()-started)*1000,2),
                                    candidate_counts=dict(semantic=len(dense), keyword=sum(map(len, batches)))))

            if frame and frame['kind'] in ('strike', 'advice'):
                def after_supplement(rows_in):
                    start = time.perf_counter()
                    rows = _role_preview(query, frame, hits, rows_in, dense)
                    timings['preview_review_ms'] = round((time.perf_counter()-start)*1000, 2)
                    preview(rows)
                hook = 'on_person_opening' if frame['kind'] == 'advice' else 'on_grounded'
                evidence_options[hook] = after_supplement
            else:
                preview(hits[:5])
        experiment = None
        if mode == 'relation' and raw['book_available']:
            from search import punctuated_relevance
            experiment = punctuated_relevance.evaluate(query,conn,dense,book,baseline_hits=hits)
            hits = experiment['hits']
            timings['relation_ms'] = experiment['elapsed_ms']
        evidence = None
        unavailable = False
        if mode == 'evidence' and raw['book_available']:
            from search import evidence_pipeline
            places = [p['query'] for p in probes if p.get('kind') == 'attested_place_variant']
            from search.semantic_bridge import SemanticUnavailable, SemanticBusy
            try:
                evidence = evidence_pipeline.evaluate(query,conn,dense,batches,book,activity_places=places, **evidence_options)
            except (SemanticUnavailable, SemanticBusy):
                # Keep the already fused source cards without attaching any audit claims.
                unavailable = True
            else:
                hits = evidence['hits']
                timings['evidence_ms'] = evidence['pipeline']['elapsed_ms']
        result = dict(query=query,book=book,mode=mode,page=page,page_size=20,hits=hits,
                      total=raw['total'] if mode=='keyword' else len(hits),book_available=raw['book_available'],
                      query_plan=plan,lexical_searches=probes,source_kind='wikisource',
                      candidate_counts=dict(semantic=len(dense),keyword=sum(len(b) for b in batches)),
                      elapsed_ms=round((time.perf_counter()-started)*1000,2),timings=timings,model_generation_calls=0)
        if unavailable:
            result['evidence_unavailable'] = True
        if evidence is not None:
            result['query_plan'] = evidence['query_plan']
            result['evidence_pipeline'] = evidence['pipeline']
            result['audited_candidate_ids'] = evidence['candidate_ids']
        if mode == 'evidence' and not book and evidence is not None and not evidence['pipeline'].get('courtesy_suggestion'):
            from search.parallel_person import suggestion
            try:
                phase = time.perf_counter()
                if notice := suggestion(conn, query, short_probes=short_probes):
                    result['spelling_suggestion'] = notice
                timings['spelling_ms'] = round((time.perf_counter()-phase)*1000, 2)
            except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
                logging.getLogger(__name__).warning('异写旁证不可用，保留原检索结果', exc_info=True)
        if mode == 'keyword' and annotation_only:
            result['reference_expansion'] = True
        if experiment is not None:
            result['baseline_query_plan'] = plan
            result['query_plan'] = experiment['query_plan']
            result['relation_experiment'] = {key:experiment[key] for key in ('selection','candidate_scan')}
            result['relation_experiment']['relation_verified'] = False
            result['relation_experiment']['candidate_counts'] = experiment['candidate_counts']
    from search.biography_lookup import lookup
    result['biographies'] = lookup(query,book) if mode == 'keyword' else []
    if mode == 'keyword' and page == 1:
        from search.person_index import lookup_people
        result['people'] = lookup_people(query, book)
    result['elapsed_ms'] = round((time.perf_counter()-started)*1000,2)
    import uuid
    from logging.handlers import RotatingFileHandler
    logger = logging.getLogger('yinde.punctuated.search')
    if not logger.handlers:
        logger.addHandler(RotatingFileHandler(punctuated.index_path().parent/'search-queries.jsonl',maxBytes=5000000,backupCount=2,encoding='utf8'))
        logger.setLevel(logging.INFO);logger.propagate=False
    result['trace_id']=uuid.uuid4().hex
    logger.info(json.dumps({**{k:v for k,v in result.items() if k not in ('hits', 'people', 'spelling_suggestion')},'selected':[
        dict(chunk_id=h['chunk']['chunk_id'],page_id=h['chunk']['page_id'],revision_id=h['chunk']['revision_id'],
             **({'evidence_audit':h['evidence_audit'],'context_relevance_score':h['context_relevance_score']} if 'evidence_audit' in h else {}),
             **({'relation_clues':h['relation_clues']} if 'relation_clues' in h else {})) for h in hits]},ensure_ascii=False))
    return result


class DenseIndex:
    def __init__(self, encoder):
        import numpy as np
        self.np,self.encoder = np,encoder
        if not status()['ready']:raise ValueError(status()['reason'])
        self.signature = (folder()/'manifest.json').read_bytes()
        self.manifest = json.loads(self.signature)
        from search.semantic_local import ENCODER_VERSION
        from search.semantic_bridge import state_dir
        receipt=json.loads((state_dir()/'onnx-receipt.json').read_text(encoding='utf8'))
        if (self.manifest['encoder_version']!=ENCODER_VERSION
                or self.manifest['encoder_artifact_sha256']!=receipt['onnx_sha256']):
            raise ValueError('标点索引与编码器不一致')
        with (folder()/'chunks.sqlite').open('rb') as source:
            if hashlib.file_digest(source,'sha256').hexdigest()!=self.manifest['chunks_sha256']:
                raise ValueError('标点片段索引校验失败')
        self.vectors=np.load(folder()/'vectors.npy',mmap_mode='r',allow_pickle=False)
        if self.vectors.shape!=tuple(self.manifest['vector_shape']) or self.vectors.dtype!=np.dtype('float32'):
            raise ValueError('标点向量矩阵不完整')

    def query(self, query, book=None, top_k=60):
        if not status()['ready'] or (folder()/'manifest.json').read_bytes()!=self.signature:
            raise ValueError('标点索引变化，请重启查询进程')
        np=self.np
        with connect() as conn:
            ids=None if not book else np.array([r[0]-1 for r in conn.execute('SELECT chunk_id FROM chunks WHERE book_id=? ORDER BY chunk_id',(book,))],dtype='int64')
            if ids is not None and not len(ids):return dict(hits=[])
            vector=self.encoder.encode([query],query=True)[0]
            scores=self.vectors@vector if ids is None else np.empty(len(ids),dtype='float32')
            if ids is not None:
                for start in range(0,len(ids),4096):scores[start:start+4096]=self.vectors[ids[start:start+4096]]@vector
            k=min(max(1,min(int(top_k),100)),len(scores))
            selected=np.argpartition(-scores,k-1)[:k] if k else []
            selected=sorted(selected,key=lambda i:(-float(scores[i]),int(i)))
            hits=[]
            for i in selected:
                cid=int(i if ids is None else ids[i])+1
                chunk=json.loads(conn.execute('SELECT payload FROM chunks WHERE chunk_id=?',(cid,)).fetchone()[0])
                hits.append(dict(chunk=chunk,semantic_score=float(scores[i])))
            if (folder()/'manifest.json').read_bytes()!=self.signature:raise ValueError('查询中索引变化')
            return dict(hits=hits)
