from __future__ import annotations

import os
import signal
import threading
import time
import uuid

from .db import Store
from .reports import reconcile
from .paper_management import cleanup_purged_files
from .task_history import cleanup_history_files
from .documents.queue import dispatch
from .reading_queue import dispatch as dispatch_reading


def main():
    from .pipeline import run
    store = Store()
    reconcile(store)
    cleanup_purged_files(store)
    cleanup_history_files(store)
    owner = f'{os.getpid()}_{uuid.uuid4().hex[:10]}'
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    next_cleanup = time.monotonic() + 10
    print('Research worker ready (no scheduled jobs)', flush=True)
    while not stop.is_set():
        dispatch(store)
        dispatch_reading(store)
        job = store.claim(owner)
        if job is None:
            if time.monotonic() >= next_cleanup:
                cleanup_purged_files(store)
                cleanup_history_files(store)
                next_cleanup = time.monotonic() + 10
            stop.wait(0.7)
            continue
        done = threading.Event()

        def heartbeat():
            while not done.wait(8):
                if not store.heartbeat(job['id'], owner):
                    return

        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        try:
            run(store, job, owner)
        finally:
            done.set()
            thread.join(timeout=1)
    store.engine.dispose()


if __name__ == '__main__':
    main()
