"""本轮可复核的小样本脚本；先source scripts/env.sh并配置PYTHONPATH=src:tests。输出至/private/tmp，结束清理隔离数据。"""
import json,uuid,tempfile,subprocess
from pathlib import Path
from pyspark.sql import SparkSession
from papertrail.citation_analysis import aggregate
from papertrail.runtime import hdfs_path,hdfs_executable
from papertrail.citation_repository import CitationRepository
from papertrail.store import connect
from test_citations_042 import CitationTests
fixture=CitationTests();fixture.setUp()
spark=None
remote=hdfs_path('diagnostics','citations-042-'+uuid.uuid4().hex)
report={'schema':'citation-spark-check-v1','scope':'4篇隔离合成论文，4条来源登记关系；只验证身份归一、去重、度数及真实HDFS往返'}
try:
 with connect(fixture.path) as db:
  db.execute('BEGIN');repo=CitationRepository(db);frozen=[]
  for raw in db.execute('SELECT * FROM paper_references ORDER BY source_paper_id,target_source_id'):
   target=repo.resolve(raw['target_source_id'],raw['target_paper_id'])
   frozen.append(dict(source_paper_id=raw['source_paper_id'],graph_target_key=target['id'],graph_target_kind=target['kind'],resolved_paper_id=target['paper_id']))
 spark=SparkSession.builder.appName('PaperTrail-042-Isolated-Citations').getOrCreate();spark.sparkContext.setLogLevel('WARN')
 frame=spark.createDataFrame(frozen,'source_paper_id string,graph_target_key string,graph_target_kind string,resolved_paper_id string')
 frame.write.mode('errorifexists').json(remote+'/input')
 edges,degrees=aggregate(spark.read.schema(frame.schema).json(remote+'/input'))
 edges.write.mode('errorifexists').parquet(remote+'/edges');degrees.write.mode('errorifexists').parquet(remote+'/degrees')
 checked=spark.read.parquet(remote+'/edges');metrics=spark.read.parquet(remote+'/degrees')
 assert checked.count()==3
 actual={row['node_id']:(row['out_degree'],row['in_degree']) for row in metrics.collect()} # 只收取4个合成节点，用于断言，不是运行时全量collect。
 assert actual['a']==(2,1),actual
 assert actual['b']==(0,1),actual
 assert actual['c']==(1,0),actual
 assert sorted(actual.values())==[(0,1),(0,1),(1,0),(2,1)]
 assert checked.filter("source_paper_id='a' AND canonical_target='b'").first()['source_evidence_count']==2
 report.update(input_rows=4,canonical_edges=3,degree_nodes=len(actual),degrees=[dict(node=key if not key.startswith('external:') else 'external_reference',out_degree=value[0],in_degree=value[1]) for key,value in actual.items()],verified=True)
finally:
 if spark:spark.stop()
 result=subprocess.run([hdfs_executable(),'dfs','-rm','-r','-f',remote],capture_output=True,text=True,timeout=60)
 assert result.returncode==0,'诊断HDFS目录清理失败'
 result=subprocess.run([hdfs_executable(),'dfs','-test','-e',remote],capture_output=True,timeout=30)
 assert result.returncode==1,'诊断HDFS目录仍存在'
 fixture.tearDown()
 report['cleanup']='HDFS随机诊断目录已删除并复查；临时SQLite及账号已清理'
Path('/private/tmp/pt042-spark-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2));print(json.dumps(report,ensure_ascii=False))
