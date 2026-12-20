"""Execution backend registry and factory (Strategy + Factory/Registry pattern).

Adding another supported backend only requires registering a factory on
``default_backend_registry`` without modifying the central orchestration logic.
"""

from collections.abc import Callable

from v2v_experiment_manager.config.models import DockerConfig, ExecutionConfig
from v2v_experiment_manager.config.profiles import ResolvedExecutionPlan
from v2v_experiment_manager.domain.models import BackendName
from v2v_experiment_manager.errors import RunnerError
from v2v_experiment_manager.runner.docker import DockerExecRunner
from v2v_experiment_manager.runner.local import LocalSubprocessRunner
from v2v_experiment_manager.runner.protocol import SimulationRunner

ConfigBackendFactory = Callable[[ExecutionConfig], SimulationRunner]
PlanBackendFactory = Callable[[ResolvedExecutionPlan], SimulationRunner]


class BackendRegistry:
    """Registry mapping backend names to runner factories."""

    def __init__(self) -> None:
        self._config_factories: dict[BackendName, ConfigBackendFactory] = {}
        self._plan_factories: dict[BackendName, PlanBackendFactory] = {}

    def register(
        self,
        backend: BackendName,
        *,
        from_config: ConfigBackendFactory,
        from_plan: PlanBackendFactory,
    ) -> None:
        self._config_factories[backend] = from_config
        self._plan_factories[backend] = from_plan

    def create(self, config: ExecutionConfig) -> SimulationRunner:
        factory = self._config_factories.get(config.backend)
        if factory is None:
            raise RunnerError(f"unsupported backend {config.backend!r}")
        return factory(config)

    def create_for_plan(self, plan: ResolvedExecutionPlan) -> SimulationRunner:
        factory = self._plan_factories.get(plan.backend)
        if factory is None:
            raise RunnerError(f"unsupported backend {plan.backend!r}")
        return factory(plan)


def _local_from_config(config: ExecutionConfig) -> SimulationRunner:
    return LocalSubprocessRunner(terminate_grace_s=config.terminate_grace_s)


def _local_from_plan(plan: ResolvedExecutionPlan) -> SimulationRunner:
    return LocalSubprocessRunner(terminate_grace_s=plan.terminate_grace_s)


def _docker_from_config(config: ExecutionConfig) -> SimulationRunner:
    if config.docker is None:  # also rejected by configuration validation
        raise RunnerError("docker backend selected but execution.docker is not configured")
    return DockerExecRunner(config.docker, terminate_grace_s=config.terminate_grace_s)


def _docker_from_plan(plan: ResolvedExecutionPlan) -> SimulationRunner:
    if not plan.docker_container:
        raise RunnerError("docker backend selected in plan but docker_container is not configured")
    docker_cfg = DockerConfig(
        executable=plan.docker_executable or "docker",
        container=plan.docker_container,
        path_mappings=plan.docker_path_mappings,
        exec_user=plan.docker_exec_user,
    )
    return DockerExecRunner(docker_cfg, terminate_grace_s=plan.terminate_grace_s)


default_backend_registry = BackendRegistry()
default_backend_registry.register(
    BackendName.LOCAL, from_config=_local_from_config, from_plan=_local_from_plan
)
default_backend_registry.register(
    BackendName.DOCKER, from_config=_docker_from_config, from_plan=_docker_from_plan
)


def create_runner(config: ExecutionConfig) -> SimulationRunner:
    return default_backend_registry.create(config)


def create_runner_for_plan(plan: ResolvedExecutionPlan) -> SimulationRunner:
    return default_backend_registry.create_for_plan(plan)
