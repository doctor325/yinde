"""Verify packaged backend bytecode against the current repository sources."""
import argparse,hashlib,json,sys,types
from pathlib import Path

def normalized(code):
 return code.replace(co_filename='<source>',co_consts=tuple(normalized(c) if isinstance(c,types.CodeType) else c for c in code.co_consts))

def main():
 parser=argparse.ArgumentParser();parser.add_argument('executable',type=Path);parser.add_argument('--receipt',type=Path,required=True);a=parser.parse_args()
 root=Path(__file__).resolve().parents[2]
 exe=a.executable.resolve();receipt=a.receipt.resolve()
 if not exe.is_relative_to(root) or not receipt.is_relative_to(root):raise ValueError('Path outside repository')
 sys.path.insert(0,str(root/'src/data/desktop/deps'))
 from PyInstaller.archive.readers import CArchiveReader
 archive=CArchiveReader(str(exe)).open_embedded_archive('PYZ.pyz')
 names=['search.evidence_pipeline','search.role_detail','search.strike_budget','search.punctuated_roles','search.punctuated_relevance',
        'search.activity_context','search.biography_lookup','search.receipt_evidence',
        'search.reward_recall','search.punctuated_search','search.parallel_person',
        'search.person_references','search.patient_references','search.biography_office',
        'search.event_links','search.relative_time','search.block_page_cache','search.result_block',
        'search.office_events','search.departure_speech','search.causal_evidence',
        'search.advocacy_recall','search.event_attachment','search.event_recall',
        'search.execution_recall','search.colloquial_advocacy','search.speech_turns',
        'search.polity_evidence','search.attested_places','api.main','desktop.runtime','desktop.main',
        'desktop.readings','search.local_evidence_reader','search.local_rag','search.source_catalog',
        'scripts.biography_context_probe','scripts.review_dispatch_pair','scripts.dispatch_diagnosis',
        'scripts.dispatch_role_events','scripts.dispatch_supplement']
 rows=[]
 for name in names:
  source=root/'src'/Path(*name.split('.')).with_suffix('.py')
  code=archive.extract(name) if name in archive.toc else None
  match=code is not None and normalized(code)==normalized(compile(source.read_bytes(),str(source),'exec'))
  rows.append(dict(module=name,source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),embedded_code_matches=match))
 with exe.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
 catalog=Path('search/polity_sources.json')
 packaged=exe.parent/'_internal'/catalog
 catalog_match=packaged.is_file() and packaged.read_bytes()==(root/'src'/catalog).read_bytes()
 result=dict(executable_sha256=digest,modules=rows,polity_sources_match=catalog_match)
 receipt.write_text(json.dumps(result,indent=2),encoding='utf8')
 if not catalog_match or not all(r['embedded_code_matches'] for r in rows):raise RuntimeError('Packaged backend differs from source')
 print('Verified',len(rows),'embedded modules and the polity sources catalog')
if __name__=='__main__':main()
