"""Bounded compute-node discovery. No LLM, no recursive scan of raw datasets."""
import os
import platform
import shutil
import time
from pathlib import Path
from .process import run
from .slurm import Slurm
from .storage import Blocked, Store


def compute_only():
    if os.environ.get("SLURM_JOB_ID"):
        return
    root = os.environ.get("AMAZONIA_EXECUTION_ROOT")
    if root and os.environ.get("AMAZONIA_EXECUTION_BACKEND") == "tmux":
        from .tmux_jobs import verify_identity
        try:
            verify_identity(root)
            return
        except (OSError, ValueError, RuntimeError) as exc:
            raise Blocked("Unverified direct execution identity") from exc
    raise Blocked("This operation requires a scheduled compute allocation or verified direct execution")


def inventory(roots: list[str], *, scheduler: Slurm | None = None,
              require_compute=True) -> dict:
    if require_compute:
        compute_only()
    result = {"observed_at": time.time(), "hostname": platform.node(),
              "platform": platform.platform(), "home": str(Path.home()),
              "executables": {x: shutil.which(x) for x in (
                  "python", "python3", "R", "conda", "mamba", "micromamba",
                  "uv", "git", "gh", "egin", "apptainer", "singularity",
                  "docker", "sbatch", "sacct", "nvidia-smi", "samtools", "bcftools",
                  "bedtools", "minimap2", "bwa", "bwa-mem2", "hifiasm", "flye",
                  "fastp", "fastqc", "seqkit", "bgzip", "tabix", "busco",
                  "mosdepth", "mummer", "nucmer", "vg", "pggb", "snakemake", "nextflow",
                  "plink", "plink2", "Rscript")},
              "storage": [], "environment_inventory": {}}
    for p in roots:
        root = Path(p).resolve(strict=True)
        if not root.is_dir():
            raise Blocked("Project root is not a directory")
        usage = shutil.disk_usage(root)
        # Only immediate names; never sweep a large tree here.
        children = []
        inspected = 0
        with os.scandir(root) as entries:
            for ent in entries:
                inspected += 1
                if inspected > 200:
                    break
                if ent.is_dir(follow_symlinks=False):
                    children.append(ent.name)
        result["storage"].append({"root": str(root), "total_bytes": usage.total,
                                  "free_bytes": usage.free, "directories": sorted(children),
                                  "listing_bounded": True})
    for key, args in {
        "conda": ["conda", "env", "list", "--json"],
        "modules": ["bash", "-lc", "module -t avail 2>&1"],
        "quota": ["quota", "-s"],
    }.items():
        try:
            r = run(args, timeout=30, limit=150_000)
            result["environment_inventory"][key] = {
                "status": "observed" if not r.code else "unknown",
                "text": r.stdout if not r.code else ""}
        except (Blocked, OSError):
            result["environment_inventory"][key] = {"status": "unknown"}
    result["scheduler"] = (scheduler or Slurm()).probe()
    # This does not infer site policy, filesystem consistency or API access.
    return result


def refresh(store: Store, config: dict, scheduler: Slurm | None = None) -> dict:
    if scheduler is None:
        from .execution import scheduler_for
        scheduler = scheduler_for(store, config)
    result = inventory(config["roots"], scheduler=scheduler)
    store.put("host", "profile", result)
    return result
