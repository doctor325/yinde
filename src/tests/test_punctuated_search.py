"""Independent edition identity, literal retrieval and hard source boundaries."""
import json
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from search import punctuated_search as S


class Search(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:');self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript('''CREATE TABLE books(book_id TEXT PRIMARY KEY,title TEXT);
          CREATE TABLE chapters(page_id INTEGER,book_id TEXT,title TEXT,status TEXT,reason TEXT,blocks_json TEXT,
           revision_id INTEGER,source_url TEXT,history_url TEXT,license_url TEXT,attribution TEXT,source_sha256 TEXT);
          INSERT INTO books VALUES('a','甲史'),('b','乙史');''')
        self.blocks=[{'kind':'body','text':'甲乙丙，遷於東都。'},
                     {'kind':'annotation','text':'注：丁戊己。'},
                     {'kind':'body','text':'庚辛'}, {'kind':'image','data':'data:image/png;base64,AA=='},
                     {'kind':'body','text':'壬癸。'}, {'kind':'table','tag':'td'},
                     {'kind':'body','text':'子丑寅。'}, {'kind':'table','tag':'td','closing':True},
                     {'kind':'body','text':'卯辰巳。'}, {'kind':'heading','text':'次章'},
                     {'kind':'body','text':'天地玄黃，宇宙洪荒。'*60}]
        self.db.execute('INSERT INTO chapters VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
            (1,'a','甲史/卷1','partial_render','源标记',json.dumps(self.blocks),10,'source','history','license','credit','hash'))
        self.chunks=list(S.iter_chunks(self.db))
        self.db.executescript('''CREATE TABLE chunks(chunk_id INTEGER PRIMARY KEY,book_id TEXT,page_id INTEGER,search_text TEXT,payload TEXT);
           CREATE VIRTUAL TABLE chunk_fts USING fts5(search_text,content='chunks',content_rowid='chunk_id',tokenize='trigram');''')
        for c in self.chunks:self.db.execute('INSERT INTO chunks VALUES(?,?,?,?,?)',
            (c['chunk_id'],c['book_id'],c['page_id'],S.normalize(c['text_orig']),json.dumps(c)))
        self.db.execute("INSERT INTO chunk_fts(chunk_fts) VALUES('rebuild')")

    def test_source_parts_exact_and_all_text_covered(self):
        coverage={i:set() for i,b in enumerate(self.blocks) if b['kind'] in ('body','annotation')}
        for c in self.chunks:
            self.assertEqual(c['text_orig'],''.join(self.blocks[p['block_index']]['text'][p['start']:p['end']] for p in c['parts']))
            self.assertEqual(c['source_sha256'],'hash');self.assertEqual(c['revision_id'],10)
            self.assertEqual(c['status'],'partial_render')
            self.assertLessEqual(len(c['text_orig']),S.MAX_CHARS)
            for p in c['parts']:coverage[p['block_index']].update(range(p['start'],p['end']))
        for i,covered in coverage.items():self.assertEqual(covered,set(range(len(self.blocks[i]['text']))))

    def test_annotation_image_and_table_are_boundaries(self):
        for query in ('東都注','己庚辛','庚辛壬癸','子丑寅卯辰巳'):
            self.assertEqual(S.lexical(self.db,query)['total'],0,query)
        note=S.lexical(self.db,'丁戊己')['hits'][0]['chunk']
        self.assertEqual(note['layer'],'annotation')

    def test_place_expansion_skips_unrelated_and_stale_sources(self):
        from search.attested_places import ATTESTED_PLACES

        with patch.object(S.punctuated, 'connect', side_effect=FileNotFoundError('old edition')) as library:
            self.assertEqual(S._attested_place_batches(
                self.db, '洄曲报捷那会儿，唐宪宗在干什么？', None, ATTESTED_PLACES), ([], []))
            library.assert_not_called()
            with self.assertLogs(S.__name__, level='WARNING'):
                self.assertEqual(S._attested_place_batches(
                    self.db, '凌云栅报捷那会儿，唐宪宗在干什么？', None, ATTESTED_PLACES), ([], []))
            library.assert_called_once()

    def test_script_punctuation_and_conjunction(self):
        a=S.lexical(self.db,'甲乙丙，迁于东都。')
        b=S.lexical(self.db,'甲乙丙 遷於東都')
        self.assertEqual([h['chunk']['chunk_id'] for h in a['hits']],[h['chunk']['chunk_id'] for h in b['hits']])
        self.assertTrue(a['total'])
        self.assertEqual(a['hits'][0]['chunk']['text_orig'],'甲乙丙，遷於東都。')
        self.assertGreater(S.lexical(self.db,'東都')['total'],0)
        self.assertGreater(S.lexical(self.db,'遷')['total'],0)

    def test_reviewed_lookup_groups_and_mixed_forms(self):
        from search.variants import GLYPH_GROUPS, term_variants
        for group in GLYPH_GROUPS:
            for c in group:
                self.assertEqual(S.tokens(c), [group[0]], c)
                self.assertTrue(set(group).issubset(term_variants(c)))
        self.assertTrue({'衞茲', '衛兹', '衞兹'}.issubset(term_variants('卫兹')))
        self.assertLessEqual(len(term_variants('吴卫镇会远录')), 32)
        for a, b in ('濬浚', '甯宁', '淩凌', '衛韋'):
            self.assertNotEqual(S.tokens(a), S.tokens(b))
            self.assertNotIn(b, term_variants(a))

    def test_reverse_and_missing_script_mappings(self):
        from search.variants import term_variants
        for query, source in [('高颎', '髙熲'), ('狄仁杰', '狄仁傑'), ('荀勖', '荀勗')]:
            self.assertIn(source, term_variants(query))
            self.assertIn(query, term_variants(source))
            self.assertEqual(S.tokens(query), S.tokens(source))
        self.assertNotIn('高穎', term_variants('高颎'))
        self.assertNotIn('伋', term_variants('汲'))
        self.assertEqual(S.lookup_expression('c.search_text', '狄仁杰'), 'c.search_text')

    def test_historical_surname_glyph_equivalence_keeps_original_text(self):
        # Model an existing index with both historical spellings and a
        # similarly written but different surname. No index rebuild required.
        originals = ('衞青還軍。', '衛青還軍。', '衞青出塞。', '韋青還軍。')
        for cid, text in enumerate(originals, 10000):
            chunk = dict(self.chunks[0], chunk_id=cid, text_orig=text)
            self.db.execute('INSERT INTO chunks VALUES(?,?,?,?,?)',
                            (cid, 'a', 1, S.normalize(text), json.dumps(chunk)))
        self.db.execute("INSERT INTO chunk_fts(chunk_fts) VALUES('rebuild')")
        for query in ('卫青', '衛青', '衞青'):
            result = S.lexical(self.db, query, page_size=2)
            self.assertEqual(result['total'], 3)
            self.assertEqual([h['chunk']['text_orig'] for h in result['hits']], list(originals[:2]))
            self.assertEqual(S.lexical(self.db, query, page=2, page_size=2)['hits'][0]['chunk']['text_orig'], originals[2])
        for query in ('卫青还军', '衞青還軍', '衛青 還軍'):
            result = S.lexical(self.db, query, book='a')
            self.assertEqual(result['total'], 2)
        self.assertEqual(S.lexical(self.db, '衛青', book='b')['total'], 0)
        from contextlib import nullcontext
        self.db.executescript('''ALTER TABLE chapters ADD COLUMN sort_number INTEGER;
            ALTER TABLE chapters ADD COLUMN punctuation_count INTEGER;
            ALTER TABLE chapters ADD COLUMN body_chars INTEGER;
            ALTER TABLE chapters ADD COLUMN search_text TEXT;
            UPDATE chapters SET status='readable', sort_number=1, punctuation_count=1, body_chars=3, search_text='衞青。';''')
        with patch.object(S.punctuated, 'connect', side_effect=lambda: nullcontext(self.db)):
            for query in ('卫青', '衛青', '衞青'):
                self.assertEqual(S.punctuated.chapters('a', query)['total'], 1)
                self.assertEqual(S.punctuated.chapters('b', query)['total'], 0)

    def test_book_filter_and_missing_edition(self):
        self.assertEqual(S.lexical(self.db,'甲乙丙','b')['total'],0)
        self.assertFalse(S.lexical(self.db,'甲乙丙','uncollected')['book_available'])
        self.assertTrue(S.lexical(self.db,'甲乙丙','a')['book_available'])

    def test_grounding_probe_preserves_existence_without_counting_every_hit(self):
        for query in ('甲乙丙','东都','天地','不存在','迁于东都','甲乙丙 东都'):
            for book in (None,'a','b','missing'):
                full=S.lexical(self.db,query,book)
                probe=S.lexical(self.db,query,book,exists_only=True)
                self.assertEqual(bool(full['total']),bool(probe['total']))
                self.assertEqual(full['book_available'],probe['book_available'])

    def test_shared_expansions_keep_order_scope_and_totals(self):
        for i in range(100, 125):
            self.db.execute('INSERT INTO chunks VALUES(?,?,?,?,?)',
                            (i, 'b', 2, '甲乙丁戊', json.dumps(dict(chunk_id=i))))
        self.db.execute("INSERT INTO chunk_fts(chunk_fts) VALUES('rebuild')")
        self.db.execute('CREATE INDEX chunks_lookup ON chunks(book_id,search_text)')
        queries = ['甲乙 丁', '甲乙 甲乙丙', '甲乙 丙遷於', '甲乙', '天地', '甲乙 丁 戊', '甲乙 丁 丙']
        for book in (None, 'a', 'b', 'missing'):
            expected = [S.lexical(self.db, q, book) for q in queries]
            actual = S._expanded_probes(self.db, queries, book)
            self.assertEqual(expected, [result for result, _ in actual])
            self.assertEqual(queries, [probe['query'] for _, probe in actual])
            self.assertEqual(5, actual[0][1]['amortized_over'])
            self.assertNotIn('shared_term', actual[1][1])

    def test_covering_index_preserves_count_order_and_pagination(self):
        cases=[(q,book,page,probe) for q in ('甲乙丙','天地','遷','迁于东都','不存在')
               for book in (None,'a','b') for page in (1,2) for probe in (False,True)]
        before=[S.lexical(self.db,q,book,page,2,exists_only=probe) for q,book,page,probe in cases]
        self.db.execute('CREATE INDEX chunks_lookup ON chunks(book_id,search_text)')
        after=[S.lexical(self.db,q,book,page,2,exists_only=probe) for q,book,page,probe in cases]
        self.assertEqual(before,after)

    def test_invalid_and_sql_operators_not_executed(self):
        for q in ('','  ','*_%','甲'*301):
            with self.assertRaises(ValueError):S.lexical(self.db,q)
        self.assertEqual(S.lexical(self.db,"' OR 1=1 --")['total'],0)
        with self.assertRaises(ValueError):S.lexical(self.db,'甲',page=0)

    def test_no_false_semantic_channel_and_dedup(self):
        raw=S.lexical(self.db,'天地玄黃')['hits']
        fused=S.fused([], [raw,raw])
        self.assertTrue(fused)
        self.assertTrue(all(h['channels']==['keyword'] and 'semantic_score' not in h for h in fused))
        dense=[dict(chunk=raw[0]['chunk'],semantic_score=.7)]
        both=S.fused(dense,[raw])
        self.assertEqual(both[0]['channels'],['semantic','keyword'])
        self.assertEqual(both[0]['semantic_score'],.7)

    def test_evidence_adds_a_scoped_probe_when_literal_matches_are_annotations(self):
        from contextlib import nullcontext
        from search import evidence_pipeline, semantic_bridge
        calls = []
        literal = {'chunk': {**self.chunks[1], 'text_orig': '某將擊破敵軍於北城。'}}
        body = {'chunk': {**self.chunks[0], 'text_orig': '將與敵軍戰於北城。'}}
        editorial = {'chunk': {**self.chunks[-1], 'heading': '校勘記', 'text_orig': '敵軍北城，底本誤。'}}

        def lexical(conn, query, book, *args, **kwargs):
            calls.append((query, book))
            hits = [literal] if query == '某将破敌军于北城' else [editorial, body]
            return dict(hits=hits, total=len(hits), book_available=True)

        with patch.object(S,'connect',side_effect=lambda: nullcontext(self.db)), \
             patch.object(S,'lexical',side_effect=lexical), \
             patch.object(semantic_bridge.worker,'query',return_value=dict(hits=[])), \
             patch.object(evidence_pipeline,'evaluate',return_value=dict(hits=[],query_plan={},pipeline={'elapsed_ms':0},candidate_ids=[])) as evaluate, \
             patch('logging.getLogger'):
            raw = S.run('某将破敌军于北城',book='a',mode='keyword')
            self.assertTrue(raw['reference_expansion'])
            self.assertEqual(raw['hits'],[literal])
            result = S.run('某将破敌军于北城',book='a',mode='evidence')
            self.assertEqual(result['lexical_searches'][0]['query'],'敌军 北城')
            self.assertEqual(evaluate.call_args.args[3],[[literal],[body]])
            self.assertEqual(calls,[('某将破敌军于北城','a'),('某将破敌军于北城','a'),('敌军 北城','a')])

    def test_advice_preview_requires_positive_review(self):
        from search import role_detail
        query = '甲乙为何劝丙丁攻打北城？'
        frame = role_detail.parse(query)
        first = [dict(chunk=dict(chunk_id=i)) for i in range(5)]
        bio = [dict(chunk=dict(chunk_id=7), private_score=9)]

        def check(q, candidates, *, frame):
            candidates[-1]['role_detail'] = dict(reversed=False)

        with patch.object(role_detail, 'review') as review:
            self.assertEqual(S._role_preview(query, frame, first, bio, []), first)
            review.side_effect = check
            rows = S._role_preview(query, frame, first, bio, [])
            self.assertEqual(rows, [dict(chunk=bio[0]['chunk'], channels=['person_opening']), *first[:4]])
            self.assertNotIn('role_detail', bio[0])

    def test_early_strike_source_only(self):
        from search import role_detail
        from copy import deepcopy
        query = '甲乙用什么打丙丁？'
        frame = role_detail.parse(query)
        first = [dict(chunk=dict(chunk_id=i)) for i in range(5)]
        fallback = [dict(chunk=dict(chunk_id=8), private_score=42)]
        dense = [first[0], fallback[0]]
        original = deepcopy((first, fallback, dense))

        def mark(q, candidates, *, frame):
            self.assertEqual([h['chunk']['chunk_id'] for h in candidates], [0,1,2,3,4,8])
            candidates[5]['role_detail'] = dict(reversed=False)
            candidates[5]['evidence_audit']['status'] = 'clues_present'

        with patch.object(role_detail, 'review', side_effect=mark):
            rows = S._role_preview(query, frame, first, fallback, dense)
        self.assertEqual(rows, [dict(chunk=dict(chunk_id=8), channels=['grounded']), *first[:4]])
        self.assertEqual((first, fallback, dense), original)

        def opposite(q, candidates, *, frame):
            candidates[5]['role_detail'] = dict(reversed=True)

        with patch.object(role_detail, 'review', side_effect=opposite):
            self.assertEqual(S._role_preview(query, frame, first, fallback, dense), first)

    def test_parallel_recall_keeps_sqlite_on_caller(self):
        from contextlib import nullcontext
        from threading import Event, get_ident
        from search import evidence_pipeline, semantic_bridge, semantic_candidates
        caller, started, planned = get_ident(), Event(), Event()

        def semantic(*args, **kwargs):
            self.assertNotEqual(get_ident(), caller)
            started.set()
            self.assertTrue(planned.wait(3))
            return dict(hits=[])

        def plan(*args, **kwargs):
            self.assertEqual(get_ident(), caller)
            self.assertTrue(started.wait(3))
            planned.set()
            return dict(search_queries=['甲乙丙'])

        with (patch.object(S, 'connect', side_effect=lambda: nullcontext(self.db)),
              patch.object(semantic_bridge.worker, 'query', side_effect=semantic) as request,
              patch.object(semantic_candidates, 'plan_query', side_effect=plan),
              patch.object(evidence_pipeline, 'evaluate', side_effect=semantic_bridge.SemanticUnavailable),
              patch('logging.getLogger')):
            result = S.run('未见此文', book='a', mode='evidence', parallel_recall=True, preload_reranker=True)
            request.assert_called_once_with('未见此文', book='a', top_k=60, _punctuated=True, _preload=True)
            self.assertTrue(result['hits'])
            self.assertTrue(result['evidence_unavailable'])
            self.assertIn('semantic_wait_ms', result['timings'])
            S.run('未见此文', book='uncollected', mode='evidence', parallel_recall=True)
            self.assertEqual(request.call_count, 1)

    def test_preload_only_for_evidence_and_keep_sources_on_rerank_failure(self):
        from contextlib import nullcontext
        from search import evidence_pipeline, semantic_bridge
        with (patch.object(S, 'connect', side_effect=lambda: nullcontext(self.db)),
              patch.object(semantic_bridge.worker, 'query', return_value=dict(hits=[])) as query,
              patch.object(evidence_pipeline, 'evaluate', side_effect=semantic_bridge.SemanticUnavailable),
              patch('logging.getLogger')):
            baseline = S.run('甲乙', mode='hybrid', preload_reranker=True)
            self.assertFalse(query.call_args.kwargs['_preload'])
            failed = S.run('甲乙', mode='evidence', preload_reranker=True)
            self.assertTrue(query.call_args.kwargs['_preload'])
            self.assertTrue(failed['evidence_unavailable'])
            self.assertNotIn('evidence_pipeline', failed)
            self.assertTrue(failed['hits'])
            self.assertEqual(failed['hits'], baseline['hits'])
            self.assertNotIn('evidence_audit', failed['hits'][0])

    def test_raw_fallback_not_silently_used(self):
        with patch.object(S,'status',return_value=dict(ready=False,reason='stale')):
            with self.assertRaises(FileNotFoundError):
                with S.connect():pass

    def test_relation_is_explicit_and_fallback_keeps_expanded_results(self):
        from contextlib import nullcontext
        from search import semantic_candidates, semantic_bridge, punctuated_relevance
        raw=S.lexical(self.db,'甲乙丙')['hits']
        with patch.object(S,'connect',side_effect=lambda: nullcontext(self.db)), \
             patch.object(semantic_candidates,'plan_query',return_value=dict(search_queries=['甲乙丙'])), \
             patch.object(semantic_bridge.worker,'query',return_value=dict(hits=[dict(chunk=raw[0]['chunk'],semantic_score=.7)])) as worker, \
             patch('logging.getLogger'):
            base=S.run('甲乙丙的相关记载',mode='expanded')
            result=S.run('甲乙丙的相关记载',mode='relation')
            self.assertEqual(worker.call_count,2)  # One embedding query per request, including fallback.
            self.assertEqual(result['hits'],base['hits'])
            self.assertEqual(result['relation_experiment']['selection'],'baseline_fallback')
            self.assertNotIn('ranked',result)
            with patch.object(punctuated_relevance,'evaluate',side_effect=AssertionError('experiment must not run')):
                for mode in ('keyword','semantic','hybrid','expanded'):
                    self.assertNotIn('relation_experiment',S.run('甲乙丙',mode=mode))
            count=worker.call_count
            missing=S.run('甲乙丙',book='missing',mode='relation')
            self.assertFalse(missing['book_available']);self.assertEqual(missing['hits'],[])
            self.assertEqual(worker.call_count,count)
            with self.assertRaises(ValueError):S.run('甲乙丙',mode='relation',page=2)

    def test_relation_route_keeps_book_scope_and_exact_source(self):
        from contextlib import nullcontext
        from search import semantic_candidates, semantic_bridge
        with patch.object(S,'connect',side_effect=lambda: nullcontext(self.db)), \
             patch.object(semantic_candidates,'plan_query',return_value=dict(search_queries=['甲乙丙'])), \
             patch.object(semantic_bridge.worker,'query',return_value=dict(hits=[])), \
             patch('logging.getLogger'):
            result=S.run('甲乙丙迁往东都',book='a',mode='relation')
            self.assertEqual(result['relation_experiment']['selection'],'relation_clues')
            self.assertFalse(result['relation_experiment']['relation_verified'])
            for hit in result['hits']:
                self.assertEqual(hit['chunk']['book_id'],'a')
                self.assertIn(hit['chunk'],self.chunks)
            self.assertEqual(result['model_generation_calls'],0)
            self.assertEqual(S.run('甲乙丙迁往东都',book='b',mode='relation')['hits'],[])

    def test_grounding_cache_is_request_local_and_timings_are_reported(self):
        from contextlib import nullcontext
        from search import semantic_candidates, semantic_bridge
        calls = []
        def lexical(conn, query, book=None, *args, **kwargs):
            calls.append((query,book,kwargs.get('exists_only',False)))
            return dict(hits=[],total=0,book_available=True)
        def plan(cur, query, book, *, literal_exists):
            self.assertFalse(literal_exists('甲乙'))
            self.assertFalse(literal_exists('甲乙'))
            return dict(search_queries=['甲乙 卒'])
        with patch.object(S,'connect',side_effect=lambda: nullcontext(self.db)), \
             patch.object(S,'lexical',side_effect=lexical), \
             patch.object(semantic_candidates,'plan_query',side_effect=plan), \
             patch.object(semantic_bridge.worker,'query',return_value=dict(hits=[])), \
             patch('logging.getLogger'):
            for book in ('a','b','a'):
                result=S.run('甲乙何时卒',book,mode='expanded')
                self.assertEqual(set(result['timings']),
                    {'literal_ms','planning_ms','expanded_lexical_ms','semantic_ms','fusion_ms'})
                self.assertTrue(all(ms>=0 for ms in result['timings'].values()))
                self.assertEqual(result['model_generation_calls'],0)
        self.assertEqual([c for c in calls if c[2]],
                         [('甲乙','a',True),('甲乙','b',True),('甲乙','a',True)])


if __name__=='__main__':unittest.main()
