import collections,json,sqlite3,time
from pathlib import Path
c=sqlite3.connect('file:data/app/papertrail.db?mode=ro',uri=True)
c.row_factory=sqlite3.Row
c.execute('begin')
papers={r['paper_id']:bool(r['present']) for r in c.execute("select paper_id,(abstract is not null and length(trim(abstract))>0) as present from papers")}
latest={}
for r in c.execute("""select paper_id,source_id,last_seen,content_hash,
json_extract(payload,'$.abstract_status') as status,
json_extract(payload,'$.abstract_reason') as reason,
json_extract(payload,'$.abstract_rule_version') as rule
from paper_observations where source='openalex'"""):
    key=(r['last_seen'],r['content_hash'])
    if r['paper_id'] not in latest or key>latest[r['paper_id']][0]:
        latest[r['paper_id']]=(key,dict(r))
breakdown=collections.Counter();latest_status=collections.Counter();ruled=collections.Counter()
for pid,present in papers.items():
    row=latest.get(pid)
    if not row:
        category='no_openalex_observation'
    else:
        row=row[1]
        latest_status[(row['status'] or 'legacy_no_status')+'|'+(row['reason'] or 'none')]+=1
        if row['rule']:ruled[row['rule']]+=1
        if row['status']=='missing':
            category='source_missing' if row['reason']=='missing' else 'placeholder' if row['reason']=='placeholder' else 'other_missing'
        elif row['status']=='rejected':category='quality_rejected_'+(row['reason'] or 'unknown')
        elif row['status'] in ('provided','recovered'):category='latest_has_abstract'
        else:category='legacy_without_quality_reason'
    if not present:breakdown[category]+=1
total=len(papers);present=sum(papers.values())
result={'snapshot_unix':time.time(),'papers':total,'stored_nonempty_abstract':present,'stored_nonempty_rate':present/total,'stored_missing_abstract':total-present,'missing_latest_openalex_reason':dict(breakdown),'all_latest_openalex_status':dict(latest_status),'rule_coverage':dict(ruled),'method':'latest OpenAlex observation per current paper, ordered last_seen then content_hash; legacy not inferred missing'}
c.rollback();c.close()
Path('/private/tmp/pt028-abstract-audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
print(json.dumps(result,ensure_ascii=False,indent=2))
