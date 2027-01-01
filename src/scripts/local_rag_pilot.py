"""Run the local cited-interpretation prototype from a question or search snapshot."""
import argparse
from contextlib import closing
import hashlib
from html import escape
import json
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from scripts.dispatch_display import STYLE, findings
from search import local_rag, punctuated
from search.local_evidence_reader import ROOT, LocalReader
from search.polity_evidence import Sources


def render(report):
    evidence = report['packet']['evidence']
    body = ['<!doctype html><html lang="zh-Hans"><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            '<title>引得 · 本地史料释读</title>',
            f'<style>{STYLE}</style><header>'
            '<a href="#reading">↑ 返回释读</a><b>引得 · 本地史料释读</b></header><main id="reading">']
    for row in report['results']:
        body.append(f"<section><h2>{escape(row['question'])}</h2>")
        if answer := row.get('answer'):
            review = row.get('review', {})
            audited = 'claim_status' in review
            if audited:
                body.append(findings(review, evidence))
                body.append('<details><summary>查看模型草稿与引用</summary>')
            elif 'verified_support' in answer:
                heading = {'answer': '史料作答', 'correction': '史料纠正问句',
                           'partial': '史料支持部分作答', 'insufficient': '关键证据缺失'}
                body.append(f"<p>{heading[answer['status']]}</p>")
            else:
                body.append('<p>模型释读草稿 · 引用位置已核对</p>')
            if answer['status'] == 'insufficient':
                body.append('<p>现有史料不足以作答。</p>')
            for claim in answer['claims']:
                citations = ' '.join(f'<a href="#{key}">[{key}]</a>' for key in claim['evidence_ids'])
                body.append(f"<p>{escape(claim['text'])} {citations}</p>")
            if audited:
                body.append('</details>')
            for rejected in answer.get('rejected_claims', ()):
                if missing_books := rejected.get('missing_books'):
                    titles = '、'.join(f'《{escape(name)}》' for name in missing_books)
                    body.append(f'<p>该项结论缺少符合问题范围的{titles}原文引用，未采纳。</p>')
                    continue
                reason = rejected.get('unsupported_quantities') or rejected.get('missing_chapters') or []
                note = f"（{escape('、'.join(map(str, reason)))}）" if reason else ''
                body.append(f"<p>已拒答：{escape(rejected['text'])}{note}</p>")
            for label, ref in answer.get('verified_support', {}).items():
                body.append(f'<p><a href="#{ref["id"]}">{escape(label)}</a> '
                            f'<q>{escape(ref.get("display_quote", ref["quote"]))}</q></p>')
            if missing := answer.get('missing_support'):
                body.append(f"<p>尚缺依据。{escape('、'.join(missing))}</p>")
            if 'verified_support' in answer and 'output' in row:
                body.append(f'<details><summary>模型原始作答与引用</summary><pre>'
                            f'{escape(json.dumps(row["output"], ensure_ascii=False, indent=2))}'
                            '</pre></details>')
        elif row.get('error'):
            body.append(f"<p>{escape(row['error'])}</p>")
        body.append('</section>')
    body.append('<h2>原文与出处</h2>')
    for ref in evidence:
        layer = '注文' if ref['layer'] == 'annotation' else '正文'
        title = escape(ref['title'])
        heading = escape(ref['heading'])
        source = escape(ref['source_url'], quote=True)
        edition = escape(ref['edition'])
        block, start, end = ref['ranges'][0]
        quote = ('……' if ref.get('truncated_before') else '') + ref.get('display_quote', ref['quote'])
        quote += '……' if ref.get('truncated_after') else ''
        note = ' · 节选' if ref.get('excerpt') else ''
        body.append(f'<article id="{ref["id"]}"><h3>{ref["id"]} · {title} · {layer}{note}</h3>'
                    f'<p>{heading} · {edition} · 修订 {ref["revision_id"]} · 原文块 {block} 字符 {start}–{end}</p>'
                    f'<blockquote>{escape(quote)}</blockquote>')
        related = [item for item in evidence if item is not ref and set(item.get('ranks', ())).intersection(ref.get('ranks', ()))]
        if related:
            links = ' '.join(f'<a href="#{item["id"]}">[{item["id"]}]</a>' for item in related)
            body.append(f'<p>同一搜索结果的附带材料 {links}</p>')
        if source.startswith('https://'):
            body.append(f'<p><a href="{source}">查看固定版本</a></p>')
        body.append('</article>')
    body.append('</main></html>')
    return '\n'.join(body)


def _live_search(question):
    from scripts.pipeline import config
    from search import punctuated_search
    from search.attested_places import ATTESTED_PLACES
    from search.semantic_bridge import worker

    try:
        with closing(sqlite3.connect(config.DB_PATH.as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            return punctuated_search.run(question, mode='evidence', cur=db.cursor(),
                                         place_attestations=ATTESTED_PLACES)
    finally:
        worker.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    entry = parser.add_mutually_exclusive_group(required=True)
    entry.add_argument('--saved-search', type=Path)
    entry.add_argument('--direct', action='store_true', help='先查已指定史书的本纪，证据不足则进行原文检索')
    parser.add_argument('--question', action='append')
    parser.add_argument('--run', action='store_true', help='加载本机 Qwen3-4B 生成释读')
    args = parser.parse_args()
    if args.direct:
        questions = args.question or []
        if len(questions) != 1 or not 1 <= len(questions[0].strip()) <= 300:
            parser.error('--direct 需要一个 1 至 300 字的 --question')
        report = dict(results=[])
    else:
        saved_path = args.saved_search.resolve()
        if not saved_path.is_relative_to(ROOT):
            parser.error('搜索快照必须位于项目内')
        snapshot = saved_path.read_bytes()
        saved = json.loads(snapshot)
        questions = args.question or [saved['query']]
        if any(not 1 <= len(question.strip()) <= 500 for question in questions):
            parser.error('问题须为1至500字')
        report = dict(saved_search=str(saved_path.relative_to(ROOT)),
                      saved_search_sha256=hashlib.sha256(snapshot).hexdigest(), results=[])
    out = ROOT / 'src/data/local-rag-pilot' / uuid4().hex[:12]
    if not out.resolve().is_relative_to(ROOT):
        parser.error('输出目录必须位于项目内')
    out.mkdir(parents=True)
    print(str(out), flush=True)
    with punctuated.connect() as library:
        sources = Sources(None, library, {})
        started = time.perf_counter()
        direct = local_rag.direct_order(questions[0], sources) if args.direct else None
        if direct is not None:
            packet, answer = direct
            report.update(answer_path='annals', results=[dict(
                question=questions[0], answer=answer, model_calls=0,
                elapsed_ms=round((time.perf_counter()-started)*1000, 2))])
        else:
            if args.direct:
                report['direct_check_ms'] = round((time.perf_counter()-started)*1000, 2)
                saved = _live_search(questions[0])
                snapshot = json.dumps(saved, ensure_ascii=False, indent=2).encode('utf8')
                saved_path = out/'search.json'
                saved_path.write_bytes(snapshot)
                report.update(answer_path='search', search_ms=saved['elapsed_ms'],
                              saved_search=str(saved_path.relative_to(ROOT)),
                              saved_search_sha256=hashlib.sha256(snapshot).hexdigest())
            packet = local_rag.evidence_packet(saved, sources)
            report.update(model='Qwen3-4B Q4_K_M', backend='CPU')
        report['packet'] = packet
        payload = json.dumps(packet, ensure_ascii=False, sort_keys=True).encode('utf8')
        report['packet_sha256'] = hashlib.sha256(payload).hexdigest()
        if direct is None and args.run and packet['evidence']:
            try:
                with LocalReader(model='qwen3-4b', timeout=120, log_dir=out) as reader:
                    report['startup_ms'] = reader.startup_ms
                    for question in questions:
                        row = dict(question=question)
                        report['results'].append(row)
                        started = time.perf_counter()
                        try:
                            row.update(local_rag.read(reader, question, packet))
                        except (OSError, ValueError, KeyError) as exc:
                            row.update(error=f'释读中断（{type(exc).__name__} · {exc}）',
                                       elapsed_ms=round((time.perf_counter()-started)*1000, 2))
                            break
                        try:
                            row['answer'] = local_rag.resolve_answer(row['output'], question, packet, sources)
                            from scripts.review_dispatch_pair import review
                            row['review'] = review(question, packet, row['answer'], saved['hits'], sources)
                        except (ValueError, KeyError) as exc:
                            row.pop('answer', None)
                            row['error'] = str(exc)
            except (RuntimeError, OSError, ValueError, KeyError) as exc:
                report['startup_error'] = f'{type(exc).__name__} · {exc}'
        elif direct is None and args.run:
            report['results'] = [dict(question=q, model_calls=0, elapsed_ms=0,
                                     answer=dict(status='insufficient', claims=[])) for q in questions]
    (out/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf8')
    (out/'report.html').write_text(render(report), encoding='utf8')
    return int(bool(report.get('startup_error')) or any('error' in row for row in report['results']))


if __name__ == '__main__':
    raise SystemExit(main())
