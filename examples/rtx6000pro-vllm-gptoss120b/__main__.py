import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pulumi
from pulumi_command import remote

from pulumi_primeintellect import Pod, PrimeIntellectConfig, SshKey
from pulumi_primeintellect.client import PrimeIntellectApiError, PrimeIntellectClient

cfg = pulumi.Config()
pi = PrimeIntellectConfig.from_env_and_pulumi_config()

# ---- Config knobs ----
regions: List[str] = cfg.get_object("regions") or ["united_states"]
security: str = cfg.get("security") or "secure_cloud"  # secure_cloud | community_cloud
gpu_type: str = cfg.get("gpuType") or "RTX_PRO_6000B_96GB"
gpu_count: int = int(cfg.get("gpuCount") or 1)
socket: str = cfg.get("socket") or "PCIe"

disk_size_gb: int = int(cfg.get("diskSizeGB") or 500)  # local (ephemeral) disk on the pod; NOT an attached network disk
pod_name: str = cfg.get("podName") or "rtx6000pro-vllm-gptoss120b"

model_id: str = cfg.get("model") or "openai/gpt-oss-120b"
vllm_port: int = int(cfg.get("vllmPort") or 8000)

preferred_images: List[str] = cfg.get_object("preferredImages") or [
    # These are common on Prime Intellect offers; we pick the first that exists in the offer's `images`.
    "cuda_12_6_pytorch_2_7",
    "cuda_12_4_pytorch_2_6",
    "ubuntu_22_cuda_12",
]

# SSH keys for connecting + bootstrapping
public_key: str = cfg.require("publicKey")

private_key_secret = cfg.get_secret("privateKey")
private_key_path = cfg.get("privateKeyPath")

if private_key_secret is not None and private_key_path:
    raise pulumi.RunError("Set only one of `privateKey` (secret) OR `privateKeyPath` (path).")

if private_key_secret is None and not private_key_path:
    raise pulumi.RunError("You must set either `privateKey` (secret) or `privateKeyPath` (path).")

if private_key_secret is not None:
    private_key = private_key_secret
else:
    private_key = pulumi.secret(Path(private_key_path).read_text())


# ---- Create / manage the SSH key in Prime Intellect ----
ssh_key = SshKey(
    "ssh-key",
    name=cfg.get("sshKeyName") or "pulumi",
    public_key=public_key,
    # set_primary=True,  # optional; can be useful if you want this key to be the account default
    api_key=pi.api_key,
    base_url=pi.base_url,
)


def _choose_image(images: List[str]) -> str:
    for pref in preferred_images:
        if pref in images:
            return pref
    return images[0] if images else "ubuntu_22_cuda_12"


def _offer_price(offer: Dict[str, Any]) -> float:
    prices = offer.get("prices") or {}
    on_demand = prices.get("onDemand")
    community = prices.get("communityPrice")

    # For community_cloud, communityPrice is usually the relevant number.
    if security == "community_cloud" and community is not None:
        try:
            return float(community)
        except Exception:
            pass

    # Otherwise prefer onDemand, fall back to communityPrice.
    for v in [on_demand, community]:
        if v is None:
            continue
        try:
            return float(v)
        except Exception:
            continue

    return float("inf")


def _pick_best_offer(api_key: str, base_url: str) -> Dict[str, Any]:
    """Pick the cheapest offer matching gpu_type/gpu_count/regions/security."""
    client = PrimeIntellectClient(api_key=api_key, base_url=base_url)

    params: Dict[str, Any] = {
        "page": 1,
        "page_size": 100,
        "regions": regions,
        "gpu_type": gpu_type,
        "gpu_count": gpu_count,
        "socket": socket,
        "security": security,
    }

    items: List[Dict[str, Any]] = []
    page = 1
    while True:
        params["page"] = page
        resp = client.request("GET", "/availability/gpus", params=params, ok_statuses=(200,))
        payload = resp.json or {}
        page_items = payload.get("items") or []
        if not isinstance(page_items, list):
            raise PrimeIntellectApiError(f"Unexpected /availability/gpus response: {payload}")

        items.extend([i for i in page_items if isinstance(i, dict)])

        total = payload.get("totalCount")
        if total is None:
            break

        if len(items) >= int(total) or not page_items:
            break

        page += 1
        if page > 25:
            # Safety valve; this endpoint is paginated but we don't want infinite loops.
            break

    # Prefer in-stock offers.
    in_stock = [o for o in items if (o.get("stockStatus") or "").lower() == "available"]
    candidates = in_stock or items

    if not candidates:
        raise PrimeIntellectApiError(
            f"No availability offers found for gpuType={gpu_type}, gpuCount={gpu_count}, "
            f"regions={regions}, security={security}, socket={socket}."
        )

    best = min(candidates, key=_offer_price)
    best["chosenImage"] = _choose_image(best.get("images") or [])
    return best


offer = pulumi.Output.all(pi.api_key, pi.base_url).apply(lambda xs: _pick_best_offer(xs[0], xs[1]))
provider_type = offer.apply(lambda o: o.get("provider"))

pod_spec = pulumi.Output.all(offer, ssh_key.id).apply(
    lambda xs: {
        "name": pod_name,
        "cloudId": xs[0]["cloudId"],
        "gpuType": xs[0]["gpuType"],
        "socket": xs[0]["socket"],
        "gpuCount": xs[0]["gpuCount"],
        "image": xs[0].get("chosenImage") or (xs[0].get("images") or ["ubuntu_22_cuda_12"])[0],
        "dataCenterId": xs[0].get("dataCenter"),
        **({"country": xs[0]["country"]} if xs[0].get("country") else {}),
        "security": xs[0]["security"],
        "diskSize": disk_size_gb,
        "sshKeyId": xs[1],
        "autoRestart": True,
    }
)

pod = Pod(
    "pod",
    provider_type=provider_type,
    pod=pod_spec,
    # No `disks=[...]` => no attached network storage.
    wait_for_active=True,
    timeout_seconds=7200,
    api_key=pi.api_key,
    base_url=pi.base_url,
)

pulumi.export("offer", offer)
pulumi.export("ip", pod.ip)
pulumi.export("ssh", pod.ssh_connection)


# ---- Bootstrapping vLLM on the pod (pure Pulumi) ----
def _parse_ssh_connection(s: str) -> Tuple[str, str, int]:
    """Parse Prime Intellect's sshConnection field into (user, host, port)."""
    s = (s or "").strip()

    # Common formats we've seen:
    #   ssh root@1.2.3.4 -p 22
    #   root@1.2.3.4 -p 22
    #   ssh -p 2222 root@1.2.3.4
    #   root@1.2.3.4
    #
    # Try '-p <port> user@host' first
    m = re.search(r"(?:^|\s)-p\s+(\d+)\s+([^@\s]+)@([^\s]+)", s)
    if m:
        port = int(m.group(1))
        user = m.group(2)
        host = m.group(3)
        return user, host, port

    # Try 'user@host -p <port>' (or without ssh prefix)
    m = re.search(r"([^@\s]+)@([^\s]+)(?:\s+-p\s+(\d+))?", s)
    if m:
        user = m.group(1)
        host = m.group(2)
        port = int(m.group(3) or 22)
        return user, host, port

    raise ValueError(f"Could not parse sshConnection: {s}")


ssh_user = pod.ssh_connection.apply(lambda s: _parse_ssh_connection(s)[0])
ssh_host = pod.ssh_connection.apply(lambda s: _parse_ssh_connection(s)[1])
ssh_port = pod.ssh_connection.apply(lambda s: _parse_ssh_connection(s)[2])

bootstrap_script = f"""set -euo pipefail

MODEL=\"{model_id}\"
PORT=\"{vllm_port}\"
BASE_DIR=\"/opt/vllm\"
VENV_DIR=\"$BASE_DIR/venv\"
HF_HOME=\"/opt/huggingface\"
LOG_DIR=\"/var/log/vllm\"

# If we are not root, use sudo when available.
SUDO=\"\"
if command -v sudo >/dev/null 2>&1 && [ \"$(id -u)\" -ne 0 ]; then
  SUDO=\"sudo\"
fi

$SUDO mkdir -p \"$BASE_DIR\" \"$HF_HOME\" \"$LOG_DIR\"

# Minimal Python tooling.
python3 -m pip install --upgrade pip >/dev/null
python3 -m pip install --upgrade uv >/dev/null || python3 -m pip install --upgrade uv

# Create a venv (idempotent)
if [ ! -d \"$VENV_DIR\" ]; then
  python3 -m venv \"$VENV_DIR\"
fi
# shellcheck disable=SC1091
source \"$VENV_DIR/bin/activate\"
python -m pip install --upgrade pip >/dev/null

# Install vLLM (this can take a while the first time).
python -m pip install --upgrade vllm >/dev/null

# vLLM GPT-OSS recommended configs (Blackwell vs Hopper). See vLLM recipes.
cat > \"$BASE_DIR/GPT-OSS_Blackwell.yaml\" <<'YAML'
kv-cache-dtype: fp8
compilation-config: '{"pass_config":{"fuse_allreduce_rms":true,"eliminate_noops":true}}'
async-scheduling: true
no-enable-prefix-caching: true
max-cudagraph-capture-size: 2048
max-num-batched-tokens: 8192
stream-interval: 20
YAML

cat > \"$BASE_DIR/GPT-OSS_Hopper.yaml\" <<'YAML'
async-scheduling: true
no-enable-prefix-caching: true
max-cudagraph-capture-size: 2048
max-num-batched-tokens: 8192
stream-interval: 20
YAML

cat > \"$BASE_DIR/run_vllm.sh\" <<'SH'
#!/usr/bin/env bash
set -euo pipefail

MODEL=\"{model_id}\"
PORT=\"{vllm_port}\"
BASE_DIR=\"/opt/vllm\"
VENV_DIR=\"$BASE_DIR/venv\"
HF_HOME=\"/opt/huggingface\"

# shellcheck disable=SC1091
source \"$VENV_DIR/bin/activate\"
export HF_HOME=\"$HF_HOME\"

COMPUTE_CAPABILITY=$(nvidia-smi -i 0 --query-gpu=compute_cap --format=csv,noheader | tr -d ' ')
if [ \"$COMPUTE_CAPABILITY\" = \"10.0\" ]; then
  # Blackwell: enable FlashInfer MoE MXFP4+MXFP8 optimization.
  export VLLM_USE_FLASHINFER_MOE_MXFP4_MXFP8=1
  YAML_CONFIG=\"$BASE_DIR/GPT-OSS_Blackwell.yaml\"
else
  YAML_CONFIG=\"$BASE_DIR/GPT-OSS_Hopper.yaml\"
fi

exec vllm serve \"$MODEL\" \
  --host 0.0.0.0 \
  --port \"$PORT\" \
  --config \"$YAML_CONFIG\" \
  --tensor-parallel-size 1
SH

chmod +x \"$BASE_DIR/run_vllm.sh\"

if pgrep -f \"vllm serve $MODEL\" >/dev/null 2>&1; then
  echo \"vLLM already running for $MODEL\"
else
  echo \"Starting vLLM... (logs: $LOG_DIR/server.log)\"
  nohup \"$BASE_DIR/run_vllm.sh\" > \"$LOG_DIR/server.log\" 2>&1 &
fi

echo \"vLLM should come up on port $PORT (may take a while on first run while downloading weights).\"
"""

bootstrap = remote.Command(
    "bootstrap-vllm",
    connection=remote.ConnectionArgs(
        host=ssh_host,
        user=ssh_user,
        port=ssh_port,
        private_key=private_key,
    ),
    create=f"bash -lc {json.dumps(bootstrap_script)}",
    opts=pulumi.ResourceOptions(depends_on=[pod]),
)

pulumi.export("vllm_bootstrap_done", bootstrap.stdout)
pulumi.export("vllm_base_url", pod.ip.apply(lambda ip: f"http://{ip}:{vllm_port}"))
pulumi.export("vllm_models_url", pod.ip.apply(lambda ip: f"http://{ip}:{vllm_port}/v1/models"))
