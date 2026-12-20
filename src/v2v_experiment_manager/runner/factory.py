"""The only place that maps the configured backend name to an implementation."""

from v2v_experiment_manager.config.models import ExecutionConfig
from v2v_experiment_manager.domain.models import BackendName
from v2v_experiment_manager.errors import RunnerError
from v2v_experiment_manager.runner.docker import DockerExecRunner
from v2v_experiment_manager.runner.local import LocalSubprocessRunner
from v2v_experiment_manager.runner.protocol import SimulationRunner


def create_runner(config: ExecutionConfig) -> SimulationRunner:
    if config.backend is BackendName.LOCAL:
        return LocalSubprocessRunner(terminate_grace_s=config.terminate_grace_s)
    if config.backend is BackendName.DOCKER:
        if config.docker is None:  # also rejected by configuration validation
            raise RunnerError("docker backend selected but execution.docker is not configured")
        return DockerExecRunner(config.docker, terminate_grace_s=config.terminate_grace_s)
    raise RunnerError(f"unsupported backend {config.backend!r}")
