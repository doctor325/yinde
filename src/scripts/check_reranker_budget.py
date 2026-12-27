"""Offline pruning replay. Never send final ranks or labels to the selector."""
from collections import Counter
import json
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / 'data'
GENERAL = {'semantic', 'lexical', 'relation', 'grounded'}


def shortlist(rows, budget):
    """Protect specialized sources, then use reciprocal rank fusion."""
    def priority(row):
        _, ranks = row
        specialized = any(channel not in GENERAL for channel in ranks)
        return not specialized, -sum(1 / (60 + rank) for rank in ranks.values())

    # Stable ties follow admission order, not saved display order.
    chosen = {cid for cid, _ in sorted(rows, key=priority)[:budget]}
    return [cid for cid, _ in rows if cid in chosen]


def balanced(rows, budget):
    # Reserve half the budget for channel leaders before filling by fusion.
    leaders = sorted(rows, key=lambda row: min(row[1].values()))
    keep = {cid for cid, _ in leaders[:budget//2]}
    rest = [row for row in rows if row[0] not in keep]
    keep.update(shortlist(rest, budget - len(keep)))
    return [cid for cid, _ in rows if cid in keep]


def replay(path, extra_only=False):
    saved = json.loads(path.read_text(encoding='utf-8-sig'))
    result = saved.get('result', saved)
    ids = result['audited_candidate_ids']
    diagnostics = result['evidence_pipeline']['candidate_diagnostics']
    by_id = {d['chunk_id']: d for d in diagnostics}
    if (len(ids) != len(diagnostics) or len(ids) != len(by_id) or set(ids) != set(by_id)
            or sorted(d['final_rank'] for d in diagnostics) != list(range(1, len(ids)+1))):
        raise ValueError(f'Incomplete pool: {path}')
    rows = [(cid, by_id[cid]['channel_ranks']) for cid in ids]
    if any(not ranks or min(ranks.values()) < 1 for _, ranks in rows):
        raise ValueError(f'Invalid channel ranks: {path}')
    half = (len(ids)+1)//2
    policies = {'prefix50': ids[:half], 'fusion50': shortlist(rows, half),
                'fusion75': shortlist(rows, (3*len(ids)+3)//4)}
    if extra_only:
        policies = {}
    policies['balanced50'] = balanced(rows, half)
    top = sorted(ids, key=lambda cid: by_id[cid]['final_rank'])[:5]
    clues = {cid for cid in top if by_id[cid]['audit_status'] == 'clues_present'}
    quotes = set(result.get('matches', {}).get('quote', []))
    for policy, selected in policies.items():
        kept = set(selected)
        yield policy, Counter(pool=len(ids), selected=len(kept), first=int(top[0] in kept),
                              top=len(kept.intersection(top)), all5=int(kept.issuperset(top)),
                              clues=len(clues), kept_clues=len(clues & kept),
                              quote_cases=int(bool(quotes)), kept_quotes=int(bool(quotes & kept))), [
            cid for cid in top if cid not in kept]


def main(*, extra_only=False):
    people = DATA / 'person-check-20261225-224420'
    advice = DATA / 'polity-natural-blind6-839c743'
    groups = {'people': [people / f'{i}.json' for i in range(1, 5)],
              'advice': [advice / (name + '.json') for name in (
                  'wang-paraphrase', 'zhang-paraphrase', 'xin-migration',
                  'xin-reversed', 'wei-taishan', 'wei-other-event')]}
    groups['reward'] = [DATA / 'reward-role-holdout-986ef3d' / f'replay-{name}.json'
                        for name in ('forward', 'reverse', 'huiqu', 'song', 'song_reversed')]
    for group, paths in groups.items():
        totals = {}
        for path in paths:
            for policy, counts, missing in replay(path, extra_only=extra_only and group != 'reward'):
                totals.setdefault(policy, Counter()).update(counts)
                if policy == 'balanced50' and missing:
                    print(group, path.stem, 'dropped from top five', missing)
        for policy, counts in totals.items():
            print(group, policy, dict(counts))


if __name__ == '__main__':
    main()
