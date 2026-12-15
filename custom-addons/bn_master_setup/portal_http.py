"""HTTP shared by the portal syncs (Welfare, Sadqa e Jariya, Medical Equipment).

- session(): one keep-alive connection pool per thread, so the pages and
  acknowledgements of a sync reuse one connection (one TLS handshake per host,
  not one per call).
- download_all(): pictures / documents fetched in parallel. The threads only
  do network work, never touch the database.
"""
import threading
from concurrent.futures import ThreadPoolExecutor

import requests

DOWNLOAD_WORKERS = 6

_local = threading.local()


def session():
    """This thread's requests.Session."""
    http = getattr(_local, 'session', None)
    if http is None:
        http = _local.session = requests.Session()
    return http


def _fetch(url, timeout):
    try:
        response = requests.get(url, timeout=timeout)
        response.raise_for_status()
        return response.content
    except Exception as error:  # returned, the caller decides what a failed download means
        return error


def download_all(urls, timeout=15):
    """{url: content bytes, or the exception when the download failed}"""
    urls = list(dict.fromkeys(url for url in urls if url))
    if len(urls) <= 1:
        return {url: _fetch(url, timeout) for url in urls}
    with ThreadPoolExecutor(max_workers=min(DOWNLOAD_WORKERS, len(urls))) as pool:
        return dict(zip(urls, pool.map(lambda url: _fetch(url, timeout), urls)))
