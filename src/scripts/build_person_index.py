"""Build a local page locator without copying biography texts."""
from collections import defaultdict
import json
from search import person_index as people, punctuated


def main():
    keys = defaultdict(set)
    full_names = defaultdict(set)
    signature = people.signature()
    total = 0
    books = set()
    with punctuated.connect() as db:
        for row in db.execute(people.PAGES):
            for entry in people.openings(row, include_native=True):
                full_names[entry['name']].add(entry['page_id'])
                if not entry['courtesy']:
                    continue
                total += 1
                books.add(entry['book_id'])
                for key in (entry['name'], entry['courtesy']):
                    if len(key) >= 2:
                        keys[key].add(entry['page_id'])
    if signature != people.signature() or not total:
        raise RuntimeError('列传来源变化或没有有效传题')
    path = people.index_file()
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(dict(library=signature, full_names={k: sorted(v) for k,v in full_names.items()},
                                    keys={k: sorted(v) for k,v in keys.items()}),
                               ensure_ascii=False), encoding='utf8')
    temp.replace(path)
    print('full names', len(full_names), 'books', len(books), 'openings', total, 'keys', len(keys),
          'multi-page keys', sum(len(v)>1 for v in keys.values()))


if __name__ == '__main__':
    main()
