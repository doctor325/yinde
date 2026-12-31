"""Score offline context windows against the frozen Tang pair, after selection."""
import json

from scripts.audit_tang_pair import OUT, QUESTIONS, anchors
from scripts.biography_context_probe import supplement, intent
from search import local_rag, punctuated
from search.polity_evidence import Sources, covered


def compare(key, question, sources):
    saved = json.loads((OUT / f'{key}.json').read_bytes())
    if saved['query'] != question:
        raise ValueError('snapshot mismatch')
    base = local_rag.evidence_packet(saved, sources)['evidence']
    print(key, intent(question))
    rows = {}
    for mode in ['base', 'previous', 'event']:
        extras = [] if mode == 'base' else supplement(question, saved['hits'], sources, mode)
        selected = []
        remaining = local_rag.MAX_SOURCE_CHARS
        for item in extras + base:
            size = len(item['quote'])
            if size <= remaining:
                selected.append(sources.check(item))
                remaining -= size
        scores = {}
        for page, span in anchors(key, sources):
            parts = [r for item in selected if item['page_id'] == page for r in item['ranges']]
            scores[page] = covered(span, parts)
        print(mode, local_rag.MAX_SOURCE_CHARS - remaining, scores)
        for item in extras:
            print(item['title'], item['ranges'], item['quote'][:120])
        rows[mode] = dict(evidence=selected, scores=scores, extra_count=len(extras))
    return rows


if __name__ == '__main__':
    with punctuated.connect() as lib:
        sources = Sources(None, lib, {})
        results = {k: compare(k, q, sources) for k, q in QUESTIONS.items()}
        (OUT / 'context-review.json').write_text(json.dumps(results, ensure_ascii=False),
                                                 encoding='utf8')
