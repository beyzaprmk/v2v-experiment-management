"""Transaction boundary: everything inside one ``with`` block commits or rolls back together."""

from types import TracebackType

from sqlalchemy.orm import Session, sessionmaker

from v2v_experiment_manager.database.repository import ExperimentRepository


class UnitOfWork:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory
        self._session: Session | None = None

    def __enter__(self) -> ExperimentRepository:
        self._session = self._factory()
        self._session.begin()
        return ExperimentRepository(self._session)

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        assert self._session is not None
        try:
            if exc_type is None:
                self._session.commit()
            else:
                self._session.rollback()
        finally:
            self._session.close()
            self._session = None
