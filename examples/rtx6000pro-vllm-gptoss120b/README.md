# RTX 6000 Pro (RTX_PRO_6000B_96GB) + vLLM + GPT-OSS-120B

This Pulumi program:

1. Uploads an SSH public key to Prime Intellect (so you can SSH and so Pulumi can bootstrap the pod).
2. Picks the **cheapest** available offer matching:
   - `gpuType = RTX_PRO_6000B_96GB` ("RTX 6000 Pro" in Prime Intellect's availability enum)
   - `gpuCount = 1`
   - `socket = PCIe`
   - `regions = ["united_states"]` (default; configurable)
   - `security = secure_cloud` (default; configurable)
3. Provisions a pod **with no attached network disks**.
4. Uses `pulumi-command` to SSH into the pod and install + launch **vLLM** serving `openai/gpt-oss-120b`.

## Config

From this folder:

```bash
pulumi config set --secret primeintellect:apiKey <YOUR_API_KEY>

# SSH keys (required)
pulumi config set publicKey "$(cat ~/.ssh/id_ed25519.pub)"
pulumi config set privateKeyPath ~/.ssh/id_ed25519

# Optional knobs
pulumi config set gpuType RTX_PRO_6000B_96GB
pulumi config set gpuCount 1
pulumi config set socket PCIe
pulumi config set security secure_cloud
pulumi config set --path regions[0] united_states
pulumi config set diskSizeGB 500
pulumi config set model openai/gpt-oss-120b
pulumi config set vllmPort 8000
```

Then:

```bash
pulumi up
```

After `pulumi up`, you should see exports like:

- `ssh` (command line to connect)
- `vllm_base_url`
- `vllm_models_url`

> Note: the first start may take a while because the model weights need to download. If you hit the endpoint immediately, you might see errors until the server finishes loading.

## Checking logs

SSH in using the exported SSH command, then:

```bash
tail -f /var/log/vllm/server.log
```
