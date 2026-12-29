"""Optional pre-scoring filter. No final scores, labels or gold enter selection."""
import sqlite3
import time

from search import role_detail


GENERAL = frozenset(('semantic', 'lexical', 'relation', 'grounded'))


def filter_hits(query, hits):
    started = time.perf_counter()

    def finish(reason, selected, protected=()):
        return selected, dict(reason=reason, before=len(hits), after=len(selected),
                              role_ids=sorted(protected),
                              selection_ms=round((time.perf_counter() - started) * 1000, 2))

    if len(hits) <= 20:
        return finish('small_pool', hits)
    frame = role_detail.parse(query)
    if not frame or frame['kind'] != 'strike':
        return finish('other_question', hits)
    # A malformed rank list must not cause a candidate to be discarded.
    if any(not h.get('channel_ranks') or any(type(n) is not int or n < 1
           for n in h['channel_ranks'].values()) for h in hits):
        return finish('invalid_ranks', hits)

    probes = [dict(chunk=h['chunk'], evidence_audit={}) for h in hits]
    try:
        role_detail.review(query, probes, frame=frame)
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
        return finish('review_unavailable', hits)
    # Preserve contrary evidence as well as supportive evidence.
    roles = {h['chunk']['chunk_id'] for h in probes if h.get('role_detail')}
    if not roles:
        return finish('no_role_evidence', hits)
    keep = roles.copy()
    rest = []
    for h in hits:
        cid = h['chunk']['chunk_id']
        ranks = h['channel_ranks']
        if not GENERAL.issuperset(ranks) or min(ranks.values()) <= 10:
            keep.add(cid)
        elif cid not in roles:
            rest.append((cid, sum(1 / (60 + rank) for rank in ranks.values())))
    budget = max(20, (3 * len(hits) + 3) // 4)
    # Stable ties use the original admission order. Restore that order before scoring.
    rest.sort(key=lambda row: -row[1])
    keep.update(cid for cid, _ in rest[:max(0, budget - len(keep))])
    selected = [h for h in hits if h['chunk']['chunk_id'] in keep]
    return finish('reduced' if len(selected) < len(hits) else 'all_protected', selected, roles)
