# AMAZONIA

AMAZONIA is a local agent harness for research, coding, and approved HPC work with a model you choose.

## Quickstart

Install Python 3.12 and Git. A source build of Egin also requires Rust and Cargo. Docker enables the local coding sandbox.

**Linux:**
```sh
git clone https://github.com/Luna-san-2911/AMAZONIA.git && cd AMAZONIA
python3.12 -m venv .amazonia-home && . .amazonia-home/bin/activate
python -m pip install -e '.[agents]'
amazonia install
amazonia setup
amazonia chat
```

**Windows PowerShell:**
```powershell
git clone https://github.com/Luna-san-2911/AMAZONIA.git; cd AMAZONIA
py -3.12 -m venv .amazonia-home
.\.amazonia-home\Scripts\python.exe -m pip install -e ".[agents]"
.\.amazonia-home\Scripts\amazonia.exe install
.\.amazonia-home\Scripts\amazonia.exe setup
.\.amazonia-home\Scripts\amazonia.exe chat
```

## How it works

- **Home** runs chats, reads scoped project evidence, and keeps Markdown notes in your local vault.
- **Remote** runs approved work on configured HPC hosts over SSH. See the deployment guide for setup and upgrade requirements.
- **Approvals** cover side effects and preserve receipts. Manual `remember` always requires trusted-terminal approval.
- **Automatic learning** defaults on for Linux Home sessions with a verified patched Egin binary and a Gemma BYOK Chat Completions route. Legacy binaries and unsupported routes use manual memory. See the memory guide for limits and the off switch.

## Docs

- [Architecture](docs/ARCHITECTURE.md)
- [Deployment and HPC onboarding](docs/DEPLOYMENT.md)
- [Model providers](docs/PROVIDERS.md)
- [Remote backends](docs/REMOTE_BACKENDS.md)
- [Home notes and memory](docs/MEMORY.md)
- [Software environments](docs/SOFTWARE.md)
- [Site acceptance checklist](docs/DEPLOYMENT.md#site-acceptance-checklist)
- [Known limits](docs/DEPLOYMENT.md#known-limits-for-t3-and-long-runs)
