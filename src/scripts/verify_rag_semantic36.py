"""Check the private semantic benchmark against local punctuated editions only."""
import hashlib
import json
from collections import Counter
from pathlib import Path

from search import punctuated

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / "data/local-rag-pilot/semantic36"
LOCK = ROOT / "tests/rag_semantic36/manifest.json"
AXES = ("identity", "action", "time_place", "reason", "office", "comparison")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read_locked(name, manifest):
    raw = (PRIVATE / name).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == manifest[name], f"changed: {name}")
    return json.loads(raw)


def verify_source(db, ref, key):
    row = db.execute("SELECT * FROM chapters WHERE page_id=?", (ref["page_id"],)).fetchone()
    require(row is not None, key)
    for field in ("book_id", "revision_id", "title", "source_url", "source_sha256"):
        require(ref[field] and row[field] == ref[field], f"{key}: {field}")
    blocks = json.loads(row["blocks_json"])
    i, start, end = ref["block"], ref["start"], ref["end"]
    require(0 <= i < len(blocks) and blocks[i]["kind"] == "body", key)
    text = blocks[i]["text"]
    require(0 <= start < end <= len(text), key)
    digest = hashlib.sha256(text[start:end].encode()).hexdigest()
    require(digest == ref["quote_sha256"], f"{key}: quote")


def main():
    manifest = json.loads(LOCK.read_text(encoding="utf-8"))
    ids, questions, topics, blocks = set(), set(), set(), set()
    counts = Counter()
    with punctuated.connect() as db:
        for split, size in (("pilot", 6), ("holdout", 30)):
            items = read_locked(f"{split}.questions.json", manifest)
            gold = read_locked(f"{split}.gold.json", manifest)
            require(len(items) == len(gold) == size, split)
            kinds, axes = Counter(), Counter()
            for item in items:
                require(set(item) == {"id", "question"}, split)
                key, question = item["id"], item["question"].strip()
                record = gold[key]
                topic = record["topic"]
                require(key not in ids and question and question not in questions, key)
                require(topic and topic not in topics and record["criterion"] and record["trap"], key)
                ids.add(key)
                questions.add(question)
                topics.add(topic)
                axis, kind = record["axis"], record["kind"]
                counts[axis, kind] += 1
                kinds[kind] += 1
                axes[axis] += 1
                refs = record["sources"]
                expected = 2 if axis == "comparison" else 1
                require(len(refs) == len({r["book_id"] for r in refs}) == expected, key)
                for ref in refs:
                    block = (ref["page_id"], ref["block"])
                    require(block not in blocks, key)
                    blocks.add(block)
                    verify_source(db, ref, key)
            require(axes == {a: size // 6 for a in AXES}, split)
            if split == "pilot":
                require(kinds == {"answer": 4, "correction": 1, "insufficient": 1}, split)
    require(counts == {(a, k): n for a in AXES for k, n in
                       (("answer", 4), ("correction", 1), ("insufficient", 1))}, "distribution")
    print(f"pilot=6 holdout=30 distinct_sources={len(blocks)} integrity OK (no inference)")


if __name__ == "__main__":
    main()
