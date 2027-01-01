# Execution modes and recovery evidence

Execution mode is selected deterministically during SSH onboarding, never by
the model. SLURM is mandatory on managed HPC/login nodes where site scheduling
is available or required; never use tmux to bypass partition/QOS policy.
Direct tmux execution is permitted only on an explicitly authorized Linux
server where the operator approves CPU, memory, GPU, project root and
concurrency ceilings. tmux keeps a single approved process alive across SSH
disconnects; it is not an allocator or a task scheduler. Do not run as root,
modify unrelated tmux sessions, infer free resources from total capacity or
execute outside an approved project root.

SLURM walltime is enforced by the scheduler. In direct tmux mode, scientific
commands have no mandatory execution walltime, but typed resource estimates,
resource reservations, project approvals, finite reasoning/model budgets,
bounded preflight tests, and independent QC remain mandatory. A vanished tmux
session is NOT completion. Completion requires the durable, matching exit
receipt; missing or conflicting evidence is UNKNOWN and prohibits automatic
resubmission or lock recovery. Only the trusted backend submits, cancels,
checks resource policy and resumes managed work. Read host execution policy
and existing receipts before recommending workload placement; do not generate
raw tmux, screen or sbatch commands in place of an approved action.
