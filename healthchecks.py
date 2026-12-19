import logging
from contextlib import contextmanager
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen


logger = logging.getLogger(__name__)


def read_ping_url(job_name, url_file, *, url=None):
    if url is None and url_file is None:
        return None
    try:
        if url is None:
            url = Path(url_file).read_text()
        url = url.strip().rstrip("/")
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or not parts.path
            or parts.username is not None
            or parts.query
            or parts.fragment
        ):
            raise ValueError
        return url
    except (OSError, ValueError):
        logger.warning("%s: could not read a valid HTTPS Healthchecks ping URL", job_name)
        return None


def ping(job_name, url, event):
    if url is None:
        return
    endpoint = url if event == "success" else f"{url}/{event}"
    try:
        with urlopen(endpoint, timeout=5) as response:
            if response.read(128).strip() != b"OK":
                logger.warning("%s: Healthchecks did not accept the %s signal", job_name, event)
    except (OSError, ValueError, HTTPException):
        logger.warning("%s: could not send the Healthchecks %s signal", job_name, event)


@contextmanager
def monitor(job_name, url_file, *, url=None):
    url = read_ping_url(job_name, url_file, url=url)
    ping(job_name, url, "start")
    try:
        yield
    except Exception:
        ping(job_name, url, "fail")
        raise
    else:
        ping(job_name, url, "success")
