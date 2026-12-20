"""Propagate an explicit access refusal across the isolated BaoStock workers."""

import time

from .base import ProviderError

DENIED_EXIT = 77
DENIED_ERROR = "BAOSTOCK_ACCESS_DENIED"
COOLDOWN_SECONDS = 30 * 60
_retry_at = 0.0


def login(sdk):
    # Never relay the SDK's account information or diagnostic output to the parent.
    result = sdk.login()
    if result.error_code == "10001011":
        raise SystemExit(DENIED_EXIT)
    if result.error_code != "0":
        raise RuntimeError("Historical source login failed")


def cooling_down():
    return time.monotonic() < _retry_at


def restore_cooldown(denied_at, now):
    """Carry only the unexpired part of a recorded refusal across an application restart."""
    global _retry_at
    if denied_at is None:
        return
    remaining = COOLDOWN_SECONDS - max(0, (now - denied_at).total_seconds())
    if remaining > 0:
        _retry_at = max(_retry_at, time.monotonic() + remaining)


def check_access(returncode=None):
    """Share a bounded process-local cooldown across minute, daily, action and status queries."""
    global _retry_at
    if returncode == DENIED_EXIT:
        _retry_at = time.monotonic() + COOLDOWN_SECONDS
    if returncode == DENIED_EXIT or (returncode is None and cooling_down()):
        raise ProviderError(DENIED_ERROR, "BaoStock 拒绝登录（10001011），暂停请求 30 分钟", False)
