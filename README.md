# pulumi-primeintellect

A **Pulumi Dynamic Provider** (pure Python) for managing Prime Intellect **pods**, **network-attached disks**, and **SSH keys**.

This is intentionally small and boring: it talks to the Prime Intellect REST API directly, so you can `pulumi up` a GPU pod and later `pulumi destroy` it.

## What it supports

- `primeintellect:Disk` → `/api/v1/disks/*`
- `primeintellect:Pod` → `/api/v1/pods/*` (plus `/api/v1/pods/status/*` for connection details)
- `primeintellect:SshKey` → `/api/v1/ssh_keys/*`

## Auth

Provide an API key via one of these (in priority order):

1. Pulumi config `primeintellect:apiKey` (recommended; store as a secret)
2. Environment variable `PRIMEINTELLECT_API_KEY`
3. Environment variable `PRIME_API_KEY` (matches the official `prime` CLI)

## Example

```python
import pulumi
from pulumi_primeintellect import Disk, Pod

disk = Disk(
    "dataset",
    provider_type="hyperstack",
    data_center_id="US-1",
    size=500,
    name="ml-training-data",
)

pod = Pod(
    "trainer",
    provider_type="hyperstack",
    pod={
        "name": "Training instance with data",
        "cloudId": "n3-H100x1",
        "gpuType": "H100_80GB",
        "socket": "PCIe",
        "gpuCount": 1,
        "image": "ubuntu_22_cuda_12",
        "dataCenterId": "US-1",
        "security": "secure_cloud",
    },
    disks=[disk.id],
    wait_for_active=True,
)

pulumi.export("ip", pod.ip)
pulumi.export("ssh", pod.ssh_connection)
```

## SSH keys

```python
import pulumi
from pulumi_primeintellect import Pod, SshKey

ssh_key = SshKey(
    "laptop-key",
    name="my-laptop",
    public_key="ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA... you@example",
    # set_primary=True,  # optional
)

pod = Pod(
    "pod",
    provider_type="runpod",
    pod={
        "name": "pod-with-explicit-ssh-key",
        "cloudId": "...",
        "gpuType": "...",
        "socket": "PCIe",
        "gpuCount": 1,
        "image": "ubuntu_22_cuda_12",
        "dataCenterId": "...",
        "security": "secure_cloud",
        "sshKeyId": ssh_key.id,
    },
)
```

## Development / install

```bash
pip install -e .
```
