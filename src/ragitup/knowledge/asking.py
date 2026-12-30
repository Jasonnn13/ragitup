"""Asks a model about many parts of a file, a few at the same time."""

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from itertools import batched

from ragitup.providers.client import ProviderError

AT_ONCE = 4
# How many seconds to wait after a temporary problem. Free models allow few requests per minute.
RETRY_DELAYS = (5, 20, 60)
# After this many groups in a row without a single useful reply, the others would fail too.
MAX_FAILED_GROUPS = 2


def ask_each[Part, Reply](
    missing: dict[str, Part],
    ask: Callable[[Part], Reply | ProviderError],
    save: Callable[[str, Reply], bool],
    show: Callable[[int], None],
) -> str:
    """Ask about each part, and save each reply at once. Return the last problem.

    Save returns False when the file was deleted. Show is told how many parts are done.
    """
    problem = ""
    failed_groups = done = 0
    with ThreadPoolExecutor(AT_ONCE) as pool:
        for group in batched(missing.items(), AT_ONCE):
            waiting = dict(group)
            for delay in (*RETRY_DELAYS, None):
                temporary = False
                for key, result in zip(list(waiting), pool.map(ask, waiting.values()), strict=True):
                    if isinstance(result, ProviderError):
                        problem, temporary = str(result), temporary or result.temporary
                        continue
                    if not save(key, result):
                        return problem  # The file was deleted, so stop spending money on it.
                    del waiting[key]
                if not waiting or not temporary or delay is None:
                    break
                time.sleep(delay)
            failed_groups = failed_groups + 1 if len(waiting) == len(group) else 0
            if failed_groups and (temporary or failed_groups == MAX_FAILED_GROUPS):
                break
            done += len(group)
            show(done)
    return problem
