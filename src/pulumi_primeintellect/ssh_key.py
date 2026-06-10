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


def _list_all_ssh_keys(client: PrimeIntellectClient) -> List[Dict[str, Any]]:
    keys: List[Dict[str, Any]] = []
    offset = 0
    limit = 100

    while True:
        resp = client.request(
            "GET",
            "/ssh_keys/",
            params={"offset": offset, "limit": limit},
            ok_statuses=(200,),
        )
        payload = resp.json or {}
        batch = payload.get("data") or []
        if isinstance(batch, list):
            keys.extend([k for k in batch if isinstance(k, dict)])

        total = payload.get("total_count")
        if total is None:
            # If the API ever returns a non-paginated schema, fall back to single-page behavior.
            break

        offset += len(batch)
        if offset >= int(total) or not batch:
            break

    return keys


def _find_ssh_key_by_id(keys: List[Dict[str, Any]], key_id: str) -> Optional[Dict[str, Any]]:
    for k in keys:
        if k.get("id") == key_id:
            return k
    return None


class SshKeyProvider(ResourceProvider):
    def check(self, olds: Dict[str, Any], news: Dict[str, Any]) -> CheckResult:
        failures: List[CheckFailure] = []

        for req in ["name", "public_key", "api_key", "base_url"]:
            if news.get(req) in (None, ""):
                failures.append(CheckFailure(req, f"Missing required property '{req}'"))

        news.setdefault("set_primary", False)

        return CheckResult(news, failures)

    def diff(self, id: str, olds: Dict[str, Any], news: Dict[str, Any]) -> DiffResult:
        ignore = {"api_key", "base_url"}
        changes = False
        replaces: List[str] = []

        for k, new_v in news.items():
            if k in ignore:
                continue
            old_v = olds.get(k)
            if old_v != new_v:
                changes = True
                # Prime Intellect only exposes PATCH for "set primary"; name/public key are effectively immutable.
                if k in {"name", "public_key"}:
                    replaces.append(k)

        for k in olds.keys():
            if k in ignore:
                continue
            if k not in news:
                changes = True
                if k in {"name", "public_key"}:
                    replaces.append(k)

        return DiffResult(changes=changes, replaces=replaces)

    def create(self, props: Dict[str, Any]) -> CreateResult:
        client = PrimeIntellectClient(api_key=props["api_key"], base_url=props["base_url"])

        body = {"name": props["name"], "publicKey": props["public_key"]}
        resp = client.request("POST", "/ssh_keys/", json_body=body, ok_statuses=(200, 201))
        key = resp.json or {}
        key_id = key.get("id")
        if not key_id:
            raise PrimeIntellectApiError(f"Upload ssh key returned no id. Response: {key}")

        # Optionally set this key as primary.
        if props.get("set_primary"):
            client.request(
                "PATCH",
                f"/ssh_keys/{key_id}",
                json_body={"isPrimary": True},
                ok_statuses=(200, 201),
            )
            # Read back to reflect updated isPrimary state.
            key = _find_ssh_key_by_id(_list_all_ssh_keys(client), key_id) or key

        outs = _ssh_key_outs(props, key)
        return CreateResult(id_=key_id, outs=outs)

    def read(self, id: str, props: Dict[str, Any]) -> Optional[ReadResult]:
        client = PrimeIntellectClient(api_key=props["api_key"], base_url=props["base_url"])
        try:
            key = _find_ssh_key_by_id(_list_all_ssh_keys(client), id)
            if not key:
                return ReadResult(id_=None, outs=None)
        except PrimeIntellectApiError as e:
            if is_not_found_error(e):
                return ReadResult(id_=None, outs=None)
            raise

        outs = _ssh_key_outs(props, key)
        return ReadResult(id_=id, outs=outs)

    def update(self, id: str, olds: Dict[str, Any], news: Dict[str, Any]) -> UpdateResult:
        client = PrimeIntellectClient(api_key=news["api_key"], base_url=news["base_url"])

        # The only supported in-place change is "set primary".
        if news.get("set_primary") and not olds.get("set_primary"):
            client.request(
                "PATCH",
                f"/ssh_keys/{id}",
                json_body={"isPrimary": True},
                ok_statuses=(200, 201),
            )

        # Read back
        key = _find_ssh_key_by_id(_list_all_ssh_keys(client), id) or {}
        outs = _ssh_key_outs(news, key)
        return UpdateResult(outs=outs)

    def delete(self, id: str, props: Dict[str, Any]) -> None:
        client = PrimeIntellectClient(api_key=props["api_key"], base_url=props["base_url"])
        try:
            client.request("DELETE", f"/ssh_keys/{id}", ok_statuses=(200, 202, 204))
        except PrimeIntellectApiError as e:
            if is_not_found_error(e):
                return
            raise


def _ssh_key_outs(props: Dict[str, Any], key: Dict[str, Any]) -> Dict[str, Any]:
    return {
        # Inputs
        "name": key.get("name") or props.get("name"),
        "public_key": key.get("publicKey") or props.get("public_key"),
        "set_primary": props.get("set_primary", False),
        # API fields
        "user_id": key.get("userId"),
        "is_primary": key.get("isPrimary"),
        "is_user_key": key.get("isUserKey"),
        "created_at": key.get("createdAt"),
        "updated_at": key.get("updatedAt"),
        # Full raw response
        "raw": key,
    }


class SshKey(Resource):
    '''
    Prime Intellect SSH key management.

    Maps to:
      GET    /api/v1/ssh_keys/
      POST   /api/v1/ssh_keys/
      DEL    /api/v1/ssh_keys/{id}
      PATCH  /api/v1/ssh_keys/{id}   (set primary)
    '''
    name: pulumi.Output[str]
    public_key: pulumi.Output[str]
    set_primary: pulumi.Output[bool]

    user_id: pulumi.Output[Optional[str]]
    is_primary: pulumi.Output[Optional[bool]]
    is_user_key: pulumi.Output[Optional[bool]]
    created_at: pulumi.Output[Optional[str]]
    updated_at: pulumi.Output[Optional[str]]
    raw: pulumi.Output[Any]

    def __init__(
        self,
        resource_name: str,
        *,
        name: pulumi.Input[str],
        public_key: pulumi.Input[str],
        set_primary: pulumi.Input[bool] = False,
        api_key: Optional[pulumi.Input[str]] = None,
        base_url: Optional[pulumi.Input[str]] = None,
        opts: Optional[pulumi.ResourceOptions] = None,
    ) -> None:
        props: Dict[str, Any] = {
            "name": name,
            "public_key": public_key,
            "set_primary": set_primary,
            "api_key": api_key if api_key is not None else default_api_key(),
            "base_url": base_url if base_url is not None else default_base_url(),
        }
        super().__init__(SshKeyProvider(), resource_name, props, opts)
