"""Central model loader so all SQLAlchemy ORM mappers are registered before queries run."""


def load_all_models() -> None:
    import accounts.models  # noqa: F401
    import applicants.models  # noqa: F401
    import applications.models  # noqa: F401
    import audit.models  # noqa: F401
    import integrations.models  # noqa: F401
    import interviews.models  # noqa: F401
    import jobs.models  # noqa: F401
    import notifications.models  # noqa: F401
    import organisations.models  # noqa: F401
    import screening.models  # noqa: F401
