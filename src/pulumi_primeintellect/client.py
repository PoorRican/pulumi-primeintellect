from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, Optional, Tuple, Union
from urllib.parse import urljoin

import pulumi
import requests


class PrimeIntellectApiError(RuntimeError):
    pass


def is_not_found_error(error: PrimeIntellectApiError) -> bool:
    """Check if the API error indicates a 404 Not Found response."""
    msg = str(error)
    return "(404)" in msg or " 404 " in msg or msg.endswith("404")


@dataclass(frozen=True)
class HttpResponse:
    status_code: int
    json: Any
    text: str


class PrimeIntellectClient:
    def __init__(self, *, api_key: str, base_url: str) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/") + "/"

    @property
    def base_url(self) -> str:
        return self._base_url

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        timeout: Union[float, Tuple[float, float]] = (10.0, 60.0),
        ok_statuses: Iterable[int] = (200, 201, 202, 204),
    ) -> HttpResponse:
        url = urljoin(self._base_url, path.lstrip("/"))
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        try:
            r = requests.request(
                method=method.upper(),
                url=url,
                headers=headers,
                params=params,
                json=json_body,
                timeout=timeout,
            )
        except requests.RequestException as e:
            raise PrimeIntellectApiError(f"Request failed: {method} {url}: {e}") from e

        text = r.text or ""
        data: Any
        if text:
            try:
                data = r.json()
            except Exception:
                data = None
        else:
            data = None

        if r.status_code not in set(ok_statuses):
            # Keep errors readable in Pulumi output while still useful.
            detail = None
            if isinstance(data, dict):
                detail = data.get("message") or data.get("detail") or data
            elif data is not None:
                detail = data
            else:
                detail = text.strip()[:500] if text else None

            raise PrimeIntellectApiError(
                f"Prime Intellect API error ({r.status_code}) for {method} {url}: {detail}"
            )

        return HttpResponse(status_code=r.status_code, json=data, text=text)

    def wait_for(
        self,
        *,
        description: str,
        poll: Callable[[], Any],
        is_done: Callable[[Any], bool],
        timeout_seconds: int,
        poll_interval_seconds: int,
        jitter_seconds: float = 0.0,
    ) -> Any:
        '''
        Poll until is_done(result) is True, or timeout.
        '''
        start = time.time()
        last = None
        while True:
            last = poll()
            if is_done(last):
                return last

            elapsed = time.time() - start
            if elapsed > timeout_seconds:
                raise PrimeIntellectApiError(
                    f"Timed out after {timeout_seconds}s waiting for {description}. Last response: {last}"
                )

            sleep_s = float(poll_interval_seconds)
            if jitter_seconds:
                sleep_s = max(0.0, sleep_s + random.uniform(-jitter_seconds, jitter_seconds))
            pulumi.log.debug(f"Waiting for {description}... (sleep {sleep_s:.1f}s)")
            time.sleep(sleep_s)
