from __future__ import annotations

from typing import Any, Dict, Optional

import pulumi
from pulumi.dynamic import (
    CheckFailure,
    CheckResult,
    CreateResult,
    DiffResult,
    ReadResult,
    Resource,
    ResourceProvider,
    UpdateResult,
)

from .client import PrimeIntellectApiError, PrimeIntellectClient
from .config import default_api_key, default_base_url


class DiskProvider(ResourceProvider):
    def check(self, olds: Dict[str, Any], news: Dict[str, Any]) -> CheckResult:
        failures = []

        # Required
        for req in ["provider_type", "data_center_id", "size", "api_key", "base_url"]:
            if news.get(req) in (None, ""):
                failures.append(CheckFailure(req, f"Missing required property '{req}'"))

        size = news.get("size")
        if size is not None:
            try:
                size_int = int(size)
                if size_int <= 0:
                    failures.append(CheckFailure("size", "Disk size must be > 0"))
                else:
                    news["size"] = size_int
            except Exception:
                failures.append(CheckFailure("size", "Disk size must be an integer"))

        # Defaults
        news.setdefault("wait_for_active", True)
        news.setdefault("poll_interval_seconds", 10)
        news.setdefault("timeout_seconds", 1800)

        return CheckResult(news, failures)

    def diff(self, id: str, olds: Dict[str, Any], news: Dict[str, Any]) -> DiffResult:
        ignore = {"api_key", "base_url", "wait_for_active", "poll_interval_seconds", "timeout_seconds"}
        changes = False
        replaces = []

        for k, new_v in news.items():
            if k in ignore:
                continue
            old_v = olds.get(k)
            if old_v != new_v:
                changes = True
                # Only name is patchable; everything else should replace.
                if k != "name":
                    replaces.append(k)

        # If something was removed (present before but absent now), consider it a change too.
        for k in olds.keys():
            if k in ignore:
                continue
            if k not in news:
                changes = True
                if k != "name":
                    replaces.append(k)

        return DiffResult(changes=changes, replaces=replaces)

    def create(self, props: Dict[str, Any]) -> CreateResult:
        client = PrimeIntellectClient(api_key=props["api_key"], base_url=props["base_url"])

        body: Dict[str, Any] = {
            "disk": {
                "size": int(props["size"]),
                "dataCenterId": props["data_center_id"],
            },
            "provider": {"type": props["provider_type"]},
        }
        if props.get("name"):
            body["disk"]["name"] = props["name"]
        if props.get("cloud_id"):
            body["disk"]["cloudId"] = props["cloud_id"]

        resp = client.request("POST", "/disks/", json_body=body, ok_statuses=(201, 200))
        disk = resp.json or {}
        disk_id = disk.get("id")
        if not disk_id:
            raise PrimeIntellectApiError(f"Create disk returned no id. Response: {disk}")

        if props.get("wait_for_active", True):
            poll_interval = int(props.get("poll_interval_seconds", 10))
            timeout = int(props.get("timeout_seconds", 1800))

            def poll() -> Dict[str, Any]:
                return client.request("GET", f"/disks/{disk_id}", ok_statuses=(200,)).json or {}

            def is_done(d: Dict[str, Any]) -> bool:
                status = (d.get("status") or "").upper()
                if status in {"ERROR", "TERMINATED"}:
                    raise PrimeIntellectApiError(f"Disk entered terminal status {status}: {d}")
                return status == "ACTIVE"

            disk = client.wait_for(
                description=f"disk {disk_id} to become ACTIVE",
                poll=poll,
                is_done=is_done,
                timeout_seconds=timeout,
                poll_interval_seconds=poll_interval,
            )

        outs = _disk_outs(props, disk)
        return CreateResult(id_=disk_id, outs=outs)

    def read(self, id: str, props: Dict[str, Any]) -> Optional[ReadResult]:
        client = PrimeIntellectClient(api_key=props["api_key"], base_url=props["base_url"])
        try:
            disk = client.request("GET", f"/disks/{id}", ok_statuses=(200,)).json or {}
        except PrimeIntellectApiError as e:
            # Treat 404 as "gone"
            if "(404)" in str(e) or " 404 " in str(e) or "404" in str(e):
                return ReadResult(id_=None, outs=None)
            raise

        outs = _disk_outs(props, disk)
        return ReadResult(id_=id, outs=outs)

    def update(self, id: str, olds: Dict[str, Any], news: Dict[str, Any]) -> UpdateResult:
        client = PrimeIntellectClient(api_key=news["api_key"], base_url=news["base_url"])

        old_name = olds.get("name")
        new_name = news.get("name")

        # Only rename is supported (per docs).
        if new_name and new_name != old_name:
            client.request(
                "PATCH",
                f"/disks/{id}",
                json_body={"name": new_name},
                ok_statuses=(200, 201),
            )

        # Read back for full state
        disk = client.request("GET", f"/disks/{id}", ok_statuses=(200,)).json or {}
        outs = _disk_outs(news, disk)
        return UpdateResult(outs=outs)

    def delete(self, id: str, props: Dict[str, Any]) -> None:
        client = PrimeIntellectClient(api_key=props["api_key"], base_url=props["base_url"])
        try:
            client.request("DELETE", f"/disks/{id}", ok_statuses=(200, 202, 204))
        except PrimeIntellectApiError as e:
            # If it's already gone, fine.
            if "(404)" in str(e) or "404" in str(e):
                return
            raise


def _disk_outs(props: Dict[str, Any], disk: Dict[str, Any]) -> Dict[str, Any]:
    # Mirror the API object, but keep some key fields flat + stable.
    return {
        # Inputs (useful for diff/traceability)
        "provider_type": props.get("provider_type"),
        "data_center_id": props.get("data_center_id"),
        "cloud_id": props.get("cloud_id"),
        "size": props.get("size"),
        "name": disk.get("name") or props.get("name"),
        # API fields
        "status": disk.get("status"),
        "price_hr": disk.get("priceHr"),
        "stopped_price_hr": disk.get("stoppedPriceHr"),
        "provisioning_price_hr": disk.get("provisioningPriceHr"),
        "created_at": disk.get("createdAt"),
        "updated_at": disk.get("updatedAt"),
        "terminated_at": disk.get("terminatedAt"),
        "info": disk.get("info"),
        "team_id": disk.get("teamId"),
        "user_id": disk.get("userId"),
        "wallet_id": disk.get("walletId"),
        "pods": disk.get("pods"),
        "clusters": disk.get("clusters"),
        # Full raw API response (handy for debugging)
        "raw": disk,
    }


class Disk(Resource):
    '''
    Prime Intellect network-attached disk.

    Maps to:
      POST /api/v1/disks/
      GET  /api/v1/disks/{id}
      PATCH /api/v1/disks/{id}  (name only)
      DELETE /api/v1/disks/{id}
    '''
    provider_type: pulumi.Output[str]
    data_center_id: pulumi.Output[str]
    cloud_id: pulumi.Output[Optional[str]]
    size: pulumi.Output[int]
    name: pulumi.Output[Optional[str]]

    status: pulumi.Output[Optional[str]]
    price_hr: pulumi.Output[Optional[float]]
    info: pulumi.Output[Any]
    raw: pulumi.Output[Any]

    def __init__(
        self,
        resource_name: str,
        *,
        provider_type: pulumi.Input[str],
        data_center_id: pulumi.Input[str],
        size: pulumi.Input[int],
        name: Optional[pulumi.Input[str]] = None,
        cloud_id: Optional[pulumi.Input[str]] = None,
        api_key: Optional[pulumi.Input[str]] = None,
        base_url: Optional[pulumi.Input[str]] = None,
        wait_for_active: pulumi.Input[bool] = True,
        poll_interval_seconds: pulumi.Input[int] = 10,
        timeout_seconds: pulumi.Input[int] = 1800,
        opts: Optional[pulumi.ResourceOptions] = None,
    ) -> None:
        props: Dict[str, Any] = {
            "provider_type": provider_type,
            "data_center_id": data_center_id,
            "cloud_id": cloud_id,
            "size": size,
            "name": name,
            "api_key": api_key if api_key is not None else default_api_key(),
            "base_url": base_url if base_url is not None else default_base_url(),
            "wait_for_active": wait_for_active,
            "poll_interval_seconds": poll_interval_seconds,
            "timeout_seconds": timeout_seconds,
        }
        super().__init__(DiskProvider(), resource_name, props, opts)
