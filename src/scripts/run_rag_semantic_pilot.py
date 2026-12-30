"""One-shot run of six frozen questions. Never load answers or holdout inputs."""
import json
import sqlite3
from contextlib import closing

from scripts.pipeline import config
from scripts.verify_rag_semantic36 import LOCK, PRIVATE, read_locked
from search import local_rag, punctuated, punctuated_search
from search.attested_places import ATTESTED_PLACES
from search.local_evidence_reader import LocalReader
from search.polity_evidence import Sources
from search.semantic_bridge import worker

OUT = PRIVATE / "pilot-first"


def save(name, data):
    with (OUT / (name + ".json")).open("x", encoding="utf8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def main():
    manifest = json.loads(LOCK.read_text(encoding="utf8"))
    cases = read_locked("pilot.questions.json", manifest)
    # All six end with a question mark, sufficient for unifiedSearchStrategy.
    if len(cases) != 6 or not all(c["question"].endswith(("？", "?")) for c in cases):
        raise ValueError("Check the frontend route before running")
    OUT.mkdir()
    save("run", dict(questions_sha256=manifest["pilot.questions.json"],
                     route="evidence", model="qwen3-4b", timeout=120))
    pending = []
    with punctuated.connect() as lib:
        sources = Sources(None, lib, {})
        try:
            with closing(sqlite3.connect(config.DB_PATH.as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                for case in cases:
                    key, question = case["id"], case["question"]
                    result = punctuated_search.run(question, mode="evidence", cur=db.cursor(),
                                                    place_attestations=ATTESTED_PLACES)
                    save(key + "-search", result)
                    packet = local_rag.evidence_packet(result, sources)
                    save(key + "-packet", packet)
                    print(key, result["elapsed_ms"], len(packet["evidence"]), flush=True)
                    if packet["evidence"]:
                        pending.append((key, question, packet))
        finally:
            worker.close()
        if not pending:
            return
        with LocalReader(model="qwen3-4b", timeout=120, log_dir=OUT) as reader:
            save("startup", dict(startup_ms=reader.startup_ms))
            for key, question, packet in pending:
                try:
                    raw = local_rag.read(reader, question, packet)
                    save(key + "-raw", raw)
                    answer = local_rag.resolve_answer(raw["output"], question, packet, sources)
                    save(key + "-answer", answer)
                    print(key, raw.get("elapsed_ms"), flush=True)
                except (OSError, ValueError, RuntimeError, KeyError) as exc:
                    save(key + "-error", dict(error=str(exc)))
                    print(key, type(exc).__name__, str(exc)[:150], flush=True)


if __name__ == "__main__":
    main()
