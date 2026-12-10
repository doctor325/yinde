"""Recover one bounded gap between existing citations for offline comparison."""
from collections import defaultdict
from itertools import pairwise

from search.evidence_context import IDENTITY, quotes_balanced
from search.local_rag import MAX_SOURCE_CHARS, reader_href


def bridge_packet(packet, sources, *, max_gap=360):
    """Append original text from the closest compatible pair of evidence spans."""
    evidence = packet['evidence']
    budget = min(max_gap, MAX_SOURCE_CHARS - sum(len(item['quote']) for item in evidence))
    groups = defaultdict(list)
    for item in evidence:
        if item['layer'] != 'body' or len(item['ranges']) != 1 or item.get('excerpt'):
            continue
        sources.check(item)
        block, start, end = item['ranges'][0]
        key = tuple(item[k] for k in IDENTITY) + (item['heading'], block)
        groups[key].append((start, end, item))

    gaps = []
    for key, spans in groups.items():
        spans.sort(key=lambda span: span[:2])
        for (_, end, left), (start, _, right) in pairwise(spans):
            if 0 < start - end <= budget:
                gaps.append((start - end, min(left['ranks'] + right['ranks']),
                             key[-1], end, start, left, right))
    gaps.sort(key=lambda gap: gap[:2])
    for _, _, block, start, end, left, right in gaps:
        _, blocks = sources.page(left['page_id'])
        quote = blocks[block]['text'][start:end]
        if not quote.strip() or not quotes_balanced(quote):
            continue
        unit = {k: left[k] for k in (*IDENTITY, 'title', 'source_url', 'heading', 'edition')}
        unit.update(ranges=[[block, start, end]], quote=quote, layer='body',
                    id=f'E{len(evidence) + 1}', ranks=sorted(set(left['ranks'] + right['ranks'])),
                    context_between=[left['id'], right['id']])
        sources.check(unit)
        unit['href'] = reader_href(unit)
        return dict(packet, evidence=[*evidence, unit])
    return packet
