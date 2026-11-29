"""Network binding options (overridden by --local for self-tests)."""
BIND_HOST = "0.0.0.0"
ADVERTISE = True
PORT = 7000  # RTSP control port; falls back to a random free port if busy


def run_in_thread(loop, fn, *args):
    """Await fn(*args) running in a plain thread.

    Used instead of loop.run_in_executor(None, ...): on Python 3.15 asyncio's default executor
    can fail to start ("TypeError: 'lazy_import' object is not callable"), which broke the mDNS
    announcement. This needs nothing but `threading`.
    """
    import threading

    fut = loop.create_future()

    def deliver(setter, value):
        if not fut.done():
            setter(value)

    def work():
        try:
            result = fn(*args)
        except BaseException as e:  # delivered to the awaiting coroutine
            loop.call_soon_threadsafe(deliver, fut.set_exception, e)
        else:
            loop.call_soon_threadsafe(deliver, fut.set_result, result)

    threading.Thread(target=work, name="airplay-worker", daemon=True).start()
    return fut


def use_safe_default_executor(loop):
    """Give the loop a thread pool imported from its defining module, for libraries (python-zeroconf,
    getaddrinfo) that call run_in_executor(None, ...). Quietly does nothing if that is not possible."""
    try:
        from concurrent.futures.thread import ThreadPoolExecutor

        loop.set_default_executor(ThreadPoolExecutor(max_workers=8, thread_name_prefix="asyncio"))
    except Exception:
        pass
