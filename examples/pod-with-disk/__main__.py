import pulumi
from pulumi_primeintellect import Disk, Pod

# NOTE: supply the API key either via:
#   pulumi config set --secret primeintellect:apiKey <KEY>
# or env var PRIMEINTELLECT_API_KEY / PRIME_API_KEY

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
        # Optional examples:
        # "diskSize": 200,
        # "vcpus": 20,
        # "maxPrice": 2.7,
        # "autoRestart": True,
    },
    disks=[disk.id],
    wait_for_active=True,
)

pulumi.export("disk_id", disk.id)
pulumi.export("disk_status", disk.status)

pulumi.export("pod_id", pod.id)
pulumi.export("pod_status", pod.status)
pulumi.export("pod_ip", pod.ip)
pulumi.export("pod_ssh", pod.ssh_connection)
