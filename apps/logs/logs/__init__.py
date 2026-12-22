"""Logs: one project's requests, errors, log lines, traces and alerts, kept in the project's own ``logs`` schema.

It runs inside the instance. The front door's access log is read from a file, the other services send what they did over the instance's own
network, and Studio reads it through the front door with the token Pawabase Cloud signs for the project. Nothing leaves the project.
"""
