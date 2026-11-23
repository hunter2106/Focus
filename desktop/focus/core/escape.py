"""
Reading the result of the escape attempts.

This is a separate, pure thing for one reason: the first version of the
verify-escape command concluded "held apps cannot be freed without root" after
testing nothing at all about held apps. With an empty holder the second check
simply appended nothing, and all() of a single True is True. A conclusion drawn
from a check that never ran is precisely the failure this command exists to
rule out, so the reading of the result is now a function with every combination
tested rather than a few lines of reporting at the end of an I/O routine.

Three outcomes, not two. An attempt that was refused is evidence. An attempt
that succeeded is a hole. An attempt that could not be made is neither, and
must never be counted as the first.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass


class Verdict(enum.Enum):
    INSECURE = "insecure"
    PARTIAL = "partial"
    SECURE = "secure"


@dataclass(frozen=True)
class EscapeReport:
    refused: tuple[str, ...] = ()
    succeeded: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()

    @property
    def verdict(self) -> Verdict:
        """
        A single escape that worked outweighs any number that did not, so that
        is checked first. Only once nothing succeeded does it matter whether
        everything was actually tried.
        """
        if self.succeeded:
            return Verdict.INSECURE
        if self.skipped or not self.refused:
            return Verdict.PARTIAL
        return Verdict.SECURE

    @property
    def attempted(self) -> int:
        return len(self.refused) + len(self.succeeded)

    @property
    def total(self) -> int:
        return self.attempted + len(self.skipped)

    @property
    def exit_code(self) -> int:
        """
        Non zero only when something escaped.

        A skipped check is not a failure of the thing being tested, it is a
        gap in the testing, so it reports zero and says what is unproven.
        Exiting non zero there would train anyone watching to ignore the code.
        """
        return 1 if self.verdict is Verdict.INSECURE else 0

    def summary(self) -> str:
        if self.verdict is Verdict.INSECURE:
            return (
                "These escapes worked, so the holder is not giving the guarantee: "
                + "; ".join(self.succeeded)
            )
        if self.verdict is Verdict.PARTIAL:
            if not self.attempted:
                return "Nothing could be tested here, so nothing has been shown."
            return (
                f"{self.attempted} of {self.total} checks ran, and were refused. "
                "Still unproven here: " + "; ".join(self.skipped) + "."
            )
        return "Both escapes were refused. Held apps cannot be freed without root."
