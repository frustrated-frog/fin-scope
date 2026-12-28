"""One owner for existing scheduled workers per local data directory, including during HTTP drain."""
import asyncio
from contextlib import asynccontextmanager
import fcntl
import logging

LOG = logging.getLogger(__name__)


class WorkerOwner:
    def __init__(self, directory, *, interval=1.0):
        self.path = directory / "market-background.worker.lock"
        self.role = "INACTIVE"
        self.interval = interval

    @staticmethod
    def _claim(handle):
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    @asynccontextmanager
    async def _own(self, handle, start):
        self.role = "STARTING"
        try:
            async with start():
                self.role = "ACTIVE"
                try:
                    yield
                finally:
                    self.role = "DRAINING"
        finally:
            # Never unlink the file: other processes can already be waiting on this inode.
            fcntl.flock(handle, fcntl.LOCK_UN)

    async def _take_over(self, handle, start, stop):
        try:
            while not stop.is_set():
                if self._claim(handle):
                    async with self._own(handle, start):
                        await stop.wait()
                    return
                try:
                    await asyncio.wait_for(stop.wait(), self.interval)
                except TimeoutError:
                    pass
        except Exception as error:
            if stop.is_set():
                raise
            # This process is already serving HTTP. A failed handover must be observable.
            self.role = "FAILED"
            LOG.error("行情后台任务接管失败，当前进程未启动定时任务，原因 %s", type(error).__name__)

    @asynccontextmanager
    async def manage(self, start):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as handle:
            try:
                if self._claim(handle):
                    async with self._own(handle, start):
                        yield
                    return
                self.role = "STANDBY"
                stop = asyncio.Event()
                task = asyncio.create_task(self._take_over(handle, start, stop))
                try:
                    yield
                finally:
                    stop.set()
                    await task
            finally:
                self.role = "INACTIVE"


class WorkerTasks:
    """Wait for every cooperating task before releasing ownership, even if one shutdown fails."""

    def __init__(self):
        self.stop = asyncio.Event()
        self.tasks = []
        self.interruptible = set()

    def start(self, work, *, cancel=False):
        task = asyncio.create_task(work)
        self.tasks.append(task)
        if cancel:
            self.interruptible.add(task)

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        self.stop.set()
        for task in self.interruptible:
            task.cancel()
        results = await asyncio.gather(*self.tasks, return_exceptions=True)
        if exc_type is None:
            for task, result in zip(self.tasks, results, strict=True):
                if isinstance(result, BaseException) and task not in self.interruptible:
                    raise result
