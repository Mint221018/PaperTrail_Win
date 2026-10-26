import json,sqlite3,time,os
from pathlib import Path
from papertrail import admin_service,admin_history,enrichment_store
p=Path('data/app/papertrail.db')
c=sqlite3.connect('file:data/app/papertrail.db?mode=ro',uri=True);c.row_factory=sqlite3.Row
c.execute('PRAGMA query_only=ON')
results=[]
def timed(label,fn,budget=4):
    start=time.perf_counter();deadline=start+budget
    c.set_progress_handler(lambda:int(time.perf_counter()>deadline),10000)
    try:
        value=fn();result={'label':label,'seconds':round(time.perf_counter()-start,4),'status':'ok'}
        if isinstance(value,(int,float)):result['value']=value
        results.append(result)
    except Exception as error:
        results.append({'label':label,'seconds':round(time.perf_counter()-start,4),'status':'timeout' if str(error)=='interrupted' else type(error).__name__})
    finally:c.set_progress_handler(None,0)
    return results[-1]
def scalar(sql):return c.execute(sql).fetchone()[0]
counts={}
for table in ['papers','paper_publications','paper_references','bibliographic_records','enrichment_items','enrichment_jobs','sync_pages','sync_publish_batches']:
    timed('count_'+table,lambda table=table:counts.update({table:scalar('select count(*) from '+table)}))
q="""SELECT count(*) FROM papers p WHERE NOT EXISTS
(SELECT 1 FROM enrichment_items i WHERE i.paper_id=p.paper_id AND i.stage='arxiv' AND i.state!='pending')
AND NOT EXISTS(SELECT 1 FROM paper_assets a WHERE a.paper_id=p.paper_id)"""
plan=[dict(r) for r in c.execute('EXPLAIN QUERY PLAN '+q)]
indexes=[dict(r) for r in c.execute("select name,sql from sqlite_master where type='index' and tbl_name='enrichment_items'")]
timed('coverage_unattempted_arxiv_correlated',lambda:scalar(q))
timed('coverage_reference_title_join',lambda:scalar('SELECT count(*) FROM paper_references r JOIN bibliographic_records b ON b.source_id=r.target_source_id WHERE b.title IS NOT NULL'))
def publication_loop():
    n=0
    for r in c.execute('SELECT record_json FROM paper_publications'):
        json.loads(r[0]);n+=1
    return n
timed('publication_all_json_parse',publication_loop)
timed('history_active_first_five',lambda:admin_history.page(c,{'state':['active'],'limit':['5']}))
timed('enrichment_full_overview',lambda:enrichment_store.overview(c))
timed('admin_full_overview',lambda:admin_service.overview(c))
c.close()
report={'snapshot_unix':time.time(),'database_file_bytes':p.stat().st_size,'mode':'read-only; each profile bounded at 4 seconds using SQLite progress handler; no cache eviction or load generation','counts':counts,'measurements':results,'unattempted_query_plan':plan,'enrichment_items_indexes':indexes,'commit':'617c94b'}
Path('/private/tmp/pt029-profile.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
print(json.dumps({key:report[key] for key in ['database_file_bytes','counts','measurements','unattempted_query_plan']},ensure_ascii=False,indent=2))
