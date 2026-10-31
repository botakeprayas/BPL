class ValidationError(Exception):
    """A rule the user broke (shown to them as a message). Never a crash."""


class DuplicateWarning(ValidationError):
    """A player with the same name exists. Caller may retry with force=True."""

    def __init__(self, matches):
        super().__init__("A player with the same name already exists.")
        self.matches = matches