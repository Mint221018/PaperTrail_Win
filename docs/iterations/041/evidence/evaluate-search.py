"""本轮可复核的小样本脚本；先source scripts/env.sh并配置PYTHONPATH=src:tests。输出至/private/tmp，结束清理隔离数据。"""
import json,tempfile,time,statistics,hashlib
from pathlib import Path
from papertrail.store import connect
from papertrail.search import PaperSearchService
from papertrail import auth,admin_store,search_index
from papertrail.text import clean_abstract
source=Path('data/research/023/sample-300/papers.jsonl')
rows=[json.loads(line) for line in source.read_text().splitlines()]
queries=['retrieval augmented generation','graph neural','language model','question answering','zero shot','reinforcement learning','privacy','information retrieval','text generation','efficient training','BLOOM','"open domain"']
report={'schema':'search-comparison-v1','input_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'papers':len(rows),'scope':'原有300篇协作样本的隔离副本；作者字段在此样本缺失，未评价作者检索','quality_evaluation':'未提供独立人工相关性判断，排名留供核对，不计算Precision或nDCG，不宣称质量胜出','queries':[]}
service=PaperSearchService()
with tempfile.TemporaryDirectory(prefix='pt041-真实样本 中文 ') as folder:
 path=Path(folder)/'evaluation.db'
 with connect(path) as db:
  auth.initialize(db);admin_store.initialize(db)
  rejected=0
  for row in rows:
   cleaned=clean_abstract(row.get('abstract'),row.get('title'))
   rejected+=int(bool(row.get('abstract')) and not bool(cleaned))
   db.execute('INSERT INTO papers(paper_id,title,year,doi,authors,venue,abstract,topic,source_record_id) VALUES(?,?,?,?,?,?,?,?,?)',(row['paper_id'],row['title'],row.get('year'),row.get('doi'),'[]',row.get('venue'),cleaned,row.get('topic'),row['source_record_id']))
 report['excluded_abstracts']=rejected
 for query in queries:
  entry={'q':query}
  with connect(path) as db:
   values=[]
   for _ in range(8):
    start=time.perf_counter();result=service.search(db,{'q':query,'limit':10},include_facets=False);values.append((time.perf_counter()-start)*1000)
   entry['baseline']={'total':result['total'],'median_ms':statistics.median(values),'p95_ms':sorted(values)[-1],'top':[{'id':p['paper_id'],'title':p['title']} for p in result['items']]}
  report['queries'].append(entry)
 while True:
  with connect(path) as db:
   db.execute('BEGIN IMMEDIATE');search_index.advance(db,100)
   if search_index.status(db)['ready']:break
 for entry in report['queries']:
  with connect(path) as db:
   values=[]
   for _ in range(8):
    start=time.perf_counter();result=service.search(db,{'q':entry['q'],'limit':10},include_facets=False);values.append((time.perf_counter()-start)*1000)
   assert result['engine']=='fts5_bm25'
   entry['fts5_bm25']={'total':result['total'],'median_ms':statistics.median(values),'p95_ms':sorted(values)[-1],'top':[{'id':p['paper_id'],'title':p['title']} for p in result['items']]}
  entry['same_candidate_set_not_asserted']='FTS按词/短语匹配，LIKE按子串匹配，不能把候选差异直接当作错误或提升'
 with connect(path) as db:
  db.execute("INSERT INTO search_fts(search_fts) VALUES('integrity-check')")
  assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
report['cleanup']='隔离数据库由TemporaryDirectory删除，未访问生产数据库'
Path('/private/tmp/pt041-search-evaluation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
print(json.dumps({'papers':report['papers'],'excluded_abstracts':report['excluded_abstracts'],'queries':len(queries),'baseline_median_ms':statistics.median(q['baseline']['median_ms'] for q in report['queries']),'fts_median_ms':statistics.median(q['fts5_bm25']['median_ms'] for q in report['queries']),'cleanup':report['cleanup']},ensure_ascii=False))
