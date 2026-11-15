"""年度口径、发布权限、缺项保护与导入一致性；仅使用隔离书目。"""
import copy
import json
import unittest
from papertrail.hotspot_statistics import summarize, validate_annual, coverage_review
from papertrail.hotspot_service import HotspotService
from papertrail.store import connect
import test_topics_039 as baseline


def fixture():
    report = dict(input_count=60, usable_count=60, topics=[dict(topic_no=0,member_count=32),dict(topic_no=1,member_count=28)],coverage_review=dict(confirmed=True,note="已核对两年同一研究范围的全年收录"),annual=dict(schema="topic-annual-v1",years=[dict(year=2024,input_count=20,usable_count=20,abstract_count=10),dict(year=2025,input_count=40,usable_count=40,abstract_count=30)],groups=[dict(year=2024,topic_no=0,count=12),dict(year=2024,topic_no=1,count=8),dict(year=2025,topic_no=0,count=20),dict(year=2025,topic_no=1,count=20)]))
    return report,dict(selected_count=60,scope_total=60,year_counts={"2024":20,"2025":40}),dict(year_from=2024,year_to=2025,k=2)


class RuleTests(unittest.TestCase):
    def stats(self,r,m,p,**kwargs):
        return summarize(r,m,p,2025,2025,current_year=kwargs.pop('current_year',2026),quality=kwargs.pop('quality',{}))

    def test_share_change_is_percentage_points_not_raw_count_growth(self):
        r,m,p=fixture();out=self.stats(r,m,p)
        self.assertTrue(out['comparison_allowed'])
        self.assertAlmostEqual(out['items'][0]['delta_pp'],-10)
        self.assertEqual(out['usable_count'],40)
        self.assertEqual(out['scope_count'],40);self.assertTrue(out['selection_complete'])

    def test_double_total_and_topic_is_not_growth(self):
        r,m,p=fixture();r['annual']['groups'][2]['count']=24;r['annual']['groups'][3]['count']=16
        r['topics'][0]['member_count']=36;r['topics'][1]['member_count']=24
        self.assertEqual(self.stats(r,m,p)['items'][0]['delta_pp'],0)

    def test_missing_coverage_partial_sample_current_year_and_quality_warn(self):
        for change in ['review','partial','current','quality','no_scope']:
            r,m,p=fixture();options={}
            if change=='review':r['coverage_review']['confirmed']=False
            if change=='partial':m['year_counts']['2024']=40;m['scope_total']=80
            if change=='current':options['current_year']=2025
            if change=='quality':options['quality']={'requires_review':True}
            if change=='no_scope':m.pop('year_counts')
            out=self.stats(r,m,p,**options)
            self.assertTrue(out['comparison_allowed'],change)
            self.assertTrue(out['comparison_reasons'])
            self.assertTrue(out['comparison_limited']);self.assertTrue(all(i['delta_pp'] is not None for i in out['items']))

    def test_single_year_and_legacy_explain_absent_statistics(self):
        r,m,p=fixture();p['year_from']=2025
        r['input_count']=40;r['usable_count']=40;r['topics']=[dict(topic_no=i,member_count=20) for i in [0,1]]
        r['annual']['years']=r['annual']['years'][1:];r['annual']['groups']=r['annual']['groups'][2:]
        m.update(scope_total=40,selected_count=40,year_counts={'2025':40})
        self.assertFalse(self.stats(r,m,p)['comparison_allowed'])
        r.pop('annual');self.assertEqual(self.stats(r,m,p)['status'],'needs_regeneration')

    def test_empty_requested_window_and_out_of_scope(self):
        r,m,p=fixture();p['year_to']=2026
        out=summarize(r,m,p,2026,2026,current_year=2027,quality={})
        self.assertEqual(out['usable_count'],0);self.assertIsNone(out['items'][0]['share'])
        with self.assertRaises(ValueError):summarize(r,m,p,2020,2021,current_year=2026,quality={})

    def test_newly_observed_is_not_infinite_growth(self):
        r,m,p=fixture();r['annual']['groups']=r['annual']['groups'][1:]
        r['annual']['groups'][0]['count']=20;r['topics'][0]['member_count']=20;r['topics'][1]['member_count']=40
        out=self.stats(r,m,p)
        self.assertEqual(out['items'][0]['growth_status'],'newly_observed');self.assertEqual(out['items'][0]['delta_pp'],50)

    def test_malformed_years_counts_and_duplicate_groups_rejected(self):
        for case in ['bool','duplicate','count']:
            r,m,p=fixture()
            if case=='bool':r['annual']['years'][0]['year']=True
            elif case=='duplicate':r['annual']['groups'].append(r['annual']['groups'][0])
            else:r['annual']['groups'][0]['count']=999
            with self.assertRaises(ValueError):validate_annual(r,m,p)

    def test_coverage_review_requires_explicit_boolean_and_explanation(self):
        self.assertFalse(coverage_review(None)['confirmed'])
        for item in [{'confirmed':'yes'},{'confirmed':True,'note':'已看'}]:
            with self.assertRaises(ValueError):coverage_review(item)


class PublicationTests(unittest.TestCase):
    setUp=baseline.TopicTests.setUp
    tearDown=baseline.TopicTests.tearDown
    token=baseline.TopicTests.token
    service=baseline.TopicTests.service
    generate=baseline.TopicTests.generate
    detail=baseline.TopicTests.detail
    ready=baseline.TopicTests.ready
    publish=baseline.TopicTests.publish

    def fake_runner(self,job):
        folder=baseline.TopicTests.fake_runner(self,job)
        report=json.loads((folder/'result.json').read_text())
        report['annual']=dict(schema='topic-annual-v1',years=[dict(year=2025,input_count=30,usable_count=30,abstract_count=20)],groups=[dict(year=2025,topic_no=n,count=15) for n in [0,1]])
        (folder/'result.json').write_text(json.dumps(report));return folder

    def test_published_only_default_year_and_withdraw(self):
        made=self.ready()
        with connect(self.path) as db:
            with self.assertRaises(Exception):HotspotService(db).statistics(dict(series=made['series_id']))
        self.publish(made,coverage_review=dict(confirmed=True,note='已人工核对当前全年收录范围与口径'))
        with connect(self.path) as db:
            value=HotspotService(db).statistics(dict(series=made['series_id']))
            self.assertEqual(value['year_from'],2025);self.assertEqual(value['usable_count'],30)
            self.assertEqual(value['items'][0]['count'],15);self.assertFalse(value['comparison_allowed'])
            self.assertEqual(value["timeline"][0]["population"], 30)
            self.assertEqual(value["timeline"][0]["topic_counts"], {0: 15, 1: 15})
        self.publish(made,action='withdraw')
        with connect(self.path) as db:
            with self.assertRaises(Exception):HotspotService(db).statistics(dict(series=made['series_id']))

    def test_bad_coverage_does_not_partially_publish(self):
        made=self.ready()
        with self.assertRaises(ValueError):self.publish(made,coverage_review={'confirmed':True,'note':'已看'})
        self.assertEqual(self.detail(made['id'])['job']['state'],'ready')
        self.assertFalse(self.detail(made['id'])['series']['published_job'])

    def test_same_request_cannot_change_coverage_statement(self):
        made=self.ready();d=self.detail(made['id'])
        value=dict(id=made['id'],expected_revision=d['series']['revision'],request_token=self.token(),coverage_review=dict(confirmed=True,note='已经核对同一来源全年收录的相同范围'))
        self.service('publish',value)
        value['coverage_review']['note']='换成另一份覆盖说明，不能复用原来的请求'
        with self.assertRaises(Exception):self.service('publish',value)

    def test_actual_http_and_publication_access(self):
        from http.server import ThreadingHTTPServer
        from papertrail.server import make_handler
        import threading
        from urllib.request import urlopen
        from urllib.error import HTTPError
        made=self.ready();self.publish(made)
        server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(self.path))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        url=f"http://127.0.0.1:{server.server_port}/api/system-hotspots?series={made['series_id']}"
        try:
            with urlopen(url) as response:self.assertEqual(json.load(response)['usable_count'],30)
            with self.assertRaises(HTTPError) as e:urlopen(url+'&year_from=2020')
            self.assertEqual(e.exception.code,400)
            self.publish(made,action='withdraw')
            with self.assertRaises(HTTPError) as e:urlopen(url)
            self.assertEqual(e.exception.code,404)
        finally:server.shutdown();server.server_close();thread.join()

    def test_annual_totals_cannot_swap_frozen_member_years(self):
        from papertrail.topic_worker import TopicWorker
        with connect(self.path) as db:
            db.execute("UPDATE papers SET year=2024 WHERE paper_id<'p015'")
        made=self.generate(year_from=2024,year_to=2025)
        def swapped(job):
            folder=baseline.TopicTests.fake_runner(self,job)
            report=json.loads((folder/'result.json').read_text())
            report['annual']=dict(schema='topic-annual-v1',years=[dict(year=y,input_count=15,usable_count=15,abstract_count=10) for y in [2024,2025]],groups=[dict(year=2025,topic_no=0,count=15),dict(year=2024,topic_no=1,count=15)])
            (folder/'result.json').write_text(json.dumps(report));return folder
        worker=TopicWorker(self.path,runner=swapped);worker.step();worker.step()
        self.assertEqual(self.detail(made['id'])['job']['state'],'failed')
        self.assertIn('年度汇总与冻结论文成员不符',self.detail(made['id'])['job']['error'])
        with connect(self.path) as db:self.assertEqual(db.execute('SELECT count(*) FROM analysis_members').fetchone()[0],0)
