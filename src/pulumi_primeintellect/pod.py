from __future__ import annotations

from typing import Any, Dict, List, Optional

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

from .client import PrimeIntellectApiError, PrimeIntellectClient, is_not_found_error
from .config import default_api_key, default_base_url


def _get_first_status(resp_json: Any) -> Optional[Dict[str, Any]]:
    if isinstance(resp_json, dict):
        data = resp_json.get("data")
        if isinstance(data, list) and data:
            first = data[0]
            if isinstance(first, dict):
                return first
    return None


class PodProvider(ResourceProvider):
    def check(self, olds: Dict[str, Any], news: Dict[str, Any]) -> CheckResult:
        failures = []

        for req in ["pod", "provider_type", "api_key", "base_url"]:
            if news.get(req) in (None, ""):
                failures.append(CheckFailure(req, f"Missing required property '{req}'"))

        if isinstance(news.get("pod"), dict):
            pod = news["pod"]
            # Basic sanity checks. The API will validate more thoroughly.
            for req in ["cloudId", "gpuType", "socket", "gpuCount", "image", "dataCenterId", "security"]:
                if pod.get(req) in (None, ""):
                    failures.append(CheckFailure(f"pod.{req}", f"pod.{req} is required"))
        else:
            failures.append(CheckFailure("pod", "pod must be an object/dict"))

        # Defaults
        news.setdefault("wait_for_active", True)
        news.setdefault("poll_interval_seconds", 10)
        news.setdefault("timeout_seconds", 3600)

        # Normalize disks to list
        disks = news.get("disks")
        if disks is None:
            news["disks"] = None
        elif not isinstance(disks, list):
            failures.append(CheckFailure("disks", "disks must be a list of disk IDs (strings)"))

        return CheckResult(news, failures)

    def diff(self, id: str, olds: Dict[str, Any], news: Dict[str, Any]) -> DiffResult:
        ignore = {"api_key", "base_url", "wait_for_active", "poll_interval_seconds", "timeout_seconds"}
        fields_that_force_replace = {"pod", "provider_type", "team_id", "disks"}

        changes = False
        replaces: List[str] = []

        for k, new_v in news.items():
            if k in ignore:
                continue
            old_v = olds.get(k)
            if old_v != new_v:
                changes = True
                if k in fields_that_force_replace:
                    replaces.append(k)

        for k in olds.keys():
            if k in ignore:
                continue
            if k not in news:
                changes = True
                if k in fields_that_force_replace:
                    replaces.append(k)

        return DiffResult(changes=changes, replaces=replaces)

    def create(self, props: Dict[str, Any]) -> CreateResult:
        client = PrimeIntellectClient(api_key=props["api_key"], base_url=props["base_url"])

        body: Dict[str, Any] = {
            "pod": props["pod"],
            "provider": {"type": props["provider_type"]},
        }
        if props.get("team_id"):
            body["team"] = {"teamId": props["team_id"]}
        if props.get("disks"):
            body["disks"] = props["disks"]

        resp = client.request("POST", "/pods/", json_body=body, ok_statuses=(200, 201))
        pod = resp.json or {}
        pod_id = pod.get("id")
        if not pod_id:
            raise PrimeIntellectApiError(f"Create pod returned no id. Response: {pod}")

        status_obj = None
        if props.get("wait_for_active", True):
            poll_interval = int(props.get("poll_interval_seconds", 10))
            timeout = int(props.get("timeout_seconds", 3600))

            def poll() -> Dict[str, Any]:
                r = client.request(
                    "GET",
                    "/pods/status",
                    params={"pod_ids": [pod_id]},
                    ok_statuses=(200,),
                )
                s = _get_first_status(r.json)
                return s or {}

            def is_done(s: Dict[str, Any]) -> bool:
                state = (s.get("status") or "").upper()
                if s.get("installationFailure"):
                    raise PrimeIntellectApiError(f"Pod installation failed: {s.get('installationFailure')}")
                if state in {"ERROR", "TERMINATED"}:
                    raise PrimeIntellectApiError(f"Pod entered terminal status {state}: {s}")
                return state == "ACTIVE"

            status_obj = client.wait_for(
                description=f"pod {pod_id} to become ACTIVE",
                poll=poll,
                is_done=is_done,
                timeout_seconds=timeout,
                poll_interval_seconds=poll_interval,
            )

        outs = _pod_outs(props, pod, status_obj=status_obj)
        return CreateResult(id_=pod_id, outs=outs)

    def read(self, id: str, props: Dict[str, Any]) -> Optional[ReadResult]:
        client = PrimeIntellectClient(api_key=props["api_key"], base_url=props["base_url"])

        try:
            pod = client.request("GET", f"/pods/{id}", ok_statuses=(200,)).json or {}
        except PrimeIntellectApiError as e:
            if is_not_found_error(e):
                return ReadResult(id_=None, outs=None)
            raise

        status_obj = None
        try:
            r = client.request(
                "GET",
                "/pods/status",
                params={"pod_ids": [id]},
                ok_statuses=(200,),
            )
            status_obj = _get_first_status(r.json)
        except PrimeIntellectApiError:
            # Status is a best-effort (pods might be TERMINATED, or API could be flaky).
            status_obj = None

        outs = _pod_outs(props, pod, status_obj=status_obj)
        return ReadResult(id_=id, outs=outs)

    def update(self, id: str, olds: Dict[str, Any], news: Dict[str, Any]) -> UpdateResult:
        # Pod API does not support in-place updates. All meaningful field changes force
        # replacement (handled by diff()). This method exists only to satisfy Pulumi's
        # provider interface for no-op changes (e.g., only api_key/base_url changed).
        client = PrimeIntellectClient(api_key=news["api_key"], base_url=news["base_url"])

        pod = client.request("GET", f"/pods/{id}", ok_statuses=(200,)).json or {}

        status_obj = None
        try:
            r = client.request(
                "GET",
                "/pods/status",
                params={"pod_ids": [id]},
                ok_statuses=(200,),
            )
            status_obj = _get_first_status(r.json)
        except PrimeIntellectApiError:
            status_obj = None

        outs = _pod_outs(news, pod, status_obj=status_obj)
        return UpdateResult(outs=outs)

    def delete(self, id: str, props: Dict[str, Any]) -> None:
        client = PrimeIntellectClient(api_key=props["api_key"], base_url=props["base_url"])
        try:
            client.request("DELETE", f"/pods/{id}", ok_statuses=(200, 202, 204))
        except PrimeIntellectApiError as e:
            if is_not_found_error(e):
                return
            raise


def _pod_outs(props: Dict[str, Any], pod: Dict[str, Any], *, status_obj: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    # The status endpoint is the most reliable place to get ip/sshConnection.
    ip = None
    ssh = None
    status = None
    installation_status = None
    installation_progress = None
    installation_failure = None

    if status_obj:
        ip = status_obj.get("ip")
        ssh = status_obj.get("sshConnection")
        status = status_obj.get("status") or pod.get("status")
        installation_status = status_obj.get("installationStatus") or pod.get("installationStatus")
        installation_progress = status_obj.get("installationProgress") or pod.get("installationProgress")
        installation_failure = status_obj.get("installationFailure") or pod.get("installationFailure")
    else:
        ip = pod.get("ip")
        ssh = pod.get("sshConnection")
        status = pod.get("status")
        installation_status = pod.get("installationStatus")
        installation_progress = pod.get("installationProgress")
        installation_failure = pod.get("installationFailure")

    return {
        # Inputs (useful for diff/traceability)
        "provider_type": props.get("provider_type"),
        "team_id": props.get("team_id"),
        "pod": props.get("pod"),
        "disks": props.get("disks"),
        # Key outputs
        "name": pod.get("name") or (props.get("pod") or {}).get("name"),
        "status": status,
        "installation_status": installation_status,
        "installation_progress": installation_progress,
        "installation_failure": installation_failure,
        "ip": ip,
        "ssh_connection": ssh,
        # API fields (pass-through)
        "provider_type_api": pod.get("providerType"),
        "gpu_name": pod.get("gpuName"),
        "gpu_count": pod.get("gpuCount"),
        "socket": pod.get("socket"),
        "price_hr": pod.get("priceHr"),
        "stopped_price_hr": pod.get("stoppedPriceHr"),
        "provisioning_price_hr": pod.get("provisioningPriceHr"),
        "environment_type": pod.get("environmentType"),
        "custom_template_id": pod.get("customTemplateId"),
        "cluster_id": pod.get("clusterId"),
        "prime_port_mapping": pod.get("primePortMapping"),
        "resources": pod.get("resources"),
        "attached_resources": pod.get("attachedResources"),
        "is_spot": pod.get("isSpot"),
        "auto_restart": pod.get("autoRestart"),
        "created_at": pod.get("createdAt"),
        "updated_at": pod.get("updatedAt"),
        "terminated_at": pod.get("terminatedAt"),
        "user_id": pod.get("userId"),
        "wallet_id": pod.get("walletId"),
        # Full raw API responses
        "raw": pod,
        "raw_status": status_obj,
    }


class Pod(Resource):
    '''
    Prime Intellect pod (GPU instance).

    Maps to:
      POST   /api/v1/pods/
      GET    /api/v1/pods/{id}
      GET    /api/v1/pods/status   (connection + live state)
      DELETE /api/v1/pods/{id}

    Notes:
      * Updates are modeled as **replacement**, because the public API is primarily create/delete.
      * Set wait_for_active=True to block until the pod reaches ACTIVE, then expose IP/SSH connection.
    '''
    provider_type: pulumi.Output[str]
    team_id: pulumi.Output[Optional[str]]
    pod: pulumi.Output[Any]
    disks: pulumi.Output[Optional[List[str]]]

    status: pulumi.Output[Optional[str]]
    ip: pulumi.Output[Optional[str]]
    ssh_connection: pulumi.Output[Any]
    prime_port_mapping: pulumi.Output[Any]
    resources: pulumi.Output[Any]
    attached_resources: pulumi.Output[Any]
    raw: pulumi.Output[Any]
    raw_status: pulumi.Output[Any]

    def __init__(
        self,
        resource_name: str,
        *,
        provider_type: pulumi.Input[str],
        pod: pulumi.Input[Dict[str, Any]],
        disks: Optional[pulumi.Input[List[pulumi.Input[str]]]] = None,
        team_id: Optional[pulumi.Input[str]] = None,
        api_key: Optional[pulumi.Input[str]] = None,
        base_url: Optional[pulumi.Input[str]] = None,
        wait_for_active: pulumi.Input[bool] = True,
        poll_interval_seconds: pulumi.Input[int] = 10,
        timeout_seconds: pulumi.Input[int] = 3600,
        opts: Optional[pulumi.ResourceOptions] = None,
    ) -> None:
        props: Dict[str, Any] = {
            "provider_type": provider_type,
            "pod": pod,
            "disks": disks,
            "team_id": team_id,
            "api_key": api_key if api_key is not None else default_api_key(),
            "base_url": base_url if base_url is not None else default_base_url(),
            "wait_for_active": wait_for_active,
            "poll_interval_seconds": poll_interval_seconds,
            "timeout_seconds": timeout_seconds,
        }
        super().__init__(PodProvider(), resource_name, props, opts)
