"""Read-only corpus inventory. Counts are occurrences within each edition."""
from collections import Counter
from contextlib import closing
import argparse
import json
import sqlite3
import unicodedata

from scripts.pipeline import config
from search import punctuated, zh, variants

# Hypotheses only. Presence and frequency cannot establish identity.
PROBES = '衞卫 於于 淩凌 濬浚 竝并 旣既 爲为 羣群 峯峰 髙高 眞真 内內 兹茲 牀床 祕秘 逺远 甯宁 録录 𤣥玄 𫝊传 迴回 釡釜 産产 敎教 甞尝 遊游 彊强 冨富 户戶 毎每 黒黑 乗乘 兗兖 㑹会 鄕乡 叅参 廻回 學学 爾尔 鎭镇 黄黃 吴吳 吳呉 劉刘 齊齐'.split()


def inventory(rows):
    counts, books, n = Counter(), set(), 0
    for book, body in rows:
        books.add(book)
        n += 1
        counts.update(body)
    han = {c: v for c, v in counts.items() if 'CJK' in unicodedata.name(c, '')}
    folded = Counter()
    for c, v in han.items():
        folded[zh.to_simplified(c)] += v
    print(len(books), 'books', n, 'rows', len(han), 'Han forms', len(folded), 'after script conversion')
    return han, folded


def reverse_report(raw, pages):
    # A one-way mapping is a diagnostic, never permission to merge names.
    reverse = {}
    for c in sorted(set(raw) | set(pages)):
        simple = zh.to_simplified(c)
        if simple != c:
            reverse.setdefault(simple, []).append(c)
    gaps = {}
    for simple, forms in reverse.items():
        traditional = zh.to_traditional(simple)
        missing = [c for c in forms if c != traditional]
        if missing:
            gaps[simple] = dict(forms=forms, missing=missing, traditional=traditional,
                                uncovered=[c for c in missing if c not in variants.term_variants(simple)])
    counts = Counter()
    for simple, entry in gaps.items():
        forms = entry['uncovered']
        if not forms:
            continue
        if len(entry['forms']) > 1 or entry['traditional'] != simple:
            category = 'competing_forms'
        elif raw.get(simple) or pages.get(simple):
            category = 'both_spellings'
        else:
            category = 'source_form_only'
        entry.update(category=category, raw_occurrences=sum(raw.get(c, 0) for c in forms),
                     punctuated_occurrences=sum(pages.get(c, 0) for c in forms))
        counts[category] += 1
    print('uncovered by category', dict(counts))
    # Bidirectionally unmapped pairs cannot be inferred by inverting a table.
    manual = [c + g[0] for g in variants.GLYPH_GROUPS for c in g[1:]
              if c in raw or c in pages if zh.to_simplified(c) != g[0]]
    print('reverse gaps', len(gaps), 'multiple forms', sum(len(x['forms']) > 1 for x in gaps.values()),
          'still incomplete', sum(bool(x['uncovered']) for x in gaps.values()))
    return dict(categories=counts, reverse_gaps=gaps, reviewed_residuals=manual)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--reuse-inventory', action='store_true', help='复用上次扫描的原字频')
    path = config.DB_PATH.parent / 'lookup-inventory.json'
    if parser.parse_args().reuse_inventory:
        data = json.loads(path.read_text(encoding='utf8'))
        result = reverse_report(data['original'], data['punctuated'])
        path.with_name('lookup-reverse.json').write_text(
            json.dumps(result, ensure_ascii=False, indent=1), encoding='utf8')
        return
    with closing(sqlite3.connect(config.DB_PATH.as_uri() + '?mode=ro', uri=True)) as db:
        raw, a = inventory(db.execute("SELECT book_id,text_orig FROM passages WHERE kind='passage' AND text_orig IS NOT NULL"))
    with punctuated.connect() as db:
        pages, b = inventory((book, ''.join(block.get('text', '') for block in json.loads(data)))
                             for book, data in db.execute(
                                 "SELECT book_id,blocks_json FROM chapters WHERE status IN ('readable','partial_render','insufficient_punctuation')"))
    pairs = dict.fromkeys(PROBES)
    for c in sorted(set(raw) | set(pages)):
        target = unicodedata.normalize('NFC', c)
        if target != c and len(target) == 1:
            pairs[c + target] = None
    residual = []
    for pair in pairs:
        x, y = map(zh.to_simplified, pair)
        if x != y and a[x] + b[x] and a[y] + b[y]:
            residual.append((pair, x+y, a[x], a[y], b[x], b[y]))
    print('distinct after script conversion', len(residual))
    for row in sorted(residual, key=lambda r: -r[2]-r[4])[:40]:
        print(*row)
    path.with_name('lookup-reverse.json').write_text(
        json.dumps(reverse_report(raw, pages), ensure_ascii=False, indent=1), encoding='utf8')
    path.write_text(json.dumps(dict(original=raw, punctuated=pages, candidates=residual),
                               ensure_ascii=False, indent=1), encoding='utf8')


if __name__ == '__main__':
    main()
