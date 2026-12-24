# Remote execution backends

The amazonia ssh onboarding command deterministically verifies SSH host keys,
detects SLURM, and offers the tmux backend only when the remote server does not
advertise a usable SLURM environment. Direct execution requires a separate,
explicitly approved project root, CPU/RAM/GPU ceilings and a concurrency limit.
Managed HPC jobs continue to use SLURM; tmux is **not** a scheduler or a way to
bypass an institution's job policies.

Onboarding verifies whether the Linux user can enforce CPU and memory limits
with cgroup v2. The installation review identifies either verified systemd
limits or advisory capacity reservations. A systemd-backed job verifies its
own scope limits before starting work.

tmux keeps the approved Remote controller and individual scientific steps
running across SSH disconnections. Each step has an immutable submission
intent, a unique AMAZONIA-owned tmux session, a persistent log and a verified
exit-code receipt. A missing session without a receipt is *unresolved*, not
successful and not permission to resubmit. There is no mandatory tmux walltime;
typed time estimates still bound preflight/scientific-QC checks and the existing
research/project reasoning budgets. Server restarts can interrupt sessions:
recovery then requires inspection and reconciliation, not automatic replay.
AMAZONIA does not create a second agent or expose raw tmux commands to Egin.
