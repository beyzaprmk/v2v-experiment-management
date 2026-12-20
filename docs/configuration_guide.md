# Multi-User Configuration Guide

The V2V Experiment Manager is configuration-driven. Adding a new user, switching Docker containers, changing installation paths, choosing a GUI provider, or defining a custom startup command **never requires editing Python source code**.

---

## 1. Configuration Hierarchy

```text
configs/
├── manager.yaml                       # Global application settings
├── manager.yaml.example               # Global template
├── schemas/                           # JSON Schema Draft 2020-12 definitions
│   ├── manager.schema.json
│   ├── environment.schema.json
│   ├── execution-profile.schema.json
│   └── scenario.schema.json
├── environments/                      # User environment templates (.example)
│   ├── user-a.yaml.example            # macOS + Docker + XQuartz (sumo-project)
│   ├── user-b.yaml.example            # Illustrative headless Linux/Docker setup
│   └── user-c.yaml.example            # Illustrative browser/noVNC GUI setup
├── execution-profiles/                # Reusable execution procedures (.example)
│   ├── docker-headless.yaml.example   # Project scripts/run.sh (headless)
│   ├── docker-x11.yaml.example        # Project scripts/run.sh (X11 GUI)
│   ├── docker-novnc.yaml.example      # Project scripts/run.sh (noVNC GUI)
│   └── plexe-qtenv.yaml.example       # Built-in Plexe platooning Qtenv example
├── scenarios/                         # Machine-independent scenarios
│   ├── SCN-001.yaml
│   └── SCN-001.yaml.example
└── local/                             # Git-ignored machine-specific overrides
    ├── environment.yaml               # Your active local environment (not committed)
    └── execution-overrides.yaml       # Optional local execution overrides (not committed)
```

Files under `configs/local/*.yaml` are excluded by `.gitignore` so personal paths, container names, and host settings are never committed.

---

## 2. Quick Setup for Each User

### Step 1: Copy an environment template to `configs/local/environment.yaml`

- **User A (macOS + Docker `sumo-project` + XQuartz):**
  ```bash
  cp configs/environments/user-a.yaml.example configs/local/environment.yaml
  ```
- **User B (Headless Docker on Linux/macOS):**
  ```bash
  cp configs/environments/user-b.yaml.example configs/local/environment.yaml
  ```
- **User C (Docker with noVNC browser display):**
  ```bash
  cp configs/environments/user-c.yaml.example configs/local/environment.yaml
  ```

### Step 2: Copy the execution profiles you want to use

```bash
cp configs/execution-profiles/docker-headless.yaml.example configs/execution-profiles/docker-headless.yaml
cp configs/execution-profiles/docker-x11.yaml.example configs/execution-profiles/docker-x11.yaml
cp configs/execution-profiles/plexe-qtenv.yaml.example configs/execution-profiles/plexe-qtenv.yaml
```

### Step 3: Edit `configs/local/environment.yaml` for your machine

Update only the fields specific to your machine:
- `docker.executable`: path to your `docker` CLI (usually `docker`).
- `docker.container`: name or ID of your existing running container.
- `docker.working_directory`: default container working directory.
- `docker.path_mappings`: host-to-container bind mounts that already exist on your container (the manager never recreates containers or adds mounts).
- `installation_paths`: container paths to `sumo`, `omnetpp`, `veins`, `plexe`, and `simulation_repo`.
- `init_steps`: ordered shell initialization steps (e.g., `export PATH=...`, `source ./setenv -q` with `once_per_session: true`).
- `gui`: choose `provider: none` (headless), `provider: x11` (with `display` and `xquartz_required`), or `provider: novnc` (with `novnc_url` and `novnc_port`).

---

## 3. Configuring Docker, X11, Headless, and noVNC

### Headless Execution (`gui.provider: none`)
- No XQuartz, X11 server, or noVNC service is required.
- Use `--profile docker-headless` (the default for `SCN-001.yaml`).

### X11 / XQuartz Execution (`gui.provider: x11`)
- Set `gui.provider: x11`, `gui.display: "host.docker.internal:0"`, and `gui.xquartz_required: true` (on macOS).
- Before running, prepare XQuartz manually on the host (the manager never modifies host XQuartz security settings automatically):
  ```bash
  open -a XQuartz
  xhost +localhost
  ```
- Use `--profile docker-x11` or `--profile plexe-qtenv`.
- If XQuartz is not running, preflight fails with instructions and **never** silently downgrades to headless mode.

### noVNC Browser Display (`gui.provider: novnc`)
- Set `gui.provider: novnc`, `gui.display: ":1"`, `gui.novnc_url: "http://localhost:6080/vnc.html"`, and `gui.novnc_port: 6080`.
- Preflight checks TCP reachability to the configured endpoint and fails explicitly if unconfigured or unreachable.

---

## 4. Defining a Custom Startup Command

Create a new YAML file in `configs/execution-profiles/` (or override `command` in `configs/local/execution-overrides.yaml`):

- **Structured executable + argument array (preferred):**
  ```yaml
  command:
    executable: "./scripts/run.sh"
    arguments:
      - "--scenario"
      - "{scenario_id}"
      - "--seed"
      - "{seed}"
      - "--output-dir"
      - "{output_dir}"
  ```
- **Shell command (when shell expansion or pipelines are needed):**
  ```yaml
  command:
    shell: "./run -v -u Qtenv -f omnetpp.ini -c Platooning -r {seed}"
  ```

Supported placeholders: `{install:NAME}`, `{run_id}`, `{scenario_id}`, `{seed}`, `{output_dir}`, `{simulation_repository}`, `{param:NAME}`, plus `${ENV_VAR}` and `${ENV_VAR:-default}`.

---

## 5. Configuration Precedence

Resolved values follow this strict order (later overrides earlier):
1. Application defaults
2. Global Manager configuration (`configs/manager.yaml`)
3. User environment profile (`configs/local/environment.yaml` or `--environment`)
4. Execution profile (`configs/execution-profiles/<id>.yaml` or `--profile`)
5. Scenario-specific runtime parameters (`configs/scenarios/<id>.yaml`)
6. Explicit per-run overrides (`--seed`, `--param`, `configs/local/execution-overrides.yaml`)

Scenarios are isolated from user environment settings and are rejected if they attempt to override protected keys (`docker`, `backend`, `shell`, `gui`, `installation_paths`) or secret-like environment variables.

---

## 6. Running Preflight, Dry-Run, and Simulations

Export your external storage root (must be outside every Git repository):
```bash
export EXPERIMENT_DATA_PATH=/path/to/v2v-experiment-data
```

### Dry-Run (inspect resolved plan without launching)
```bash
v2v-em run configs/scenarios/SCN-001.yaml \
  --environment configs/local/environment.yaml \
  --profile configs/execution-profiles/docker-headless.yaml.example \
  --seed 0 \
  --dry-run
```

### Preflight Validation (check container, mounts, GUI prerequisites, and validation commands)
```bash
v2v-em run configs/scenarios/SCN-001.yaml \
  --environment configs/local/environment.yaml \
  --profile configs/execution-profiles/docker-headless.yaml.example \
  --seed 0 \
  --preflight
```

### Execute a Simulation
```bash
v2v-em storage init
v2v-em db upgrade
v2v-em run configs/scenarios/SCN-001.yaml \
  --environment configs/local/environment.yaml \
  --profile configs/execution-profiles/docker-headless.yaml.example \
  --seed 0
```
