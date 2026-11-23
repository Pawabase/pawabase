"""Sonar: a terminal app that watches failures across the Pawabase platform live, and opens the full trace behind any one of them.

It reads the backend agent's ``/agent/v1/traces`` API with a read key and nothing else: it never touches a database and cannot change
anything. Run it with ``python -m pawabase_sonar`` (on the server: ``make sonar``).
"""

__version__ = "0.1.0"
