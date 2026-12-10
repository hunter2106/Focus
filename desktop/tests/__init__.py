"""
The test package, and the one thing that has to happen before gi is imported.

The suite aborted with a segfault now and then, about one run in twelve, and
the fix was recorded as "run the display tests in a process of their own, and
it is not done". It was not a process isolation problem. The traceback that
came with it named the cause every time and nobody read it:

    /usr/lib/python3/dist-packages/pyatspi/registry.py:168:
    Warning: corrupted double-linked list
      Atspi.event_main()

That is the AT-SPI accessibility bridge, which GTK loads into any process
that opens a window. It keeps its own registry of every widget and runs its
own main loop to serve them to screen readers. A suite that builds and
destroys a few dozen windows as fast as it can is not a thing it expects, and
it corrupts its own list and takes the process down with it.

Nothing in this suite tests accessibility, so the bridge is turned off here.
It stays on everywhere else, because the real window should be reachable by a
screen reader. Both names are needed: NO_AT_BRIDGE is the atk-bridge module's
own switch, and GTK_A11Y=none is what GTK 3.24 reads.

Measured on tests.test_overlay_drag, the module with the most windows in it:
three aborts in nine runs before, none in six after. This has to be set
before the first import of gi anywhere in the suite, which is why it is here
and not in isolation.py: unittest imports the package before any module in it.
"""

import os

os.environ.setdefault("NO_AT_BRIDGE", "1")
os.environ.setdefault("GTK_A11Y", "none")
