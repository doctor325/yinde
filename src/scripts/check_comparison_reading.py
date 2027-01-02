"""Small comparison replay. Requires the saved desktop inputs, never invokes Qwen."""
import json
import subprocess
from pathlib import Path

from desktop.readings import comparison_plan, compare_reading, checked_comparison
from search import punctuated
from search.polity_evidence import Sources

ROOT = Path(__file__).resolve().parents[1]


def run():
    folder = ROOT / 'data/local-rag-pilot/competition-six-4c4128c/accounts'
    question = json.loads((folder/'search.json').read_bytes())['found']['query']
    packet = json.loads((folder/'result.json').read_bytes())
    with punctuated.connect() as db:
        sources = Sources(None, db, {})
        plan = comparison_plan(question, packet, sources)
        assert comparison_plan('《晋书》里荀崧派谁向周访求救？', packet, sources) is None
        for side in ('left', 'right'):
            keys = {x['id'] for x in plan[side]['options'].values()}
            reduced = dict(evidence=[e for e in packet['evidence'] if e['id'] not in keys])
            missing = comparison_plan(question, reduced, sources)
            refused, elapsed = compare_reading(None, question, missing)
            assert elapsed == 0 and refused['status'] == 'insufficient'
        def select(side, phrase):
            return next(k for k,r in plan[side]['options'].items() if phrase in r['quote'])
        valid = dict(left=select('left','屯大澤鄉'), right=select('right','行至鄿大澤鄉'),
                     common='两句均有「大澤鄉」。', difference='前句写「屯大澤鄉」，后句写「鄿大澤鄉」。',
                     limits='不应显示未经核实的结论')
        good = checked_comparison(valid, plan)
        assert len(good['claims']) == 2
        assert not checked_comparison(dict(valid,right=valid['left']),plan)['claims']
        wrong = dict(valid,right=select('right','勝、廣皆為屯長'))
        bad = checked_comparison(wrong, plan)
        assert not bad['claims']
        assert not checked_comparison(dict(wrong,common='两书均提到大雨。',difference='《汉书》未提及大泽乡。'),plan)['claims']
        for ref in good['comparison']['passages']:
            src = next(e for e in packet['evidence'] if e['id']==ref['id'])
            sources.check(dict(src, ranges=[ref['focus']],quote=ref['quote']))
        script = """
const fs=require('fs'), assert=require('node:assert/strict');
const s=fs.readFileSync('frontend/punctuated_search.js','utf8');
const render=new Function('qs','esc',s.slice(s.indexOf('function punctuatedHitLink('),s.indexOf('function punctuatedDissuasionEvidence('))+
  s.slice(s.indexOf('function desktopReadingHtml('),s.indexOf('function startDesktopReading('))+';return desktopReadingHtml')(o=>new URLSearchParams(o).toString(),String);
const {evidence,answers}=JSON.parse(fs.readFileSync(0,'utf8'));
const [good,bad,missing]=answers.map(answer=>render({evidence,answer},'#/search'));
assert(good.includes('鄿大澤鄉') && (good.match(/href=/g)||[]).length===6);
assert(!good.includes('不应显示') && bad.includes('未通过引文核对') && missing.includes('暂不比较'));
"""
        subprocess.run(['node','-e',script],cwd=ROOT,check=True,
                       input=json.dumps(dict(evidence=packet['evidence'], answers=[good,bad,refused])).encode())
        print('Comparison citation and card controls passed')


if __name__ == '__main__':
    run()
