class QueueFullError(Exception):
    pass


class JobConflictError(Exception):
    pass


class JobNotFoundError(Exception):
    pass


class AnalyzerTransientError(Exception):
    pass


class AnalyzerPermanentError(Exception):
    pass


class SimulatedCrash(Exception):
    pass
