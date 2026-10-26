import json,math,sqlite3,time
from pathlib import Path
from papertrail.admin_service import configuration
from papertrail.dashboard_statistics import StatisticsCache,collect_statistics
c=sqlite3.connect('file:data/app/papertrail.db?mode=ro',uri=True);c.row_factory=sqlite3.Row
c.execute('PRAGMA query_only=ON')
start=time.perf_counter();first=configuration(c,expanded=False);cold=time.perf_counter()-start
samples=[]
for _ in range(25):
    start=time.perf_counter();configuration(c,expanded=False);samples.append(time.perf_counter()-start)
q="""SELECT count(*) FROM papers p JOIN (
SELECT paper_id FROM enrichment_items WHERE stage='arxiv' AND state!='pending'
UNION SELECT paper_id FROM paper_assets) tried ON tried.paper_id=p.paper_id"""
start=time.perf_counter();attempted=c.execute(q).fetchone()[0];query_seconds=time.perf_counter()-start
plan=[dict(row) for row in c.execute('EXPLAIN QUERY PLAN '+q)]
build=[]
def loader(db):
    start=time.perf_counter();result=collect_statistics(db);build.append(time.perf_counter()-start);return result
cache=StatisticsCache(loader)
start=time.perf_counter();initial=cache.snapshot('data/app/papertrail.db');initial_latency=time.perf_counter()-start
end=time.monotonic()+24
while time.monotonic()<end:
    state=cache.snapshot('data/app/papertrail.db')
    if state['value'] is not None:break
    if state['error']:raise RuntimeError(state['error'])
    time.sleep(.05)
assert state['value'] is not None,'background statistics did not finish'
start=time.perf_counter();cache.snapshot('data/app/papertrail.db');warm_latency=time.perf_counter()-start
result={'snapshot_unix':time.time(),'mode':'read-only real-library function-level timings, 25 warm calls, not browser or load-test P95; no index applied to production',
'paper_count':first['paper_count'],'core_cold_seconds':cold,'core_warm_median_seconds':sorted(samples)[len(samples)//2],
'core_warm_p95_seconds':sorted(samples)[math.ceil(.95*len(samples))-1],
'core_samples_seconds':samples,'attempted_set_query_seconds':query_seconds,'attempted_count':attempted,'attempted_plan':plan,
'statistics_initial_response_seconds':initial_latency,'statistics_cold_value':initial['value'],
'statistics_build_seconds':build[0],'statistics_warm_response_seconds':warm_latency,
'coverage':state['value']['coverage'],'production_database_modified':False,'tasks_resumed':False}
c.close()
Path('/private/tmp/pt030-profile.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
print(json.dumps({k:v for k,v in result.items() if k not in ['core_samples_seconds','attempted_plan']},ensure_ascii=False,indent=2))
