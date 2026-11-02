import json,os,tempfile,uuid,subprocess
from pathlib import Path
from unittest.mock import patch
from test_citations_042 import CitationTests
from papertrail.enrichment_archive import archive_job
from papertrail import enrichment_store
from papertrail.store import connect
from papertrail.runtime import hdfs_path,hdfs_executable
fixture=CitationTests();fixture.setUp()
remote=hdfs_path('diagnostics','archive-042-'+uuid.uuid4().hex)
report={}
try:
 with tempfile.TemporaryDirectory(prefix='pt042-归档 测试 ') as local:
  with patch.dict(os.environ,{'PAPERTRAIL_PROJECT_ROOT':local,'PAPERTRAIL_HDFS_ROOT':remote}):
   with connect(fixture.path) as db:
    job=enrichment_store.enqueue(db,fixture.user['id'],['references'],paper_ids=['a','c'])
    db.execute("UPDATE enrichment_items SET state='complete',reason='合成验收，未请求外部来源' WHERE job_id=?",(job['id'],))
   result=archive_job(fixture.path,job['id'])
   assert result['canonical_reference_edges']==3,result
   assert result['citation_degree_nodes']==4,result
   assert result['citation_identity_schema']=='citation-node-v1'
   report={k:v for k,v in result.items() if k!='path'}
   report['unicode_space_root_verified']=True
finally:
 fixture.tearDown()
 removed=subprocess.run([hdfs_executable(),'dfs','-rm','-r','-f',remote],capture_output=True,timeout=60)
 assert removed.returncode==0,'归档验收诊断区清理失败'
 assert subprocess.run([hdfs_executable(),'dfs','-test','-e',remote],capture_output=True,timeout=30).returncode==1
report['cleanup']='完整归档隔离数据库、账号、本地暂存、结果及HDFS诊断区均已清理'
Path('/private/tmp/pt042-archive-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2));print(json.dumps(report,ensure_ascii=False))
