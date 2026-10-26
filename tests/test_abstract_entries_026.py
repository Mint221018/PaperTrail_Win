"""正式采集不依赖ACL：小型缓存夹具覆盖入口，所有运行产物仅在临时目录。"""

import hashlib
import json
import os
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from papertrail.adapters.openalex import normalize

STAMP = '2026-10-25T00:00:00+00:00'
BOOK = 'First Author, Second Author. Proceedings of the 61st Annual Meeting of the Association for Computational Linguistics. 2023.'


def work():
    index = {}
    for position, token in enumerate(BOOK.split()):
        index.setdefault(token, []).append(position)
    return {
        'id': 'https://openalex.org/W1',
        'title': 'A useful language model research study',
        'publication_year': 2023,
        'publication_date': '2023-07-01',
        'doi': 'https://doi.org/10.18653/v1/2023.acl-long.1',
        'abstract_inverted_index': index,
        'primary_topic': {'subfield': {'id': 'https://openalex.org/subfields/1702'}},
        'locations': [{
            'source': {'id': 'https://openalex.org/S4306400194'},
            'landing_page_url': 'https://arxiv.org/abs/2301.00001',
        }],
    }


class AbstractEntryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='pt026-')
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {
            'PAPERTRAIL_PROJECT_ROOT': str(self.root), 'OPENALEX_API_KEY': '',
        })
        self.env.start()
        # 任何入口重新启用自动ACL请求都必须让测试失败，不能只检验最终摘要为空。
        self.resolver = patch('papertrail.abstracts.AbstractResolver', side_effect=AssertionError('正式流程不得启动ACL恢复器'))
        self.resolver.start()

    def tearDown(self):
        self.resolver.stop()
        self.env.stop()
        self.temp.cleanup()

    def assert_rejected(self, path):
        row = json.loads(path.read_text().splitlines()[0])
        self.assertIsNone(row['abstract'])
        self.assertEqual(row['abstract_original'], BOOK)
        self.assertEqual(row['abstract_reason'], 'bibliographic_text')
        self.assertEqual(row['abstract_status'], 'rejected')
        self.assertNotIn('abstract_recovery_reason', row)

    def test_cli_collector_persists_rejection_without_second_source(self):
        from papertrail.collect import collect
        with patch('papertrail.collect.request_page', return_value={'results': [work()], 'meta': {'count': 1}}), patch('papertrail.collect.time.sleep'):
            result = collect(self.root / 'cli', limit=1, cutoff='2026-10-25')
        self.assert_rejected(result / 'records.jsonl')

    def test_pilot_collector_uses_same_openalex_quality_boundary(self):
        from papertrail.ingest.pilot_collect import collect
        class Client:
            calls = 0
            def json(client, url):
                client.calls += 1
                return {'results': [work()]}
        client = Client()
        destination = self.root / 'pilot'
        collect({'groups': [{'id': 1702, 'name': '人工智能'}], 'start_date': '2023-01-01', 'per_group': 1, 'seed': 42}, destination, '2026-10-25', client)
        self.assertEqual(client.calls, 1)
        self.assert_rejected(destination / 'records.jsonl')

    def test_cached_doi_enrichment_does_not_add_acl_network_requests(self):
        from papertrail.ingest.enrichment import enrich_dois
        batch, output = self.root / 'batch', self.root / 'enriched'
        batch.mkdir()
        (batch / 'records.jsonl').write_text(json.dumps(normalize(work(), 'fixture', STAMP)) + '\n')
        cache = output / 'responses'
        cache.mkdir(parents=True)
        doi = work()['doi']
        (cache / (hashlib.sha256(doi.encode()).hexdigest() + '.json')).write_text(json.dumps({'status': 'matched', 'work': work(), 'collected_at': STAMP}))
        with patch('papertrail.ingest.enrichment.urlopen', side_effect=AssertionError('缓存命中不应联网')):
            report = enrich_dois(batch, output, per_year=1)
        self.assertEqual(report['cache_hits'], 1)
        self.assert_rejected(output / 'records.jsonl')

    def test_web_publisher_freezes_metadata_before_any_external_abstract_lookup(self):
        from papertrail import auth, admin_store
        from papertrail.admin_publish import publish_day
        from papertrail.store import connect
        database = self.root / 'isolated.db'
        with connect(database) as db:
            auth.initialize(db)
            admin_store.initialize(db)
        # 停在真实HDFS边界之前，直接核验网页发布冻结的原始记录，不碰正式集群。
        with patch('papertrail.ingest.pilot.exclusive_run', return_value=nullcontext()), patch('papertrail.ingest.pilot.annotate_catalog'), patch('papertrail.ingest.pilot.ensure_hdfs', side_effect=RuntimeError('isolated-stop-before-hdfs')):
            with self.assertRaisesRegex(RuntimeError, 'isolated-stop-before-hdfs'):
                publish_day(database, {'id': 1, 'group_id': 1702, 'day': '2023-07-01', 'created': 1}, [{'results': [work()]}])
        paths = list((self.root / 'data/ingest/openalex').glob('*/raw/records.jsonl'))
        self.assertEqual(len(paths), 1)
        self.assert_rejected(paths[0])
