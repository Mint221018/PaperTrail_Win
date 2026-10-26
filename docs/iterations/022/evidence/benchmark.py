"""可复现的隔离延迟夹具：无真实网络/HDFS，不作为全量吞吐量结论。

从项目根运行：PYTHONPATH=src .venv/bin/python docs/iterations/022/evidence/benchmark.py
输出JSON至stdout；所有临时SQLite、缓存与模拟论文由TemporaryDirectory清理。
"""
import json
import statistics
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / 'tests'))
from test_speed_022 import SpeedTests, response_for
from papertrail import reference_queue as refs, enrichment_store as repo
from papertrail.store import connect
from papertrail.enrichment_worker import EnrichmentWorker

LATENCY = 0.25


def reference_trial(parallelism):
    fixture = SpeedTests()
    fixture.setUp()
    try:
        fixture.seed(200)
        lock = threading.Lock()
        active = peak = requests = 0

        class Client:
            def get(self, url):
                nonlocal active, peak, requests
                with lock:
                    requests += 1
                    active += 1
                    peak = max(peak, active)
                try:
                    time.sleep(LATENCY)
                    return response_for(url)
                finally:
                    with lock:
                        active -= 1

        client = Client()
        start = time.perf_counter()
        for _ in range(4):
            refs.run_batch(fixture.path, fixture.job(), client, parallelism=parallelism)
            if fixture.progress()['pending'] == 0:
                break
        elapsed = time.perf_counter() - start
        progress = fixture.progress()
        fixture.assert_unleased()
        assert progress['resolved'] == 200 and requests == 2
        return dict(seconds=round(elapsed, 4), requests=requests, resolved=200, peak=peak)
    finally:
        fixture.tearDown()


def download_trial(slots):
    fixture = SpeedTests()
    fixture.setUp()
    worker = None
    try:
        with connect(fixture.path) as db:
            repo.control(db, fixture.jid, 'pause')
            jid = repo.enqueue(db, fixture.actor, ['published'],
                               paper_ids=[str(n)*64 for n in range(1,5)])['id']
        lock = threading.Lock()
        active = peak = 0
        seen = set()

        class Operations:
            def run(self, stage, pid, work, retry=False):
                nonlocal active, peak
                with lock:
                    assert stage == 'published' and pid not in seen
                    seen.add(pid)
                    active += 1
                    peak = max(peak, active)
                try:
                    time.sleep(LATENCY)
                    return {'state':'complete', 'reason':'simulated latency only'}
                finally:
                    with lock:
                        active -= 1

        worker = EnrichmentWorker(fixture.path, Operations(),
                                  lambda *a: {'path':'fixture://archive'}, download_slots=slots)
        start = time.perf_counter()
        deadline = start + 8
        while time.perf_counter() < deadline:
            worker.dispatch()
            with connect(fixture.path) as db:
                completed = db.execute("select count(*) from enrichment_items where job_id=? and state='complete'", (jid,)).fetchone()[0]
            if completed == 4:
                break
            time.sleep(0.005)
        elapsed = time.perf_counter() - start
        assert completed == 4 and len(seen) == 4 and peak == slots
        return dict(seconds=round(elapsed,4), completed=completed, unique_papers=len(seen), peak=peak)
    finally:
        if worker:
            worker.stop_event.set()
            worker.executor.shutdown()
        fixture.tearDown()


def compare(fn):
    serial = [fn(1) for _ in range(3)]
    parallel = [fn(2) for _ in range(3)]
    a = statistics.median(r['seconds'] for r in serial)
    b = statistics.median(r['seconds'] for r in parallel)
    return {'serial':serial, 'parallel':parallel,
            'serial_median_seconds':a, 'parallel_median_seconds':b,
            'elapsed_reduction_percent':round(100*(a-b)/a,1)}


if __name__ == '__main__':
    print(json.dumps({'method':'isolated SQLite and controlled 0.25-second fake HTTP/operation latency; no live source requests',
                      'limitations':'Does not measure source rate limits, PDF parsing, database scale or HDFS/Spark throughput.',
                      'download_four_distinct_papers':compare(download_trial),
                      'reference_two_batches_200_targets':compare(reference_trial)}, ensure_ascii=False, indent=2))
