# Multi-User Configuration Guide

The V2V Experiment Manager is configuration-driven. All machine-specific paths, Docker settings, storage locations, simulation repository locations, toolchain paths, and environment variables live in one authoritative file per user: `configs/environments/<user>.yaml`.

No manual shell `export` commands or `.zshrc` edits are required. Adding a new user or changing an environment **never requires editing Python source code**.

---

## 1. Configuration Hierarchy

```text
configs/
├── manager.yaml                       # Global application defaults (no machine-specific paths)
├── manager.yaml.example               # Global template
├── schemas/                           # JSON Schema Draft 2020-12 definitions
│   ├── manager.schema.json
│   ├── environment.schema.json
│   ├── execution-profile.schema.json
│   └── scenario.schema.json
├── environments/                      # Canonical user environment profiles
│   ├── user-a.yaml                    # Real local config (git-ignored)
│   ├── user-a.yaml.example            # macOS + Docker + XQuartz template
│   ├── user-b.yaml.example            # Illustrative headless Linux/Docker template
│   └── user-c.yaml.example            # Illustrative browser/noVNC GUI template
├── execution-profiles/                # Reusable execution procedures (no machine identity)
│   ├── docker-headless.yaml           # Local copy (git-ignored)
│   ├── docker-headless.yaml.example   # Project scripts/run.sh (headless)
│   ├── docker-x11.yaml.example        # Project scripts/run.sh (X11 GUI)
│   ├── docker-novnc.yaml.example      # Project scripts/run.sh (noVNC GUI)
│   └── plexe-qtenv.yaml.example       # Built-in Plexe platooning Qtenv example
└── scenarios/                         # Machine-independent scenarios
    ├── SCN-001.yaml
    └── SCN-001.yaml.example
```

Real user environment files (`configs/environments/user-*.yaml`) and real execution profiles (`configs/execution-profiles/*.yaml`) are excluded by `.gitignore`, while all `*.yaml.example` templates remain tracked.

---

## 2. Quick Setup for Each User

### Step 1: Copy an environment template to `configs/environments/<user>.yaml`

```bash
cp configs/environments/user-a.yaml.example configs/environments/user-a.yaml
```

Edit `configs/environments/user-a.yaml` to set:
- `storage.host_root` and `storage.container_root` (outside all Git repositories, inside your container mount).
- `simulation.host_repository_path` and `simulation.container_repository_path`.
- `docker.executable`, `docker.container`, `docker.image`, `docker.working_directory`, and `docker.path_mappings`.
- `installation_paths` (`sumo`, `omnetpp`, `veins`, `plexe`, `simulation_repo`).
- `init_steps` (e.g. `export PATH=...`, guarded `source ./setenv -q` with `once_per_session: true`).
- `gui` (`provider: none`, `x11`, or `novnc`).

### Step 2: Copy the execution profiles you want to use

```bash
cp configs/execution-profiles/docker-headless.yaml.example configs/execution-profiles/docker-headless.yaml
```

---

## 3. Running Dry-Run, Preflight, Storage Init, and Simulations (No Exports Required)

### Dry-Run
```bash
v2v-em run configs/scenarios/SCN-001.yaml \
  --environment configs/environments/user-a.yaml \
  --profile configs/execution-profiles/docker-headless.yaml \
  --seed 0 \
  --dry-run
```

### Preflight Validation
```bash
v2v-em run configs/scenarios/SCN-001.yaml \
  --environment configs/environments/user-a.yaml \
  --profile configs/execution-profiles/docker-headless.yaml \
  --seed 0 \
  --preflight
```

### Initialize Storage & Database, Then Run
```bash
v2v-em --environment configs/environments/user-a.yaml storage init
v2v-em --environment configs/environments/user-a.yaml db upgrade
v2v-em run configs/scenarios/SCN-001.yaml \
  --environment configs/environments/user-a.yaml \
  --profile configs/execution-profiles/docker-headless.yaml \
  --seed 0
```

---

## 4. Configuration Precedence

Resolved values follow this strict order (later overrides earlier):
1. Application defaults
2. Global Manager configuration (`configs/manager.yaml`)
3. Authoritative user environment profile (`configs/environments/<user>.yaml`)
4. Execution profile (`configs/execution-profiles/<id>.yaml`)
5. Scenario-specific runtime parameters (`configs/scenarios/<id>.yaml`)
6. Explicit per-run overrides (`--seed`, `--param`)

Scenarios are isolated from user environment settings and are rejected if they attempt to override protected keys (`docker`, `backend`, `shell`, `gui`, `installation_paths`, `storage`, `simulation`) or secret-like environment variables.
