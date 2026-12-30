"""Optional pre-scoring filter. No final scores, labels or gold enter selection."""
import sqlite3
import time

from search import role_detail, zh


GENERAL = frozenset(('semantic', 'lexical', 'relation', 'grounded'))


def filter_hits(query, hits, *, event_plan=None):
    """The original strike switch never enables other role checks by itself."""
    started = time.perf_counter()

    def finish(reason, selected, protected=()):
        return selected, dict(reason=reason, before=len(hits), after=len(selected),
                              role_ids=sorted(protected),
                              selection_ms=round((time.perf_counter() - started) * 1000, 2))

    if len(hits) <= 20:
        return finish('small_pool', hits)
    frame = role_detail.parse(query)
    kind = frame['kind'] if frame else None
    if kind != 'strike':
        if event_plan is None:
            return finish('other_question', hits)
        if kind not in {'appointment', 'office', 'combat', 'advice'}:
            if (kind or {g['kind'] for g in event_plan.get('relation_groups', ())} != {'death'}
                    or event_plan.get('answer_slots') not in (['time'], ['reason'])
                    or event_plan.get('constraints') or event_plan.get('unsupported')):
                return finish('other_question', hits)
            kind = 'death'
    # A malformed rank list must not cause a candidate to be discarded.
    if any(not h.get('channel_ranks') or any(type(n) is not int or n < 1
           for n in h['channel_ranks'].values()) for h in hits):
        return finish('invalid_ranks', hits)

    probes = [dict(chunk=h['chunk'], evidence_audit={'status': 'insufficient'}) for h in hits]
    try:
        if kind == 'death':
            from search import biography_detail
            for hit, probe in zip(hits, probes):
                if hit.get('person_opening'):
                    probe['person_opening'] = hit['person_opening']
            biography_detail.review(probes, event_plan)
        else:
            role_detail.review(query, probes, frame=frame)
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
        return finish('review_unavailable', hits)
    # Preserve contrary evidence as well as supportive evidence.
    roles = {h['chunk']['chunk_id'] for h in probes if h.get('role_detail') or h.get('biography_detail')}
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
    # Rescue explicit context after selection. An extra name/place match must
    # neither displace another candidate nor count as verified role evidence.
    if event_plan is not None and kind in {'appointment', 'office', 'combat', 'advice'}:
        terms = {frame[k] for k in ('actor', 'patient', 'recipient', 'helper', 'place') if frame.get(k)}
        for hit in hits:
            chunk = hit['chunk']
            if chunk['chunk_id'] in keep:
                continue
            text = zh.to_simplified(chunk.get('heading', '') + '\n' + chunk.get('text_orig', ''))
            if any(term in text for term in terms):
                keep.add(chunk['chunk_id'])
    selected = [h for h in hits if h['chunk']['chunk_id'] in keep]
    return finish('reduced' if len(selected) < len(hits) else 'all_protected', selected, roles)
