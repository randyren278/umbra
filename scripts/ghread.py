"""gh for reads that the merge gate, contracts.py and ci_time.py make. A read that fails without a 4xx answer (a dropped
connection, a 5xx, a rate limit) is tried again, four tries in about 14 s; a 4xx (not found, forbidden, invalid)
fails at once. Writes never come here, since a retried write can happen twice (#62)."""
import re
import subprocess
import time

CLIENT_ERROR = re.compile(r'\(HTTP 4(?!29)\d\d\)')
TRIES = 4


def read(*args):
    """gh's CompletedProcess for the last try: the first that succeeds or gets a 4xx, else the fourth failure."""
    for attempt in range(TRIES):
        r = subprocess.run(['gh', *args], capture_output=True, text=True)
        if r.returncode == 0 or CLIENT_ERROR.search(r.stderr) or attempt == TRIES - 1:
            return r
        time.sleep(2 * 2 ** attempt)  # 2, 4, 8 s
