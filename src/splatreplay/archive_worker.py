"""One lazy daemon worker for disk-only archive operations."""
from concurrent.futures import Future
import queue
import threading


class ArchiveWorker:
    def __init__(self):
        self.jobs = queue.Queue()
        self.thread = None
        self.closed = False

    def submit(self, function, *args, **kwargs):
        if self.closed:
            raise RuntimeError("存储工作线程已关闭")
        future = Future()
        self.jobs.put((future, function, args, kwargs))
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, name="replay-archive", daemon=True)
            self.thread.start()
        return future

    def _run(self):
        while True:
            task = self.jobs.get()
            if task is None:
                return
            future, function, args, kwargs = task
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(function(*args, **kwargs))
            except Exception as exc:
                future.set_exception(exc)

    def close(self, timeout=2.):
        if not self.closed:
            self.closed = True
            self.jobs.put(None)
        if self.thread is not None:
            self.thread.join(timeout)
        return self.thread is None or not self.thread.is_alive()
