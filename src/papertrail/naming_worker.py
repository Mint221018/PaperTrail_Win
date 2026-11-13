"""独立轻量命名队列：全局一个执行槽，网络调用不占SQLite锁或Spark执行槽。"""

import json
import threading
import time
from .store import connect, write_retry
from .naming_service import configuration
from .naming_provider import DeepSeekClient, ProviderFailure
from .naming_prompts import (
    validate, estimated_tokens, MAX_ATTEMPTS, MAX_ESTIMATED_TASK_TOKENS,
)
from .naming_repository import NamingRepository


class NamingWorker:
    """输入已冻结；源限流异步等待，最多3次，不因为刷新网页重复付费。"""

    def __init__(self, database, stop_event=None, client=None):
        self.database = database
        self.stop_event = stop_event or threading.Event()
        self.client = client or DeepSeekClient()
        self.thread = None

    def claim(self, db):
        from .data_lifecycle import blocked

        if blocked(db):
            return None
        return NamingRepository(db).claim(time.time())

    def step(self):
        """返回本轮是否取到任务；异常信息只记录固定安全消息。"""
        task = write_retry(self.database, self.claim)
        if task is None:
            return False
        raw, usage, result = None, {}, None
        state, error, next_run = "ready", "", 0
        try:
            frozen = json.loads(task["input"])
            with connect(self.database) as db:
                config = configuration(db, self.database, secret=True)
            # 按UTF-8字节数加消息开销估算上界，避免将中文一字误算为一个Token。
            # 这是本地保守预算，不冒充来源精确分词或费用报价。
            estimate = estimated_tokens(frozen["messages"], frozen["max_tokens"])
            if estimate * task["attempt"] > MAX_ESTIMATED_TASK_TOKENS:
                raise ValueError("已达到单任务估算Token上限，请检查材料后重新生成")
            response = self.client.complete(
                config["key"], task["model"], frozen["messages"], frozen["max_tokens"]
            )
            raw, usage = response["content"], response["usage"]
            if response["finish_reason"] != "stop":
                raise ValueError("模型输出未正常完成，可能达到长度上限；原名称不变")
            result = validate(raw, frozen["material"]["papers"])
        except ProviderFailure as failure:
            error = str(failure)
            state = "waiting" if failure.retryable and task["attempt"] < MAX_ATTEMPTS else "failed"
            next_run = (
                time.time() + max(failure.retry_after, 10 * task["attempt"])
                if state == "waiting"
                else 0
            )
        except ValueError as failure:
            error, state = str(failure), "failed"
        except Exception:
            # 不把第三方异常repr及请求对象写入日志，避免凭据泄露。
            error, state = "本地命名处理异常，请检查环境后重新生成", "failed"

        write_retry(
            self.database,
            lambda db: NamingRepository(db).finish(
                task, state, result, raw, error, next_run, usage, time.time()
            ),
        )
        return True

    def start(self):
        """随Web服务启动；空队列只轮询索引，服务关闭后停止领取新任务。"""

        def run():
            while not self.stop_event.is_set():
                try:
                    worked = self.step()
                except Exception:
                    worked = False
                self.stop_event.wait(0.5 if worked else 2)

        self.thread = threading.Thread(
            target=run, name="papertrail-naming", daemon=True
        )
        self.thread.start()
